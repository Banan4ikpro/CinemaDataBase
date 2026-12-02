from fastapi import FastAPI, Depends, HTTPException, Query, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import select, asc, desc
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from datetime import datetime, timedelta
from decimal import Decimal
from fastapi.responses import StreamingResponse
import io

from app.services.report_service import (
    report_distributor_payouts,
    report_hall_occupancy,
    report_films_rating,
    report_bar_sales,
    report_sales_by_time_slot,
    export_to_csv,
    export_to_xlsx,
)

from app.auth import (
    verify_password,
    get_password_hash,
    create_access_token,
    get_current_user,
    require_roles,
)
from app.database import get_db
from app.models import User, Film, Seance, Order
from app.schemas import (
    TokenResponse,
    PasswordChangeRequest,
    UserOut,
    FilmCreate,
    FilmUpdate,
    FilmOut,
    SeanceCreate,
    SeanceOut,
    OrderCreate,
    OrderOut,
)
from app.services.order_service import create_seance_checked, create_order_transaction

app = FastAPI(
    title="Cinema Network DB API",
    description="Курсовая работа по БД: Сеть кинотеатров",
    version="1.0.0",
)

@app.post("/auth/login", response_model=TokenResponse, tags=["Auth"])
def login(
    form_data: OAuth2PasswordRequestForm = Depends(),
    db: Session = Depends(get_db),
):
    user = db.scalar(select(User).where(User.username == form_data.username))
    if not user or not verify_password(form_data.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Неверный логин или пароль",
        )
    if user.is_blocked:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Учетная запись заблокирована администратором",
        )
    token = create_access_token({"sub": user.username, "role": user.role})
    return TokenResponse(access_token=token, role=user.role)


@app.post("/auth/change-password", tags=["Auth"])
def change_password(
    payload: PasswordChangeRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if not verify_password(payload.old_password, current_user.password_hash):
        raise HTTPException(status_code=400, detail="Старый пароль указан неверно")
    current_user.password_hash = get_password_hash(payload.new_password)
    db.commit()
    return {"message": "Пароль успешно изменен"}


@app.get("/admin/users", response_model=list[UserOut], tags=["Admin"])
def list_users(
    _: User = Depends(require_roles("ADMIN")),
    db: Session = Depends(get_db),
):
    return list(db.scalars(select(User).order_by(User.id)).all())


@app.patch("/admin/users/{user_id}/block", response_model=UserOut, tags=["Admin"])
def toggle_block_user(
    user_id: int,
    block: bool = True,
    admin: User = Depends(require_roles("ADMIN")),
    db: Session = Depends(get_db),
):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="Пользователь не найден")
    if user.id == admin.id:
        raise HTTPException(status_code=400, detail="Нельзя заблокировать самого себя")
    user.is_blocked = block
    db.commit()
    db.refresh(user)
    return user


@app.get("/films", response_model=list[FilmOut], tags=["Films"])
def get_films(
    search: str | None = Query(default=None, description="Поиск по названию"),
    age_rating: str | None = Query(default=None, description="Фильтр по рейтингу (0+, 12+, 16+, 18+)"),
    sort_by: str = Query(default="id", pattern="^(id|title|duration_minutes|release_date)$"),
    sort_dir: str = Query(default="asc", pattern="^(asc|desc)$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=10, ge=1, le=100),
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    stmt = select(Film)
    if search:
        stmt = stmt.where(Film.title.ilike(f"%{search}%"))
    if age_rating:
        stmt = stmt.where(Film.age_rating == age_rating)

    sort_col = getattr(Film, sort_by)
    stmt = stmt.order_by(desc(sort_col) if sort_dir == "desc" else asc(sort_col))
    stmt = stmt.offset((page - 1) * page_size).limit(page_size)

    return list(db.scalars(stmt).all())


@app.post("/films", response_model=FilmOut, status_code=201, tags=["Films"])
def create_film(
    payload: FilmCreate,
    _: User = Depends(require_roles("ADMIN", "MANAGER")),
    db: Session = Depends(get_db),
):
    film = Film(**payload.model_dump())
    try:
        db.add(film)
        db.commit()
        db.refresh(film)
        return film
    except IntegrityError as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=f"Ошибка БД: {e.orig}")


@app.patch("/films/{film_id}", response_model=FilmOut, tags=["Films"])
def update_film(
    film_id: int,
    payload: FilmUpdate,
    _: User = Depends(require_roles("ADMIN", "MANAGER")),
    db: Session = Depends(get_db),
):
    film = db.get(Film, film_id)
    if not film:
        raise HTTPException(status_code=404, detail="Фильм не найден")
    for k, v in payload.model_dump(exclude_unset=True).items():
        setattr(film, k, v)
    db.commit()
    db.refresh(film)
    return film


@app.delete("/films/{film_id}", status_code=204, tags=["Films"])
def delete_film(
    film_id: int,
    _: User = Depends(require_roles("ADMIN", "MANAGER")),
    db: Session = Depends(get_db),
):
    film = db.get(Film, film_id)
    if not film:
        raise HTTPException(status_code=404, detail="Фильм не найден")
    try:
        db.delete(film)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Невозможно удалить фильм, так как на него уже назначены сеансы.",
        )


@app.post("/seances", response_model=SeanceOut, status_code=201, tags=["Seances"])
def create_seance(
    payload: SeanceCreate,
    _: User = Depends(require_roles("ADMIN", "MANAGER")),
    db: Session = Depends(get_db),
):
    return create_seance_checked(db, payload)


