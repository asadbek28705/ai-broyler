"""Kiruvchi xabarni qabul qilish: bazaga yozish, javob kutilgan xabarlarni yopish,
AI'ni chaqirish kerakmi - shuni hal qilish."""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass

from sqlalchemy import select

from app.brain import agent
from app.brain.roles import pick_role
from app.brain.tools import Ctx
from app.db import session
from app.models import Chat, InboundMessage, OutboundMessage
from app.services import followup
from app.telegram.messenger import clients, employee_by_tg

log = logging.getLogger("router")

# Bir chatda bir vaqtda bitta agent ishlasin (xabarlar tartibi buzilmasin)
_locks: dict[int, asyncio.Lock] = {}

TRIGGER_WORDS = ("buyurtma", "zakaz", "tarozi", "ombor", "excel", "hisobot", "otchet", "отчет", "atchyot", "chek", "to'lov", "tolov", "oplata", "qarz",
                 "topshiriq", "vazifa", "yig'ilish", "kasal", "kela olmayman", "kelolmayman", "ruxsat",
                 "tonna", "kg", "jo'natildi", "yuklandi", "so'yildi", "otpros", "bolnichniy")


@dataclass
class Incoming:
    tg_chat_id: int
    tg_message_id: int
    tg_user_id: int | None
    sender_name: str | None
    text: str | None
    media_path: str | None = None
    reply_to_msg_id: int | None = None
    is_private: bool = False
    mentions_agent: bool = False
    chat_title: str | None = None


async def _ensure_chat(inc: Incoming) -> Chat:
    async with session() as db:
        chat = (await db.execute(select(Chat).where(Chat.tg_chat_id == inc.tg_chat_id))).scalars().first()
        if not chat:
            chat = Chat(tg_chat_id=inc.tg_chat_id, title=inc.chat_title,
                        kind="private" if inc.is_private else "general")
            db.add(chat)
            await db.flush()
        elif inc.chat_title and chat.title != inc.chat_title:
            chat.title = inc.chat_title
        return chat


async def handle(inc: Incoming) -> None:
    chat = await _ensure_chat(inc)
    emp = await employee_by_tg(inc.tg_user_id)

    async with session() as db:
        db.add(InboundMessage(tg_chat_id=inc.tg_chat_id, tg_message_id=inc.tg_message_id,
                              tg_user_id=inc.tg_user_id, employee_id=emp.id if emp else None,
                              sender_name=(emp.full_name if emp else inc.sender_name), text=inc.text,
                              media_path=inc.media_path, reply_to_msg_id=inc.reply_to_msg_id))

    closed: list[OutboundMessage] = []
    if emp:
        closed = await followup.mark_replied(inc.tg_chat_id, emp.id, inc.reply_to_msg_id)

    # agentning xabariga reply qilinganmi?
    replied_to_agent = None
    if inc.reply_to_msg_id:
        async with session() as db:
            replied_to_agent = (await db.execute(select(OutboundMessage).where(
                OutboundMessage.tg_chat_id == inc.tg_chat_id,
                OutboundMessage.tg_message_id == inc.reply_to_msg_id))).scalars().first()

    if not _should_think(inc, chat, emp, closed, replied_to_agent):
        return

    trigger = [f"Yangi xabar ({'shaxsiy' if inc.is_private else 'guruh'}) "
               f"{(emp.full_name if emp else inc.sender_name) or ''} dan:"]
    trigger.append(f"\"{inc.text or ''}\"" + ((" + FAYL ilova qilingan" if inc.media_path.lower().endswith((".xlsx", ".xlsm")) else
                    " + RASM ilova qilingan (yuqorida)") if inc.media_path else ""))
    if replied_to_agent:
        trigger.append(f"Bu sizning xabaringizga javob: \"{replied_to_agent.text[:400]}\" "
                       f"(turi={replied_to_agent.kind}, {replied_to_agent.ref_type}#{replied_to_agent.ref_id})")
    for om in closed:
        if om is not replied_to_agent and om.ref_type:
            trigger.append(f"Javob kutilayotgan xabaringiz edi: ({om.kind} {om.ref_type}#{om.ref_id}) \"{om.text[:200]}\"")

    # Qaysi agent javob beradi: agentning xabariga javob bo'lsa - o'sha agent, aks holda mazmunga qarab
    ref = replied_to_agent or (closed[0] if closed else None)
    role = pick_role(inc.text, chat.kind, has_media=bool(inc.media_path),
                     ref_type=ref.ref_type if ref else None, previous_agent=ref.agent if ref else None)
    ctx = Ctx(chat_id=inc.tg_chat_id, reply_to=inc.tg_message_id, sender=emp, media_path=inc.media_path)
    lock = _locks.setdefault(inc.tg_chat_id, asyncio.Lock())
    async with lock:
        try:
            await agent.run("\n".join(trigger), ctx, role=role)
        except Exception:  # noqa: BLE001
            log.exception("agent xato")


def _should_think(inc: Incoming, chat: Chat, emp, closed, replied_to_agent) -> bool:
    """Har bir guruh xabariga AI chaqirilmaydi - faqat agentga tegishlilariga (tejash uchun)."""
    if inc.tg_user_id and inc.tg_user_id in (clients.agent_user_id, clients.bot_user_id):
        return False
    if inc.is_private or inc.mentions_agent or replied_to_agent or closed:
        return True
    if inc.media_path and chat.kind in ("client", "reports", "department", "management", "scale"):
        return True  # chek, hisobot rasmi
    text = (inc.text or "").lower()
    if any(w in text for w in TRIGGER_WORDS):
        return True
    if chat.kind == "client":
        return True
    return False

