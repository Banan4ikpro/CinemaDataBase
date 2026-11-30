from datetime import datetime, date
from decimal import Decimal
from pydantic import BaseModel, Field, ConfigDict


#Аутентификация
class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    role: str


class PasswordChangeRequest(BaseModel):
    old_password: str
    new_password: str = Field(min_length=6)


class UserOut(BaseModel):
    id: int
    username: str
    role: str
    is_blocked: bool
    model_config = ConfigDict(from_attributes=True)


#Фильмы
class FilmCreate(BaseModel):
    distributor_id: int
    title: str = Field(min_length=1, max_length=200)
    duration_minutes: int = Field(gt=0)
    age_rating: str = Field(pattern=r"^(0\+|6\+|12\+|16\+|18\+)$")
    release_date: date


class FilmUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    duration_minutes: int | None = Field(default=None, gt=0)
    age_rating: str | None = Field(default=None, pattern=r"^(0\+|6\+|12\+|16\+|18\+)$")


class FilmOut(BaseModel):
    id: int
    distributor_id: int
    title: str
    duration_minutes: int
    age_rating: str
    release_date: date
    model_config = ConfigDict(from_attributes=True)


# --- Сеансы ---
class SeanceCreate(BaseModel):
    film_id: int
    hall_id: int
    start_time: datetime
    base_price: Decimal = Field(gt=0)


class SeanceOut(BaseModel):
    id: int
    film_id: int
    hall_id: int
    start_time: datetime
    base_price: Decimal
    model_config = ConfigDict(from_attributes=True)


#Заказы 
class BarItemIn(BaseModel):
    product_id: int
    quantity: int = Field(gt=0)


class OrderCreate(BaseModel):
    customer_id: int | None = None
    seance_id: int
    seat_ids: list[int] = Field(min_length=1)
    bar_items: list[BarItemIn] = []


class OrderOut(BaseModel):
    id: int
    customer_id: int | None
    created_at: datetime
    status: str
    total_amount: Decimal
    model_config = ConfigDict(from_attributes=True)