@app.post("/orders", response_model=OrderOut, status_code=201, tags=["Orders"])
def create_order(
    payload: OrderCreate,
    _: User = Depends(require_roles("ADMIN", "MANAGER", "CASHIER")),
    db: Session = Depends(get_db),
):
    return create_order_transaction(db, payload)
    
def _build_report_response(
    export_format: str,
    filename_prefix: str,
    title: str,
    params: dict,
    username: str,
    headers: list[str],
    rows: list[dict],
):
    if export_format == "json":
        return {
            "report_title": title,
            "parameters": params,
            "generated_at": datetime.now().isoformat(),
            "generated_by": username,
            "rows_count": len(rows),
            "data": rows,
        }

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    if export_format == "csv":
        content = export_to_csv(title, params, username, headers, rows)
        return StreamingResponse(
            io.BytesIO(content),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename_prefix}_{timestamp}.csv"'},
        )

    content = export_to_xlsx(title, params, username, headers, rows)
    return StreamingResponse(
        io.BytesIO(content),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename_prefix}_{timestamp}.xlsx"'},
    )


@app.get("/reports/distributors", tags=["Reports"])
def get_distributors_report(
    date_from: datetime = Query(default_factory=lambda: datetime.now() - timedelta(days=35)),
    date_to: datetime = Query(default_factory=lambda: datetime.now() + timedelta(days=7)),
    min_revenue: Decimal = Query(default=Decimal("0"), ge=0),
    export_format: str = Query(default="json", pattern="^(json|csv|xlsx)$"),
    current_user: User = Depends(require_roles("ADMIN", "MANAGER")),
    db: Session = Depends(get_db),
):
    title, headers, rows = report_distributor_payouts(db, date_from, date_to, min_revenue)
    params = {"date_from": str(date_from), "date_to": str(date_to), "min_revenue": str(min_revenue)}
    return _build_report_response(export_format, "distributors_report", title, params, current_user.username, headers, rows)


@app.get("/reports/hall-occupancy", tags=["Reports"])
def get_hall_occupancy_report(
    date_from: datetime = Query(default_factory=lambda: datetime.now() - timedelta(days=35)),
    date_to: datetime = Query(default_factory=lambda: datetime.now() + timedelta(days=7)),
    city: str | None = Query(default=None),
    min_seances: int = Query(default=1, ge=1),
    export_format: str = Query(default="json", pattern="^(json|csv|xlsx)$"),
    current_user: User = Depends(require_roles("ADMIN", "MANAGER")),
    db: Session = Depends(get_db),
):
    title, headers, rows = report_hall_occupancy(db, date_from, date_to, city, min_seances)
    params = {"date_from": str(date_from), "date_to": str(date_to), "city": city, "min_seances": min_seances}
    return _build_report_response(export_format, "hall_occupancy", title, params, current_user.username, headers, rows)


@app.get("/reports/films-rating", tags=["Reports"])
def get_films_rating_report(
    date_from: datetime = Query(default_factory=lambda: datetime.now() - timedelta(days=35)),
    date_to: datetime = Query(default_factory=lambda: datetime.now() + timedelta(days=7)),
    age_rating: str | None = Query(default=None, pattern=r"^(0\+|6\+|12\+|16\+|18\+)$"),
    min_tickets: int = Query(default=1, ge=1),
    export_format: str = Query(default="json", pattern="^(json|csv|xlsx)$"),
    current_user: User = Depends(require_roles("ADMIN", "MANAGER")),
    db: Session = Depends(get_db),
):
    title, headers, rows = report_films_rating(db, date_from, date_to, age_rating, min_tickets)
    params = {"date_from": str(date_from), "date_to": str(date_to), "age_rating": age_rating, "min_tickets": min_tickets}
    return _build_report_response(export_format, "films_rating", title, params, current_user.username, headers, rows)


@app.get("/reports/bar-sales", tags=["Reports"])
def get_bar_sales_report(
    date_from: datetime = Query(default_factory=lambda: datetime.now() - timedelta(days=35)),
    date_to: datetime = Query(default_factory=lambda: datetime.now() + timedelta(days=7)),
    min_qty: int = Query(default=1, ge=1),
    export_format: str = Query(default="json", pattern="^(json|csv|xlsx)$"),
    current_user: User = Depends(require_roles("ADMIN", "MANAGER")),
    db: Session = Depends(get_db),
):
    title, headers, rows = report_bar_sales(db, date_from, date_to, min_qty)
    params = {"date_from": str(date_from), "date_to": str(date_to), "min_qty": min_qty}
    return _build_report_response(export_format, "bar_sales", title, params, current_user.username, headers, rows)


@app.get("/reports/time-slots", tags=["Reports"])
def get_time_slots_report(
    date_from: datetime = Query(default_factory=lambda: datetime.now() - timedelta(days=35)),
    date_to: datetime = Query(default_factory=lambda: datetime.now() + timedelta(days=7)),
    cinema_id: int | None = Query(default=None),
    export_format: str = Query(default="json", pattern="^(json|csv|xlsx)$"),
    current_user: User = Depends(require_roles("ADMIN", "MANAGER")),
    db: Session = Depends(get_db),
):
    title, headers, rows = report_sales_by_time_slot(db, date_from, date_to, cinema_id)
    params = {"date_from": str(date_from), "date_to": str(date_to), "cinema_id": cinema_id}
    return _build_report_response(export_format, "time_slots", title, params, current_user.username, headers, rows)