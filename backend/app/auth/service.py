"""Auth, profile, bearer token, and ownership-scoping service functions."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.auth.constants import resolve_city_defaults
from app.auth.schemas import (
    EvalTokenRequest,
    ProfileResponse,
    ProfileUpdateRequest,
    SignupRequest,
)
from app.auth.security import (
    generate_bearer_token,
    hash_password,
    hash_token,
    verify_password,
)
from app.config import get_settings
from app.db import utcnow
from app.models import Order, Profile, Token, User, new_id


class AuthError(Exception):
    """Domain error raised by auth service functions."""

    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def build_profile_response(user: User) -> ProfileResponse:
    if user.profile is None:
        raise AuthError(404, "PROFILE_NOT_FOUND", "User profile not found.")
    profile = user.profile
    return ProfileResponse(
        user_id=user.id,
        email=user.email,
        name=user.name,
        is_admin=user.is_admin,
        address=profile.address,
        lat=profile.lat,
        lng=profile.lng,
        city=profile.city,
        diet=profile.diet,  # type: ignore[arg-type]
        allergens=list(profile.allergens or []),
        budget=profile.budget,
    )


def create_user_with_profile(session: Session, req: SignupRequest) -> User:
    existing = session.scalar(select(User).where(User.email == req.email))
    if existing is not None:
        raise AuthError(409, "EMAIL_EXISTS", "An account with this email already exists.")

    defaults = resolve_city_defaults(req.city)
    user = User(
        id=new_id("usr"),
        email=req.email,
        password_hash=hash_password(req.password),
        name=req.name.strip(),
        is_admin=False,
        is_eval=False,
    )
    profile = Profile(
        user_id=user.id,
        address=(req.address or str(defaults["address"])).strip(),
        lat=req.lat if req.lat is not None else float(defaults["lat"]),
        lng=req.lng if req.lng is not None else float(defaults["lng"]),
        city=str(defaults["city"]),
        diet=req.diet,
        allergens=list(req.allergens),
        budget=req.budget,
    )
    user.profile = profile
    session.add(user)
    session.commit()
    session.refresh(user)
    return user


def authenticate_user(session: Session, email: str, password: str) -> User:
    user = session.scalar(
        select(User).options(joinedload(User.profile)).where(User.email == email.strip().lower())
    )
    if user is None or not verify_password(password, user.password_hash):
        raise AuthError(401, "INVALID_CREDENTIALS", "Invalid email or password.")
    return user


def issue_token(
    session: Session, user_id: str, ttl_hours: int | None = None
) -> tuple[str, Token]:
    hours = ttl_hours if ttl_hours is not None else get_settings().token_ttl_hours
    raw_token = generate_bearer_token()
    token_row = Token(
        id=new_id("tok"),
        user_id=user_id,
        token_hash=hash_token(raw_token),
        expires_at=utcnow() + timedelta(hours=hours),
    )
    session.add(token_row)
    session.commit()
    session.refresh(token_row)
    return raw_token, token_row


def resolve_user_by_token(session: Session, raw_token: str) -> User | None:
    if not raw_token or not raw_token.strip():
        return None
    digest = hash_token(raw_token.strip())
    token_row = session.scalar(
        select(Token)
        .options(joinedload(Token.user).joinedload(User.profile))
        .where(Token.token_hash == digest)
    )
    if token_row is None or token_row.revoked_at is not None:
        return None
    if _ensure_utc(token_row.expires_at) <= utcnow():
        return None
    return token_row.user


def revoke_token(session: Session, raw_token: str) -> bool:
    if not raw_token or not raw_token.strip():
        return False
    digest = hash_token(raw_token.strip())
    token_row = session.scalar(select(Token).where(Token.token_hash == digest))
    if token_row is None or token_row.revoked_at is not None:
        return False
    token_row.revoked_at = utcnow()
    session.commit()
    return True


def create_eval_user_and_token(session: Session, req: EvalTokenRequest) -> tuple[User, str]:
    defaults = resolve_city_defaults(req.city)
    uid = new_id("usr")
    user = User(
        id=uid,
        email=f"eval-{uid}@eval.twiggy.local",
        password_hash="!eval-no-password-login",
        name=f"Eval User ({defaults['city']})",
        is_admin=False,
        is_eval=True,
    )
    user.profile = Profile(
        user_id=uid,
        address=str(defaults["address"]),
        lat=float(defaults["lat"]),
        lng=float(defaults["lng"]),
        city=str(defaults["city"]),
        diet=req.diet,
        allergens=list(req.allergens),
        budget=req.budget,
    )
    session.add(user)
    session.flush()
    raw_token, _ = issue_token(session, uid)
    session.refresh(user)
    return user, raw_token


def update_profile(session: Session, user: User, req: ProfileUpdateRequest) -> User:
    if user.profile is None:
        raise AuthError(404, "PROFILE_NOT_FOUND", "User profile not found.")
    profile = user.profile
    if req.name is not None:
        user.name = req.name.strip()
    if req.city is not None:
        defaults = resolve_city_defaults(req.city)
        profile.city = str(defaults["city"])
        if req.lat is None:
            profile.lat = float(defaults["lat"])
        if req.lng is None:
            profile.lng = float(defaults["lng"])
    if req.address is not None:
        profile.address = req.address.strip()
    if req.lat is not None:
        profile.lat = req.lat
    if req.lng is not None:
        profile.lng = req.lng
    if req.diet is not None:
        profile.diet = req.diet
    if req.allergens is not None:
        profile.allergens = list(req.allergens)
    if "budget" in req.model_fields_set:
        profile.budget = req.budget

    session.add(user)
    session.add(profile)
    session.commit()
    session.refresh(user)
    session.refresh(profile)
    return user


def get_user_order_or_none(session: Session, user_id: str, order_id: str) -> Order | None:
    """Strictly scope order lookup to the authenticated user_id."""
    return session.scalar(
        select(Order).where(Order.id == order_id, Order.user_id == user_id)
    )


def ensure_admin_user(session: Session, email: str, password: str) -> User | None:
    """Create or promote an admin user when ADMIN_PASSWORD is configured."""
    if not email.strip() or not password.strip():
        return None
    normalized_email = email.strip().lower()
    user = session.scalar(
        select(User).options(joinedload(User.profile)).where(User.email == normalized_email)
    )
    if user is not None:
        if not user.is_admin:
            user.is_admin = True
            session.commit()
            session.refresh(user)
        return user

    defaults = resolve_city_defaults("Bengaluru")
    uid = new_id("usr")
    user = User(
        id=uid,
        email=normalized_email,
        password_hash=hash_password(password),
        name="Twiggy Admin",
        is_admin=True,
        is_eval=False,
    )
    user.profile = Profile(
        user_id=uid,
        address=str(defaults["address"]),
        lat=float(defaults["lat"]),
        lng=float(defaults["lng"]),
        city=str(defaults["city"]),
        diet="nonveg",
        allergens=[],
        budget=None,
    )
    session.add(user)
    session.commit()
    session.refresh(user)
    return user
