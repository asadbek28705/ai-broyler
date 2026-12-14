"""Sozlash sahifasi uchun API: Claude kaliti, Telegram bot, agent akkaunti (SMS kod bilan kirish),
guruhlarni belgilash, xodimlarni Telegram bilan bog'lash, sinov xabari."""
from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, select

from app import runtime
from app.config import settings
from app.db import session
from app.models import Chat, Client, Department, Employee, InboundMessage
from app.telegram.messenger import clients, send

log = logging.getLogger("setup")


router = APIRouter(prefix="/api/setup")
_pending: dict = {}  # telefon orqali kirish jarayoni


def mask(v: str | None) -> str | None:
    return (v[:6] + "…" + v[-4:]) if v and len(v) > 12 else ("***" if v else None)


@router.get("/status")
async def status():
    s = settings()
    async with session() as db:
        n_emp = (await db.execute(select(func.count(Employee.id)))).scalar_one()
        n_emp_tg = (await db.execute(select(func.count(Employee.id)).where(Employee.tg_user_id.is_not(None)))).scalar_one()
        n_chats = (await db.execute(select(func.count(Chat.id)).where(Chat.kind != "private"))).scalar_one()
        kinds = dict((await db.execute(select(Chat.kind, func.count(Chat.id)).group_by(Chat.kind))).all())
        director = (await db.execute(select(func.count(Employee.id)).where(Employee.is_director.is_(True)))).scalar_one()
    ub_name = None
    if clients.userbot is not None:
        try:
            me = await clients.userbot.get_me()
            ub_name = f"{me.first_name or ''} @{me.username}" if me.username else me.first_name
        except Exception:  # noqa: BLE001
            ub_name = "ulangan"
    bot_name = None
    if clients.bot is not None:
        try:
            bot_name = "@" + (await clients.bot.me()).username
        except Exception:  # noqa: BLE001
            bot_name = "ulangan"
    from datetime import timedelta

    from app.db import now
    from app.models import Weighing
    from app.services.presence import LIVE
    async with session() as db:
        last_w = (await db.execute(select(func.max(Weighing.ts)))).scalar_one()
    return {
        "cameras_online": sum(1 for v in LIVE.values() if (now() - v["ts"]).total_seconds() < 30),
        "scale_recent": bool(last_w and now() - last_w < timedelta(hours=12)),
        "anthropic": {"set": bool(s.anthropic_api_key), "masked": mask(s.anthropic_api_key), "model": s.llm_model},
        "bot": {"connected": clients.bot is not None, "name": bot_name, "set": bool(s.tg_bot_token)},
        "userbot": {"connected": clients.userbot is not None, "name": ub_name, "api_set": bool(s.tg_api_id),
                    "pending": bool(_pending)},
        "org": {"employees": n_emp, "employees_with_tg": n_emp_tg, "chats": n_chats, "chat_kinds": kinds,
                "director": bool(director)},
    }


class KeyIn(BaseModel):
    key: str


@router.post("/anthropic")
async def set_anthropic(k: KeyIn):
    import anthropic
    key = k.key.strip()
    try:
        c = anthropic.AsyncAnthropic(api_key=key)
        m = await c.models.retrieve(settings().llm_model)
    except anthropic.AuthenticationError as e:
        raise HTTPException(400, "Kalit noto'g'ri") from e
    except anthropic.APIError as e:
        raise HTTPException(400, f"Claude API xatosi: {e}") from e
    runtime.save_env(anthropic_api_key=key)
    from app.brain import agent
    agent._client = None
    return {"ok": True, "model": m.id}


@router.post("/bot")
async def set_bot(k: KeyIn):
    from aiogram import Bot
    token = k.key.strip()
    try:
        b = Bot(token)
        me = await b.me()
        await b.session.close()
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"Bot token noto'g'ri: {e}") from e
    runtime.save_env(tg_bot_token=token)
    name = await runtime.start_bot()
    return {"ok": True, "username": name or me.username}


class TgStart(BaseModel):
    api_id: int
    api_hash: str
    phone: str


@router.post("/telegram/start")
async def tg_start(p: TgStart):
    from telethon import TelegramClient
    runtime.save_env(tg_api_id=p.api_id, tg_api_hash=p.api_hash.strip())
    if clients.userbot is not None:
        await clients.userbot.disconnect()
        clients.userbot = None
    c = TelegramClient(settings().tg_session, p.api_id, p.api_hash.strip())
    await c.connect()
    if await c.is_user_authorized():
        name = await runtime.start_userbot(c)
        return {"ok": True, "authorized": True, "name": name}
    try:
        sent = await c.send_code_request(p.phone.strip())
    except Exception as e:  # noqa: BLE001
        await c.disconnect()
        raise HTTPException(400, f"Kod yuborilmadi: {e}") from e
    _pending.update(client=c, phone=p.phone.strip(), hash=sent.phone_code_hash)
    return {"ok": True, "authorized": False, "message": "Telegramga kod yuborildi"}


