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
from app.config import settings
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
                        kind="private" if inc.is_private else "general", enabled=inc.is_private)
            db.add(chat)
            await db.flush()
        elif inc.chat_title and chat.title != inc.chat_title:
            chat.title = inc.chat_title
        return chat


async def is_allowed(tg_chat_id: int, tg_user_id: int | None, is_private: bool) -> bool:
    """Agent bu xabarga tegishi mumkinmi. Ruxsatsiz chatlar o'qilmaydi va saqlanmaydi."""
    if not settings().tg_allowlist:
        return True
    if tg_user_id and tg_user_id in (clients.agent_user_id, clients.bot_user_id):
        return False
    if is_private:
        return await employee_by_tg(tg_user_id) is not None   # faqat xodimlar
    async with session() as db:
        chat = (await db.execute(select(Chat).where(Chat.tg_chat_id == tg_chat_id))).scalars().first()
    return bool(chat and chat.enabled)


async def handle(inc: Incoming) -> None:
    if not await is_allowed(inc.tg_chat_id, inc.tg_user_id, inc.is_private):
        return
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
    if emp and not emp.is_director and is_ack(inc.text) and not inc.media_path:
        # "xo'p", "rahmat", "ok" - AI chaqirilmaydi (tejash): javob qayd etildi, topshiriq qabul qilindi deb belgilanadi
        await _note_ack(emp, closed or ([replied_to_agent] if replied_to_agent else []), inc.text)
        return

    trigger = [f"Yangi xabar ({'shaxsiy' if inc.is_private else 'guruh'}) "
               f"{(emp.full_name if emp else inc.sender_name) or ''} dan:"]
    if not emp and not inc.is_private:
        trigger.insert(0, "Yozuvchi xodimlar ro'yxatida YO'Q (guruhning yangi a'zosi). Agar o'zini tanishtirgan bo'lsa "
                          "(ismi, bo'limi, lavozimi) - register_employee(is_sender=true) bilan ro'yxatga oling va qisqa, "
                          "iliq kutib oling. Bo'limini aytmagan bo'lsa - qaysi bo'limda ishlashini so'rang.")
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
    if emp:
        from app.services import onboarding
        if await onboarding.active_for(emp.id):
            role = "nazoratchi"     # o'rganish suhbati davom etmoqda
    ctx = Ctx(chat_id=inc.tg_chat_id, reply_to=inc.tg_message_id, sender=emp, media_path=inc.media_path,
              raw_sender_id=inc.tg_user_id)
    lock = _locks.setdefault(inc.tg_chat_id, asyncio.Lock())
    async with lock:
        try:
            await agent.run("\n".join(trigger), ctx, role=role)
        except Exception:  # noqa: BLE001
            log.exception("agent xato")


_ACK = {"xop", "xo'p", "hop", "ho'p", "хоп", "хўп", "ok", "okay", "ок", "ха", "ha", "хо", "rahmat", "raxmat", "рахмат",
        "раҳмат", "spasibo", "спасибо", "tushundim", "тушундим", "тушунарли", "tushunarli", "boldi", "бўлди", "болди",
        "mayli", "майли", "albatta", "албатта", "👍", "✅", "👌", "🙏", "+", "ок рахмат", "хоп рахмат", "xop rahmat"}


def is_ack(text: str | None) -> bool:
    import re as _re
    t = _re.sub(r"[!.,)(\s]+", " ", (text or "").lower()).strip()
    return bool(t) and len(t) <= 22 and (t in _ACK or all(w in _ACK for w in t.split()))


async def _note_ack(emp, refs, text: str | None) -> None:
    from app.models import Task, TaskUpdate
    async with session() as db:
        for om in refs:
            if om and om.ref_type == "task" and om.ref_id:
                t = await db.get(Task, om.ref_id)
                if t and t.status == "open":
                    t.status = "in_progress"
                    t.last_update = f"Qabul qildi: \"{(text or '').strip()[:40]}\""
                    db.add(TaskUpdate(task_id=t.id, author_id=emp.id, text=t.last_update))
    log.info("Qisqa tasdiq (AI'siz): %s — %s", emp.full_name, (text or "").strip()[:30])


def _should_think(inc: Incoming, chat: Chat, emp, closed, replied_to_agent) -> bool:
    """Har bir guruh xabariga AI chaqirilmaydi - faqat agentga tegishlilariga (tejash uchun)."""
    if inc.tg_user_id and inc.tg_user_id in (clients.agent_user_id, clients.bot_user_id):
        return False
    if inc.is_private or inc.mentions_agent or replied_to_agent or closed:
        return True
    if emp and emp.is_director and chat.enabled and len((inc.text or "").strip()) >= 3:
        return True  # rahbar guruhga yozgani - odatda agentga buyruq yoki savol
    if inc.media_path and chat.kind in ("client", "reports", "department", "management", "scale", "work"):
        return True  # chek, hisobot rasmi
    text = (inc.text or "").lower()
    if any(w in text for w in TRIGGER_WORDS):
        return True
    if chat.kind == "client":
        return True
    if chat.kind in ("department", "work", "reports", "management") and chat.enabled:
        # bo'lim guruhlari: savol, agentga murojaat va matnli hisobot/uzun ish xabarlari - javob beriladi
        if "?" in text or any(w in text for w in ("ai ", "ai,", "agent", "nazoratchi", "bot", "суний", "sun'iy", "suniy")):
            return True
        if len(text) >= 40:
            return True
    if chat.kind == "general" and chat.enabled:
        # asosiy ish guruhi: yangi odamlar o'zini tanishtiradi, xodimlar ish haqida yozadi - hammasini kuzatamiz
        if not emp:
            return len(text) >= 3
        return len(text) >= 15 or "?" in text or bool(inc.media_path)
    return False


async def recover_unanswered(minutes: int = 90) -> int:
    """Server qayta yonganda: javobsiz qolgan xabarlarni (agent ishlayotganda uzilgan) qayta qayta ishlaydi."""
    from datetime import timedelta

    from app.db import now
    since = now() - timedelta(minutes=minutes)
    async with session() as db:
        ins = (await db.execute(select(InboundMessage).where(InboundMessage.created_at >= since).order_by(
            InboundMessage.created_at))).scalars().all()
        todo = []
        for m in ins:
            if m.tg_user_id in (clients.agent_user_id, clients.bot_user_id):
                continue
            later_in = [x for x in ins if x.tg_chat_id == m.tg_chat_id and x.created_at > m.created_at]
            if later_in and m.tg_chat_id < 0:
                continue              # guruhda faqat oxirgi javobsiz xabar
            out = (await db.execute(select(OutboundMessage.id).where(
                OutboundMessage.tg_chat_id == m.tg_chat_id, OutboundMessage.sent_at >= m.created_at).limit(1))).first()
            if out:
                continue
            todo.append(m)
        items = [Incoming(tg_chat_id=m.tg_chat_id, tg_message_id=m.tg_message_id, tg_user_id=m.tg_user_id,
                          sender_name=m.sender_name, text=m.text, media_path=m.media_path,
                          reply_to_msg_id=m.reply_to_msg_id, is_private=m.tg_chat_id > 0) for m in todo]
        for m in todo:
            await db.delete(m)
    for inc in items:
        log.info("Javobsiz xabar qayta ishlanmoqda: %s %s", inc.sender_name, (inc.text or "")[:60])
        asyncio.create_task(handle(inc))
    return len(items)

