"""REST routes for authentication, profile management, and eval token creation."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.auth.dependencies import extract_bearer_token, get_current_user
from app.auth.schemas import (
    AuthResponse,
    EvalTokenRequest,
    EvalTokenResponse,
    LoginRequest,
    ProfileResponse,
    ProfileUpdateRequest,
    SignupRequest,
)
from app.auth.security import SlidingWindowRateLimiter
from app.auth.service import (
    AuthError,
    authenticate_user,
    build_profile_response,
    create_eval_user_and_token,
    create_user_with_profile,
    issue_token,
    revoke_token,
    update_profile,
)
from app.config import get_settings
from app.db import get_db
from app.models import User

router = APIRouter(prefix="/api", tags=["auth"])

_eval_rate_limiter = SlidingWindowRateLimiter(
    max_requests=get_settings().eval_rate_limit_per_min,
    window_seconds=60,
)


def get_eval_rate_limiter() -> SlidingWindowRateLimiter:
    return _eval_rate_limiter


@router.post("/auth/signup", response_model=AuthResponse, status_code=status.HTTP_201_CREATED)
def signup(
    payload: SignupRequest,
    session: Session = Depends(get_db),  # noqa: B008
) -> AuthResponse:
    try:
        user = create_user_with_profile(session, payload)
    except AuthError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": exc.message},
        ) from exc
    raw_token, token_row = issue_token(session, user.id)
    return AuthResponse(
        token=raw_token,
        expires_at=token_row.expires_at.isoformat(),
        profile=build_profile_response(user),
    )


@router.post("/auth/login", response_model=AuthResponse)
def login(
    payload: LoginRequest,
    session: Session = Depends(get_db),  # noqa: B008
) -> AuthResponse:
    try:
        user = authenticate_user(session, payload.email, payload.password)
    except AuthError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": exc.message},
        ) from exc
    raw_token, token_row = issue_token(session, user.id)
    return AuthResponse(
        token=raw_token,
        expires_at=token_row.expires_at.isoformat(),
        profile=build_profile_response(user),
    )


@router.post("/auth/logout")
def logout(
    request: Request,
    _: User = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_db),  # noqa: B008
) -> dict[str, bool]:
    raw_token = extract_bearer_token(request)
    if raw_token:
        revoke_token(session, raw_token)
    return {"ok": True}


@router.get("/profile", response_model=ProfileResponse)
def get_my_profile(
    user: User = Depends(get_current_user),  # noqa: B008
) -> ProfileResponse:
    return build_profile_response(user)


@router.patch("/profile", response_model=ProfileResponse)
def patch_my_profile(
    payload: ProfileUpdateRequest,
    user: User = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_db),  # noqa: B008
) -> ProfileResponse:
    try:
        updated = update_profile(session, user, payload)
    except AuthError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": exc.message},
        ) from exc
    return build_profile_response(updated)


@router.post("/eval/token", response_model=EvalTokenResponse)
def eval_token(
    payload: EvalTokenRequest,
    request: Request,
    session: Session = Depends(get_db),  # noqa: B008
) -> EvalTokenResponse:
    client_ip = request.client.host if request.client else "unknown"
    if not _eval_rate_limiter.allow(client_ip):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail={
                "code": "RATE_LIMITED",
                "message": "Too many eval token requests; retry shortly.",
            },
        )
    _, raw_token = create_eval_user_and_token(session, payload)
    return EvalTokenResponse(token=raw_token)
