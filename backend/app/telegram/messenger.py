"""Yagona xabar yuborish qatlami: userbot (asosiy) va rasmiy bot (tugmalar uchun).

Agent xabarni userbot orqali yuboradi - guruhda oddiy a'zo kabi ko'rinadi va
xabar o'qilganini ko'ra oladi. Tugma kerak bo'lsa ("✅ Qabul qildim") rasmiy bot ishlatiladi.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import timedelta

from sqlalchemy import select

from app.config import settings
from app.db import now, session
from app.models import AuditLog, Employee, OutboundMessage

log = logging.getLogger("messenger")


@dataclass
class Button:
    text: str
    data: str


@dataclass
class _Clients:
    userbot: object | None = None  # telethon.TelegramClient
    bot: object | None = None      # aiogram.Bot
    agent_user_id: int | None = None
    bot_user_id: int | None = None
    dry_run_log: list = field(default_factory=list)  # test/offline rejim uchun


clients = _Clients()


async def _send_userbot(chat_id: int, text: str, reply_to: int | None, file: str | None) -> int | None:
    ub = clients.userbot
    if ub is None:
        return None
    if file:
        msg = await ub.send_file(chat_id, file, caption=text, reply_to=reply_to)
    else:
        msg = await ub.send_message(chat_id, text, reply_to=reply_to, link_preview=False)
    return msg.id


async def _send_bot(chat_id: int, text: str, reply_to: int | None, buttons: list[list[Button]] | None,
                    file: str | None) -> int | None:
    bot = clients.bot
    if bot is None:
        return None
    from aiogram.types import FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup, ReplyParameters

    markup = None
    if buttons:
        markup = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=b.text, callback_data=b.data) for b in row] for row in buttons
        ])
    rp = ReplyParameters(message_id=reply_to, allow_sending_without_reply=True) if reply_to else None
    if file and file.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
        msg = await bot.send_photo(chat_id, FSInputFile(file), caption=text, reply_markup=markup,
                                   reply_parameters=rp)
    elif file:
        msg = await bot.send_document(chat_id, FSInputFile(file), caption=text, reply_markup=markup,
                                      reply_parameters=rp)
    else:
        msg = await bot.send_message(chat_id, text, reply_markup=markup, reply_parameters=rp)
    return msg.message_id


def _strip_signatures(text: str) -> str:
    """Agent imzoni matnga o'zi yozib qo'ygan bo'lsa (🧭 Nazoratchi) - takrorlanmasin."""
    import re
    from app.brain.roles import ROLES, signature
    sigs = {re.sub(r"<[^>]+>", "", signature(r)).strip() for r in ROLES}
    lines = text.split("\n")
    while lines and re.sub(r"<[^>]+>", "", lines[0]).strip() in sigs:
        lines.pop(0)
    return "\n".join(lines)


