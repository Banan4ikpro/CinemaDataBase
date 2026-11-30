from decimal import Decimal
from fastapi import HTTPException, status
from sqlalchemy import select, func
from sqlalchemy.exc import IntegrityError, DBAPIError
from sqlalchemy.orm import Session

from app.models import Order, Ticket, OrderBarItem, BarProduct, Seance
from app.schemas import OrderCreate, SeanceCreate

def create_seance_checked(db: Session, payload: SeanceCreate) -> Seance:
    is_free = db.scalar(
        select(
            func.fn_check_hall_schedule_conflict(
                payload.hall_id, payload.start_time, payload.film_id
            )
        )
    )
    if not is_free:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Конфликт расписания: в выбранном зале уже запланирован другой сеанс в это время (с учетом 15 мин. уборки).",
        )

    seance = Seance(**payload.model_dump())
    try:
        db.add(seance)
        db.commit()
        db.refresh(seance)
        return seance
    except IntegrityError as e:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Ошибка целостности данных при создании сеанса: {e.orig}",
        )


def create_order_transaction(db: Session, payload: OrderCreate) -> Order:
    try:
        order = Order(
            customer_id=payload.customer_id,
            status="PAID",
            total_amount=Decimal("0.00"),
        )
        db.add(order)
        db.flush()  # Получаем order.id без фиксации транзакции

        for seat_id in payload.seat_ids:
            ticket = Ticket(
                order_id=order.id,
                seance_id=payload.seance_id,
                seat_id=seat_id,
                price=Decimal("0.00"),  # Триггер BEFORE INSERT заменит на реальную цену
            )
            db.add(ticket)

        for item in payload.bar_items:
            product = db.get(BarProduct, item.product_id)
            if not product:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Товар бара ID={item.product_id} не найден",
                )
            bar_item = OrderBarItem(
                order_id=order.id,
                product_id=product.id,
                quantity=item.quantity,
                unit_price=product.price,
            )
            db.add(bar_item)

        db.commit()
        db.refresh(order)
        return order

    except HTTPException:
        db.rollback()
        raise
    except IntegrityError as e:
        db.rollback()
        err_msg = str(e.orig)
        if "uq_seance_seat" in err_msg:
            detail = "Одно из выбранных мест уже продано на этот сеанс."
        elif "chk_bar_product_stock" in err_msg:
            detail = "Недостаточно товара на складе кинобара."
        else:
            detail = f"Нарушение ограничений целостности БД: {err_msg}"
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail)
    except DBAPIError as e:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Ошибка бизнес-логики СУБД: {e.orig}",
        )