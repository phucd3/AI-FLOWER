"""Manage the shared commercial catalog taxonomy with an Admin session."""
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, StringConstraints
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth import current_user
from app.config import settings
from app.database import get_db
from app.models import Category, User


router = APIRouter(prefix="/admin/catalog/categories")


class CategoryInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=100)]
    description: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)] | None = None


class AdminCategoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    description: str | None


def commercial_admin(user: User = Depends(current_user)) -> User:
    if user.role != "ADMIN":
        raise HTTPException(403, "Chỉ quản trị viên được quản lý danh mục.")
    if not settings.commercial_live:
        raise HTTPException(404, "Không tìm thấy tài nguyên.")
    return user


@router.get("", response_model=list[AdminCategoryOut], dependencies=[Depends(commercial_admin)])
def list_categories(response: Response, db: Session = Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    return db.scalars(select(Category).order_by(Category.name, Category.id)).all()


def save_category(db: Session, payload: CategoryInput, category_id: int | None = None):
    # Serialize taxonomy writes before checking names. The existing unique constraint
    # also protects exact-name collisions from writers outside this API.
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("LOCK TABLE categories IN SHARE ROW EXCLUSIVE MODE"))
    else:
        db.execute(text("BEGIN IMMEDIATE"))

    category = Category() if category_id is None else db.get(Category, category_id)
    if category is None:
        raise HTTPException(404, "Không tìm thấy danh mục.")

    duplicate = select(Category.id).where(func.lower(Category.name) == func.lower(payload.name))
    if category_id is not None:
        duplicate = duplicate.where(Category.id != category_id)
    if db.scalar(duplicate) is not None:
        raise HTTPException(409, "Tên danh mục đã được sử dụng.")

    category.name = payload.name
    category.description = payload.description or None
    db.add(category)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Tên danh mục đã được sử dụng.") from None
    db.refresh(category)
    return category


@router.post("", status_code=201, response_model=AdminCategoryOut, dependencies=[Depends(commercial_admin)])
def create_category(payload: CategoryInput, db: Session = Depends(get_db)):
    return save_category(db, payload)


@router.put("/{category_id}", response_model=AdminCategoryOut, dependencies=[Depends(commercial_admin)])
def update_category(category_id: int, payload: CategoryInput, db: Session = Depends(get_db)):
    return save_category(db, payload, category_id)