async def send(
    chat_id: int,
    text: str,
    *,
    employee_id: int | None = None,
    kind: str = "info",
    ref_type: str | None = None,
    ref_id: int | None = None,
    requires_reply: bool = False,
    buttons: list[list[Button]] | None = None,
    reply_to: int | None = None,
    file: str | None = None,
    prefer: str = "userbot",
    agent: str | None = None,
    sign: bool | None = None,
    _from_queue: bool = False,
) -> OutboundMessage:
    """Xabar yuboradi va (kerak bo'lsa) javobni nazorat qilish uchun bazaga yozadi.

    Xabar qaysi agent nomidan ketayotgani boshiga qo'shiladi ("🧮 Buxgalter").
    """
    from app.brain.roles import current_role, signature
    from app.services import quiet

    agent = agent or current_role.get()
    if not _from_queue and quiet.is_quiet() and not quiet.allowed(chat_id, kind) and not file:
        # tungi tinch vaqt: hech kim bezovta qilinmaydi - ertalab yuboriladi
        quiet.enqueue(chat_id, text, {
            "employee_id": employee_id, "kind": kind, "ref_type": ref_type, "ref_id": ref_id,
            "requires_reply": requires_reply, "reply_to": reply_to, "prefer": prefer, "agent": agent, "sign": sign,
            "buttons": [[{"text": b.text, "data": b.data} for b in row] for row in buttons] if buttons else None})
        return OutboundMessage(tg_chat_id=chat_id, employee_id=employee_id, kind=kind, text=text, via="queued",
                               requires_reply=False, resolved=True)
    if sign if sign is not None else settings().sign_messages:
        text = f"{signature(agent)}\n{_strip_signatures(text)}"
    via, msg_id, errors = None, None, []

    async def attempt(name, fn):
        nonlocal via, msg_id
        if msg_id is not None:
            return
        try:
            via, msg_id = name, await fn()
        except Exception as e:  # noqa: BLE001
            errors.append(f"{name}: {e}")
            log.warning("%s orqali yuborilmadi chat=%s: %s", name, chat_id, e)

    # Tugmali xabar bot orqali ketadi; bot odamga birinchi yoza olmasa - userbot (tugmasiz) bilan.
    if clients.bot is not None and (buttons or prefer == "bot"):
        await attempt("bot", lambda: _send_bot(chat_id, text, reply_to, buttons, file))
    if clients.userbot is not None:
        await attempt("userbot", lambda: _send_userbot(chat_id, text, reply_to, file))
    if clients.bot is not None and not (buttons or prefer == "bot"):
        await attempt("bot", lambda: _send_bot(chat_id, text, reply_to, buttons, file))

    if msg_id is None:
        # "dry" - Telegram umuman ulanmagan (test/demo); "failed" - ulangan, lekin yetkazilmadi.
        via = "failed" if errors else "dry"
        clients.dry_run_log.append((chat_id, text))
        log.log(logging.ERROR if errors else logging.INFO, "[%s] -> %s: %s | %s", via.upper(), chat_id, text[:200],
                "; ".join(errors))

    s = settings()
    async with session() as db:
        om = OutboundMessage(
            tg_chat_id=chat_id, tg_message_id=msg_id, via=via, agent=agent, employee_id=employee_id, text=text,
            kind=kind, ref_type=ref_type, ref_id=ref_id, requires_reply=requires_reply,
            next_check_at=(now() + timedelta(minutes=min(s.reply_wait_min, s.unread_wait_min)))
            if requires_reply and via != "failed" else None,
            resolved=not requires_reply or via == "failed",   # yetib bormagan xabarga "nega javob yo'q" deyilmaydi
        )
        db.add(om)
        db.add(AuditLog(actor=agent, action="send", details=f"{chat_id}: {text[:500]}"))
        await db.flush()
        return om


async def send_to_employee(emp: Employee, text: str, **kw) -> OutboundMessage | None:
    """Xodimga shaxsiy xabar. Telegram ID bo'lmasa - bo'lim guruhida @mention bilan."""
    if emp.tg_user_id:
        om = await send(emp.tg_user_id, text, employee_id=emp.id, **kw)
        if om.via != "failed":
            return om
        log.warning("%s ga shaxsiy yozib bo'lmadi - guruhda belgilab yozamiz", emp.full_name)
    group = None
    if emp.department_id:
        from app.models import Department
        async with session() as db:
            dep = await db.get(Department, emp.department_id)
        group = dep.group_chat_id if dep else None
    if not group:          # bo'lim guruhi yo'q - asosiy ish guruhi
        from app.models import Chat
        async with session() as db:
            c = (await db.execute(select(Chat).where(Chat.enabled.is_(True), Chat.tg_chat_id < 0,
                                                     Chat.kind == "general"))).scalars().first()
        group = c.tg_chat_id if c else None
    if group:
        return await send(group, f"{mention(emp)}, {text}", employee_id=emp.id, **kw)
    log.warning("Xodim %s ga yuborish imkoni yo'q (Telegram ID yo'q)", emp.full_name)
    return None


def mention(emp: Employee) -> str:
    if emp.tg_username:
        return f"@{emp.tg_username}"
    if emp.tg_user_id:      # username yo'q - ism ustiga bosiladigan belgi (bildirishnoma boradi)
        import html
        return f'<a href="tg://user?id={emp.tg_user_id}">{html.escape(emp.address_as or emp.full_name)}</a>'
    return emp.full_name


async def employee_by_tg(tg_user_id: int | None) -> Employee | None:
    if not tg_user_id:
        return None
    async with session() as db:
        return (await db.execute(select(Employee).where(Employee.tg_user_id == tg_user_id))).scalar_one_or_none()
