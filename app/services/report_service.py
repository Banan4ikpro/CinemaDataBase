import csv
import io
from datetime import datetime
from decimal import Decimal
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from sqlalchemy import text
from sqlalchemy.orm import Session

def report_distributor_payouts(
    db: Session,
    date_from: datetime,
    date_to: datetime,
    min_revenue: Decimal = Decimal("0"),
) -> tuple[str, list[str], list[dict[str, Any]]]:
    """Отчёт 1: Кассовые сборы и выплаты дистрибьюторам (5 таблиц, GROUP BY, HAVING)."""
    sql = text("""
        SELECT
            d.name AS distributor_name,
            d.commission_percent,
            COUNT(DISTINCT f.id) AS films_count,
            COUNT(t.id) AS tickets_sold,
            COALESCE(SUM(t.price), 0) AS gross_revenue,
            ROUND(COALESCE(SUM(t.price), 0) * (d.commission_percent / 100.0), 2) AS payout_amount
        FROM distributors d
        JOIN films f ON f.distributor_id = d.id
        JOIN seances s ON s.film_id = f.id
        JOIN tickets t ON t.seance_id = s.id
        JOIN orders o ON o.id = t.order_id
        WHERE o.status = 'PAID'
          AND o.created_at BETWEEN :date_from AND :date_to
        GROUP BY d.id, d.name, d.commission_percent
        HAVING COALESCE(SUM(t.price), 0) >= :min_revenue
        ORDER BY gross_revenue DESC
    """)
    rows = db.execute(
        sql, {"date_from": date_from, "date_to": date_to, "min_revenue": min_revenue}
    ).mappings().all()
    headers = [
        "Дистрибьютор", "Комиссия (%)", "Фильмов в прокате",
        "Продано билетов", "Валовая выручка (руб.)", "К выплате прокатчику (руб.)",
    ]
    return "Кассовые сборы и выплаты дистрибьюторам", headers, [dict(r) for r in rows]


def report_hall_occupancy(
    db: Session,
    date_from: datetime,
    date_to: datetime,
    city: str | None = None,
    min_seances: int = 1,
) -> tuple[str, list[str], list[dict[str, Any]]]:
    """Отчёт 2: Заполняемость залов по кинотеатрам (4 таблицы, GROUP BY, HAVING)."""
    sql = text("""
        SELECT
            c.city,
            c.name AS cinema_name,
            h.name AS hall_name,
            h.capacity,
            COUNT(DISTINCT s.id) AS seances_count,
            COUNT(t.id) AS tickets_sold,
            ROUND(
                (COUNT(t.id)::NUMERIC / NULLIF(COUNT(DISTINCT s.id) * h.capacity, 0)) * 100,
                2
            ) AS occupancy_percent
        FROM cinemas c
        JOIN halls h ON h.cinema_id = c.id
        JOIN seances s ON s.hall_id = h.id
        LEFT JOIN tickets t ON t.seance_id = s.id
        LEFT JOIN orders o ON o.id = t.order_id AND o.status = 'PAID'
        WHERE s.start_time BETWEEN :date_from AND :date_to
          AND (:city IS NULL OR c.city ILIKE :city)
        GROUP BY c.city, c.name, h.id, h.name, h.capacity
        HAVING COUNT(DISTINCT s.id) >= :min_seances
        ORDER BY occupancy_percent DESC NULLS LAST
    """)
    rows = db.execute(
        sql,
        {
            "date_from": date_from,
            "date_to": date_to,
            "city": f"%{city}%" if city else None,
            "min_seances": min_seances,
        },
    ).mappings().all()
    headers = [
        "Город", "Кинотеатр", "Зал", "Вместимость",
        "Проведено сеансов", "Продано билетов", "Заполняемость (%)",
    ]
    return "Заполняемость залов по кинотеатрам", headers, [dict(r) for r in rows]


def report_films_rating(
    db: Session,
    date_from: datetime,
    date_to: datetime,
    age_rating: str | None = None,
    min_tickets: int = 1,
) -> tuple[str, list[str], list[dict[str, Any]]]:
    """Отчёт 3: Рейтинг фильмов по выручке и проданным билетам (5 таблиц, GROUP BY, HAVING)."""
    sql = text("""
        SELECT
            f.title,
            f.age_rating,
            d.name AS distributor_name,
            COUNT(DISTINCT s.id) AS seances_count,
            COUNT(t.id) AS tickets_sold,
            COALESCE(SUM(t.price), 0) AS total_revenue,
            ROUND(AVG(t.price), 2) AS avg_ticket_price
        FROM films f
        JOIN distributors d ON d.id = f.distributor_id
        JOIN seances s ON s.film_id = f.id
        JOIN tickets t ON t.seance_id = s.id
        JOIN orders o ON o.id = t.order_id
        WHERE o.status = 'PAID'
          AND o.created_at BETWEEN :date_from AND :date_to
          AND (:age_rating IS NULL OR f.age_rating = :age_rating)
        GROUP BY f.id, f.title, f.age_rating, d.name
        HAVING COUNT(t.id) >= :min_tickets
        ORDER BY total_revenue DESC
    """)
    rows = db.execute(
        sql,
        {
            "date_from": date_from,
            "date_to": date_to,
            "age_rating": age_rating,
            "min_tickets": min_tickets,
        },
    ).mappings().all()
    headers = [
        "Фильм", "Рейтинг", "Дистрибьютор", "Сеансов",
        "Продано билетов", "Общая выручка (руб.)", "Средняя цена билета (руб.)",
    ]
    return "Рейтинг фильмов по выручке", headers, [dict(r) for r in rows]


