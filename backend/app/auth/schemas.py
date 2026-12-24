"""Pydantic v2 schemas for authentication, profile, and eval token APIs."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.auth.constants import resolve_city_defaults

DietType = Literal["veg", "jain", "eggetarian", "nonveg"]


def _normalize_allergens_raw(values: list[str]) -> list[str]:
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in values:
        token = item.strip().lower()
        if token and token not in seen:
            cleaned.append(token)
            seen.add(token)
    return cleaned


class SignupRequest(BaseModel):
    email: str = Field(min_length=5, max_length=255)
    password: str = Field(min_length=8, max_length=256)
    name: str = Field(default="Twiggy User", min_length=1, max_length=120)
    city: str = Field(default="Bengaluru")
    address: str | None = Field(default=None, max_length=500)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)
    diet: DietType = "veg"
    allergens: list[str] = Field(default_factory=list)
    budget: int | None = Field(default=None, gt=0)

    @field_validator("email")
    @classmethod
    def _validate_email(cls, value: str) -> str:
        email = value.strip().lower()
        if "@" not in email or "." not in email.split("@", 1)[-1]:
            raise ValueError("Invalid email address.")
        return email

    @field_validator("city")
    @classmethod
    def _validate_city(cls, value: str) -> str:
        return str(resolve_city_defaults(value)["city"])

    @field_validator("allergens")
    @classmethod
    def _clean_allergens(cls, value: list[str]) -> list[str]:
        return _normalize_allergens_raw(value)


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=1, max_length=256)

    @field_validator("email")
    @classmethod
    def _clean_email(cls, value: str) -> str:
        return value.strip().lower()


class EvalTokenRequest(BaseModel):
    diet: DietType = "veg"
    allergens: list[str] = Field(default_factory=list)
    city: str = Field(default="Bengaluru")
    budget: int | None = Field(default=None, gt=0)

    @field_validator("city")
    @classmethod
    def _validate_city(cls, value: str) -> str:
        return str(resolve_city_defaults(value)["city"])

    @field_validator("allergens")
    @classmethod
    def _clean_allergens(cls, value: list[str]) -> list[str]:
        return _normalize_allergens_raw(value)


class EvalTokenResponse(BaseModel):
    token: str


class ProfileResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: str
    email: str
    name: str
    is_admin: bool
    address: str
    lat: float
    lng: float
    city: str
    diet: DietType
    allergens: list[str]
    budget: int | None


class ProfileUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    address: str | None = Field(default=None, min_length=1, max_length=500)
    city: str | None = None
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)
    diet: DietType | None = None
    allergens: list[str] | None = None
    budget: int | None = Field(default=None, gt=0)

    @field_validator("city")
    @classmethod
    def _validate_city(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return str(resolve_city_defaults(value)["city"])

    @field_validator("allergens")
    @classmethod
    def _clean_allergens(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        return _normalize_allergens_raw(value)


class AuthResponse(BaseModel):
    token: str
    expires_at: str
    profile: ProfileResponse
