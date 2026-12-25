"""Login API va ruxsat tekshiruvlari.

- Brauzer (boshliq, admin): httpOnly cookie `sid`.
- Mashinalar (kamera/tarozi serveri): `Authorization: Bearer <API_TOKEN>`.
"""
from __future__ import annotations

import hmac

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel

from app.auth import service
from app.auth.models import User
from app.config import settings

COOKIE = "sid"
router = APIRouter(prefix="/api/auth", tags=["auth"])


def _machine_ok(authorization: str, token_q: str | None) -> bool:
    t = authorization.removeprefix("Bearer ").strip() or (token_q or "")
    return bool(t) and hmac.compare_digest(t, settings().api_token)


async def current_user(request: Request) -> User:
    u = await service.user_by_token(request.cookies.get(COOKIE))
    if not u:
        raise HTTPException(401, "Kirish talab qilinadi")
    return u


async def any_auth(request: Request, authorization: str = Header(default=""), token: str | None = None):
    """Foydalanuvchi (cookie) yoki mashina (API token) - o'qish uchun."""
    if _machine_ok(authorization, token):
        return None
    u = await service.user_by_token(request.cookies.get(COOKIE))
    if not u:
        raise HTTPException(401, "Kirish talab qilinadi")
    request.state.user = u
    return u


def machine_only(authorization: str = Header(default=""), token: str | None = None):
    if not _machine_ok(authorization, token):
        raise HTTPException(401, "Token noto'g'ri")


def require_role(*roles: str):
    async def dep(request: Request, authorization: str = Header(default=""), token: str | None = None):
        if _machine_ok(authorization, token):
            return None  # ichki/servis chaqiruvlar
        u = await current_user(request)
        if u.role not in roles:
            raise HTTPException(403, "Bu amal uchun ruxsat yo'q")
        request.state.user = u
        return u
    return dep


class LoginIn(BaseModel):
    username: str
    password: str


def _me(u: User) -> dict:
    return {"id": u.id, "username": u.username, "full_name": u.full_name, "role": u.role, "lang": u.lang}


@router.post("/login")
async def login(p: LoginIn, request: Request, response: Response):
    res = await service.login(p.username, p.password, request.client.host if request.client else None,
                              request.headers.get("user-agent"))
    if not res:
        raise HTTPException(401, "Login yoki parol noto'g'ri")
    token, u = res
    response.set_cookie(COOKIE, token, httponly=True, samesite="lax", secure=settings().cookie_secure,
                        max_age=service.SESSION_DAYS * 86400, path="/")
    return _me(u)


@router.post("/logout")
async def logout(request: Request, response: Response):
    await service.logout(request.cookies.get(COOKIE))
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@router.get("/me")
async def me(u: User = Depends(current_user)):
    return _me(u)


class PrefsIn(BaseModel):
    lang: str


@router.patch("/me")
async def update_me(p: PrefsIn, u: User = Depends(current_user)):
    if p.lang not in ("uz", "ru"):
        raise HTTPException(400, "lang: uz | ru")
    from app.db import session
    async with session() as db:
        (await db.get(User, u.id)).lang = p.lang
    return {"ok": True}


class PasswordIn(BaseModel):
    old_password: str
    new_password: str


@router.post("/password")
async def change_password(p: PasswordIn, u: User = Depends(current_user)):
    if not service.verify_password(p.old_password, u.password_hash):
        raise HTTPException(400, "Eski parol noto'g'ri")
    try:
        await service.set_password(u.id, p.new_password)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return {"ok": True}
