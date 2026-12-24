"""Pydantic v2 schemas for commerce REST endpoints."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

DietType = Literal["veg", "jain", "eggetarian", "nonveg"]


class AddToCartRequest(BaseModel):
    dish_id: str = Field(min_length=1, max_length=32)
    quantity: int = Field(ge=0, le=50)
    excluded_allergens: list[str] | None = None
    max_total: int | None = Field(default=None, gt=0)
    diet: DietType | None = None


class PlaceOrderRequest(BaseModel):
    confirmation_id: str = Field(min_length=1, max_length=128)
    confirm_high_value: bool = False
