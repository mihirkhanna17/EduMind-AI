"""Email/password sign-in and bearer sessions for protected resources."""

from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, EmailStr
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.models import AuthSession, User

router = APIRouter(prefix="/auth", tags=["auth"])
bearer = HTTPBearer(auto_error=False)


def hash_password(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 100_000)
    return f"{salt}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    salt, _ = stored.split("$", 1)
    return secrets.compare_digest(hash_password(password, salt), stored)


class SignupRequest(BaseModel):
    email: EmailStr
    name: str
    password: str


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class UserOut(BaseModel):
    id: int
    email: str
    name: str
    access_token: str


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def _sign_in(db: AsyncSession, user: User) -> UserOut:
    token = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    await db.execute(delete(AuthSession).where(AuthSession.user_id == user.id, AuthSession.expires_at <= now))
    db.add(AuthSession(token_hash=token_hash(token), user_id=user.id, expires_at=now + timedelta(days=30)))
    await db.commit()
    return UserOut(id=user.id, email=user.email, name=user.name, access_token=token)


async def require_reader_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
    db: AsyncSession = Depends(get_db),
) -> int:
    if credentials:
        user_id = await db.scalar(select(AuthSession.user_id).where(
            AuthSession.token_hash == token_hash(credentials.credentials), AuthSession.expires_at > func.now(),
        ))
        if user_id is not None:
            return user_id
    raise HTTPException(401, "Sign in to open your study material.", headers={"WWW-Authenticate": "Bearer"})


@router.post("/signup", response_model=UserOut)
async def signup(req: SignupRequest, db: AsyncSession = Depends(get_db)):
    if await db.scalar(select(User).where(User.email == req.email)):
        raise HTTPException(409, "Email already registered")
    user = User(email=req.email, name=req.name, password_hash=hash_password(req.password))
    db.add(user)
    await db.flush()
    return await _sign_in(db, user)


@router.post("/login", response_model=UserOut)
async def login(req: LoginRequest, db: AsyncSession = Depends(get_db)):
    user = await db.scalar(select(User).where(User.email == req.email))
    if user is None or not user.password_hash or not verify_password(req.password, user.password_hash):
        raise HTTPException(401, "Invalid credentials")
    return await _sign_in(db, user)