def report_bar_sales(
    db: Session,
    date_from: datetime,
    date_to: datetime,
    min_qty: int = 1,
) -> tuple[str, list[str], list[dict[str, Any]]]:
    """Отчёт 4: Выручка кинобара по товарам (3 таблицы, GROUP BY, HAVING)."""
    sql = text("""
        SELECT
            bp.name AS product_name,
            bp.stock_quantity AS current_stock,
            COUNT(DISTINCT o.id) AS orders_count,
            SUM(obi.quantity) AS total_qty_sold,
            SUM(obi.quantity * obi.unit_price) AS total_revenue
        FROM bar_products bp
        JOIN order_bar_items obi ON obi.product_id = bp.id
        JOIN orders o ON o.id = obi.order_id
        WHERE o.status = 'PAID'
          AND o.created_at BETWEEN :date_from AND :date_to
        GROUP BY bp.id, bp.name, bp.stock_quantity
        HAVING SUM(obi.quantity) >= :min_qty
        ORDER BY total_revenue DESC
    """)
    rows = db.execute(
        sql, {"date_from": date_from, "date_to": date_to, "min_qty": min_qty}
    ).mappings().all()
    headers = [
        "Товар бара", "Текущий остаток", "Заказов с товаром",
        "Продано (шт.)", "Выручка (руб.)",
    ]
    return "Аналитика продаж кинобара", headers, [dict(r) for r in rows]


def report_sales_by_time_slot(
    db: Session,
    date_from: datetime,
    date_to: datetime,
    cinema_id: int | None = None,
) -> tuple[str, list[str], list[dict[str, Any]]]:
    """Отчёт 5: Распределение продаж по времени начала сеансов (5 таблиц, CASE, GROUP BY)."""
    sql = text("""
        SELECT
            CASE
                WHEN EXTRACT(HOUR FROM s.start_time) < 12 THEN 'Утро (до 12:00)'
                WHEN EXTRACT(HOUR FROM s.start_time) < 17 THEN 'День (12:00-17:00)'
                WHEN EXTRACT(HOUR FROM s.start_time) < 21 THEN 'Вечер (17:00-21:00)'
                ELSE 'Ночь (после 21:00)'
            END AS time_slot,
            COUNT(DISTINCT s.id) AS seances_count,
            COUNT(t.id) AS tickets_sold,
            COALESCE(SUM(t.price), 0) AS total_revenue,
            ROUND(AVG(t.price), 2) AS avg_ticket_price
        FROM seances s
        JOIN halls h ON h.id = s.hall_id
        JOIN cinemas c ON c.id = h.cinema_id
        JOIN tickets t ON t.seance_id = s.id
        JOIN orders o ON o.id = t.order_id
        WHERE o.status = 'PAID'
          AND s.start_time BETWEEN :date_from AND :date_to
          AND (:cinema_id IS NULL OR c.id = :cinema_id)
        GROUP BY time_slot
        ORDER BY total_revenue DESC
    """)
    rows = db.execute(
        sql, {"date_from": date_from, "date_to": date_to, "cinema_id": cinema_id}
    ).mappings().all()
    headers = [
        "Временной интервал", "Сеансов", "Продано билетов",
        "Выручка (руб.)", "Средний чек билета (руб.)",
    ]
    return "Распределение продаж по времени начала сеансов", headers, [dict(r) for r in rows]


    """Выгрузка в CSV """
def export_to_csv(
    title: str,
    params: dict[str, Any],
    username: str,
    headers: list[str],
    rows: list[dict[str, Any]],
) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";")

    generated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    params_str = ", ".join(f"{k}={v}" for k, v in params.items() if v is not None)

    writer.writerow(["Отчёт:", title])
    writer.writerow(["Параметры:", params_str or "По умолчанию"])
    writer.writerow(["Дата и время формирования:", generated_at])
    writer.writerow(["Сформировал пользователь:", username])
    writer.writerow([])
    writer.writerow(headers)

    for row in rows:
        writer.writerow([str(v) if v is not None else "" for v in row.values()])

    return buf.getvalue().encode("utf-8-sig")

    """Выгрузка в электронный документ XLSX с метаданными и форматированием"""
def export_to_xlsx(
    title: str,
    params: dict[str, Any],
    username: str,
    headers: list[str],
    rows: list[dict[str, Any]],
) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Отчёт"

    generated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    params_str = ", ".join(f"{k}={v}" for k, v in params.items() if v is not None)

    ws["A1"] = title
    ws["A1"].font = Font(size=14, bold=True)
    ws["A2"] = f"Параметры: {params_str or 'По умолчанию'}"
    ws["A3"] = f"Дата и время формирования: {generated_at}"
    ws["A4"] = f"Сформировал пользователь: {username}"

    header_row_idx = 6
    header_fill = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True)

    for col_idx, col_name in enumerate(headers, start=1):
        cell = ws.cell(row=header_row_idx, column=col_idx, value=col_name)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")

    for r_idx, row in enumerate(rows, start=header_row_idx + 1):
        for c_idx, val in enumerate(row.values(), start=1):
            cell_val = float(val) if isinstance(val, Decimal) else val
            ws.cell(row=r_idx, column=c_idx, value=cell_val)

    for col in ws.columns:
        max_len = max((len(str(cell.value or "")) for cell in col), default=10)
        ws.column_dimensions[col[0].column_letter].width = min(max_len + 4, 45)

    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()