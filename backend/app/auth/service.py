from __future__ import annotations

import hashlib
import secrets
from datetime import timedelta

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from sqlalchemy import delete, select

from app.auth.models import ROLES, User, UserSession
from app.db import now, session

SESSION_DAYS = 30
_ph = PasswordHasher()


def hash_password(pw: str) -> str:
    if len(pw) < 8:
        raise ValueError("Parol kamida 8 belgidan iborat bo'lishi kerak")
    return _ph.hash(pw)


def verify_password(pw: str, hashed: str) -> bool:
    try:
        return _ph.verify(hashed, pw)
    except (VerifyMismatchError, InvalidHashError):
        return False


def _sid(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def create_user(username: str, password: str, full_name: str, role: str = "viewer", lang: str = "uz",
                      employee_id: int | None = None) -> User:
    if role not in ROLES:
        raise ValueError(f"Rol noto'g'ri: {role}")
    async with session() as db:
        if (await db.execute(select(User).where(User.username == username.lower()))).scalar_one_or_none():
            raise ValueError("Bu login band")
        u = User(username=username.lower(), password_hash=hash_password(password), full_name=full_name, role=role,
                 lang=lang, employee_id=employee_id)
        db.add(u)
        await db.flush()
        return u


async def set_password(user_id: int, password: str) -> None:
    async with session() as db:
        u = await db.get(User, user_id)
        u.password_hash = hash_password(password)
        await db.execute(delete(UserSession).where(UserSession.user_id == user_id))


async def login(username: str, password: str, ip: str | None = None, ua: str | None = None) -> tuple[str, User] | None:
    async with session() as db:
        u = (await db.execute(select(User).where(User.username == username.lower().strip()))).scalar_one_or_none()
        if not u or not u.active or not verify_password(password, u.password_hash):
            return None
        if _ph.check_needs_rehash(u.password_hash):
            u.password_hash = _ph.hash(password)
        token = secrets.token_urlsafe(32)
        db.add(UserSession(id=_sid(token), user_id=u.id, expires_at=now() + timedelta(days=SESSION_DAYS),
                           ip=ip, user_agent=(ua or "")[:300]))
        u.last_login_at = now()
        return token, u


async def user_by_token(token: str | None) -> User | None:
    if not token:
        return None
    async with session() as db:
        s = await db.get(UserSession, _sid(token))
        if not s or s.expires_at < now():
            return None
        u = await db.get(User, s.user_id)
        return u if u and u.active else None


async def logout(token: str | None) -> None:
    if token:
        async with session() as db:
            await db.execute(delete(UserSession).where(UserSession.id == _sid(token)))
