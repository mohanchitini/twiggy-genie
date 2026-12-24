"""FastAPI authentication dependencies resolving user_id strictly from bearer tokens."""

from __future__ import annotations

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.auth.service import resolve_user_by_token
from app.db import get_db
from app.models import User


def extract_bearer_token(request: Request) -> str | None:
    header = request.headers.get("authorization")
    if not header:
        return None
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None
    return token.strip()


def get_current_user(
    request: Request,
    session: Session = Depends(get_db),  # noqa: B008
) -> User:
    raw_token = extract_bearer_token(request)
    if raw_token is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "AUTH_REQUIRED", "message": "Missing or invalid Bearer token."},
            headers={"WWW-Authenticate": "Bearer"},
        )
    user = resolve_user_by_token(session, raw_token)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "INVALID_TOKEN", "message": "Token is invalid, expired, or revoked."},
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


def get_admin_user(
    user: User = Depends(get_current_user),  # noqa: B008
) -> User:
    if not user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "ADMIN_REQUIRED", "message": "Admin access is required."},
        )
    return user