class TgCode(BaseModel):
    code: str | None = None
    password: str | None = None


@router.post("/telegram/code")
async def tg_code(p: TgCode):
    from telethon.errors import SessionPasswordNeededError
    c = _pending.get("client")
    if not c:
        raise HTTPException(400, "Avval telefon raqamni yuboring")
    try:
        if p.password and not p.code:
            await c.sign_in(password=p.password)
        else:
            await c.sign_in(phone=_pending["phone"], code=p.code.strip(), phone_code_hash=_pending["hash"])
    except SessionPasswordNeededError:
        if not p.password:
            return {"ok": False, "need_password": True}
        await c.sign_in(password=p.password)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"Kirib bo'lmadi: {e}") from e
    _pending.clear()
    name = await runtime.start_userbot(c)
    return {"ok": True, "name": name}


@router.get("/dialogs")
async def dialogs():
    """Agent a'zo bo'lgan guruhlar (userbot) + bazadagi barcha chatlar."""
    out: dict[int, dict] = {}
    if clients.userbot is not None:
        async for d in clients.userbot.iter_dialogs(limit=300):
            if d.is_group or d.is_channel:
                out[d.id] = {"tg_chat_id": d.id, "title": d.name, "members": getattr(d.entity, "participants_count", None)}
    async with session() as db:
        for c in (await db.execute(select(Chat).where(Chat.kind != "private"))).scalars():
            out.setdefault(c.tg_chat_id, {"tg_chat_id": c.tg_chat_id, "title": c.title})
            out[c.tg_chat_id].update(kind=c.kind, department_id=c.department_id, client_id=c.client_id)
        deps = [{"id": d.id, "name": d.name} for d in (await db.execute(select(Department))).scalars()]
        cls = [{"id": c.id, "name": c.name} for c in (await db.execute(select(Client))).scalars()]
    return {"chats": sorted(out.values(), key=lambda x: x.get("title") or ""), "departments": deps, "clients": cls}


@router.get("/unknown-users")
async def unknown_users():
    """Agentga/botga yozgan, lekin xodimlar ro'yxatida yo'q odamlar - bir bosishda bog'lash uchun."""
    async with session() as db:
        known = {e.tg_user_id for e in (await db.execute(select(Employee))).scalars() if e.tg_user_id}
        rows = (await db.execute(select(InboundMessage.tg_user_id, InboundMessage.sender_name,
                                        func.max(InboundMessage.created_at)).where(
            InboundMessage.tg_user_id.is_not(None)).group_by(InboundMessage.tg_user_id, InboundMessage.sender_name))).all()
    ignore = {clients.agent_user_id, clients.bot_user_id}
    return [{"tg_user_id": u, "name": n, "last": t} for u, n, t in rows if u not in known and u not in ignore]


class LinkIn(BaseModel):
    employee_id: int
    tg_user_id: int
    tg_username: str | None = None


@router.post("/link")
async def link(p: LinkIn):
    async with session() as db:
        e = await db.get(Employee, p.employee_id)
        if not e:
            raise HTTPException(404)
        e.tg_user_id = p.tg_user_id
        if p.tg_username:
            e.tg_username = p.tg_username.lstrip("@")
    return {"ok": True}


class TestMsg(BaseModel):
    tg_chat_id: int | None = None
    employee_id: int | None = None
    text: str = "Sinov xabari: AI agent ulandi ✅"


@router.post("/test-message")
async def test_message(p: TestMsg):
    if clients.userbot is None and clients.bot is None:
        raise HTTPException(400, "Telegram ulanmagan")
    chat = p.tg_chat_id
    if p.employee_id:
        async with session() as db:
            e = await db.get(Employee, p.employee_id)
        chat = e.tg_user_id if e else None
    if not chat:
        raise HTTPException(400, "Chat tanlanmagan")
    om = await send(chat, p.text, agent="nazoratchi")
    if om.via == "dry":
        raise HTTPException(400, "Yuborilmadi - loglarni tekshiring (agent shu chatga a'zomi?)")
    return {"ok": True, "via": om.via}


@router.post("/agent-test")
async def agent_test():
    """Claude ishlayotganini tekshirish: agentga savol beramiz, javobini qaytaramiz (Telegramga yubormaydi)."""
    import anthropic
    s = settings()
    if not s.anthropic_api_key:
        raise HTTPException(400, "Claude kaliti kiritilmagan")
    c = anthropic.AsyncAnthropic(api_key=s.anthropic_api_key)
    r = await c.messages.create(model=s.llm_model, max_tokens=400, output_config={"effort": "low"},
                                messages=[{"role": "user", "content":
                                           "Siz broyler fermaning AI nazoratchisiz. O'zbek tilida bir gap bilan "
                                           "o'zingizni tanishtiring."}])
    return {"ok": True, "reply": "".join(b.text for b in r.content if b.type == "text")}
