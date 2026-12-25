"""Rasmiy Telegram bot: tugmalar ('✅ Qabul qildim', yig'ilishga 'Kelaman'), ro'yxatdan o'tish.

Userbot bo'lmasa, bot ham guruhdagi xabarlarni qabul qilib agentga uzata oladi
(BotFather -> /setprivacy -> Disable qilish kerak).
"""
from __future__ import annotations

import logging

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.filters import CommandStart
from aiogram.types import CallbackQuery, Message
from sqlalchemy import select

from app.config import ROOT, settings
from app.db import now, session
from app.models import Escalation, MeetingInvite, OutboundMessage, Task
from app.router import Incoming, handle
from app.telegram.messenger import clients, employee_by_tg

log = logging.getLogger("bot")
dp = Dispatcher()


@dp.message(CommandStart())
async def on_start(m: Message):
    emp = await employee_by_tg(m.from_user.id)
    if emp:
        await m.answer(f"Assalomu alaykum, {emp.full_name}! Men korxona nazoratchisiman. "
                       f"Topshiriq, yig'ilish va hisobotlar bo'yicha shu yerda yozishaman.")
    else:
        await m.answer(f"Assalomu alaykum! Sizning Telegram ID: <code>{m.from_user.id}</code>\n"
                       f"Uni administratorga yuboring - sizni xodimlar ro'yxatiga qo'shadi.")


@dp.callback_query(F.data == "ack")
async def on_ack(cq: CallbackQuery):
    emp = await employee_by_tg(cq.from_user.id)
    if not emp:
        return await cq.answer("Siz ro'yxatda yo'qsiz", show_alert=True)
    async with session() as db:
        items = (await db.execute(select(OutboundMessage).where(
            OutboundMessage.employee_id == emp.id, OutboundMessage.resolved.is_(False),
            OutboundMessage.tg_chat_id == cq.message.chat.id))).scalars().all()
        for om in items:
            om.acked_at = om.read_at = now()
            om.resolved = True
    await cq.answer("Qabul qilindi ✅")


@dp.callback_query(F.data.startswith("task:"))
async def on_task(cq: CallbackQuery):
    _, tid, action = cq.data.split(":")
    emp = await employee_by_tg(cq.from_user.id)
    async with session() as db:
        t = await db.get(Task, int(tid))
        if not t or not emp or t.assignee_id != emp.id:
            return await cq.answer("Bu topshiriq sizga tegishli emas", show_alert=True)
        if action == "ack":
            t.status = "in_progress" if t.status == "open" else t.status
        elif action == "done":
            t.status, t.closed_at, t.next_checkin_at = "done", now(), None
        for om in (await db.execute(select(OutboundMessage).where(
                OutboundMessage.ref_type == "task", OutboundMessage.ref_id == t.id,
                OutboundMessage.resolved.is_(False)))).scalars():
            om.acked_at, om.resolved = now(), True
    await cq.answer("Bajarildi deb belgilandi ✔️" if action == "done" else "Qabul qilindi ✅")
    if action == "done":
        await cq.message.answer(f"✔️ #{tid} topshiriq bajarildi - {emp.full_name}. Rahmat!")


@dp.callback_query(F.data.startswith("meet:"))
async def on_meet(cq: CallbackQuery):
    _, inv_id, ans = cq.data.split(":")
    emp = await employee_by_tg(cq.from_user.id)
    async with session() as db:
        inv = await db.get(MeetingInvite, int(inv_id))
        if not inv or not emp or inv.employee_id != emp.id:
            return await cq.answer("Bu taklif sizga emas", show_alert=True)
        if ans == "yes":
            inv.status = "accepted"
        for om in (await db.execute(select(OutboundMessage).where(
                OutboundMessage.ref_type == "meeting", OutboundMessage.ref_id == inv.meeting_id,
                OutboundMessage.employee_id == emp.id, OutboundMessage.resolved.is_(False)))).scalars():
            om.acked_at, om.resolved = now(), True
        meeting_id = inv.meeting_id
    if ans == "yes":
        return await cq.answer("Rahmat, kutamiz ✅")
    await cq.answer()
    # "Kela olmayman" -> AI sababini so'raydi va qoidaga ko'ra hal qiladi
    await handle(Incoming(tg_chat_id=cq.message.chat.id, tg_message_id=cq.message.message_id,
                          tg_user_id=cq.from_user.id, sender_name=emp.full_name,
                          text=f"[tugma] Yig'ilishga (meeting_id={meeting_id}) kela olmayman deb bosdi. "
                               f"Sababini so'rang.", is_private=cq.message.chat.type == "private"))


@dp.callback_query(F.data.startswith("esc:"))
async def on_esc(cq: CallbackQuery):
    _, esc_id, idx = cq.data.split(":")
    from app.config import policy
    opts = policy().get("escalation", {}).get("head_options", [])
    choice = opts[int(idx)] if int(idx) < len(opts) else idx
    emp = await employee_by_tg(cq.from_user.id)
    async with session() as db:
        esc = await db.get(Escalation, int(esc_id))
    if not esc or not emp or (esc.head_id != emp.id and not emp.is_director):
        return await cq.answer("Bu sizga tegishli emas", show_alert=True)
    await cq.answer(f"Tanlandi: {choice}")
    await handle(Incoming(tg_chat_id=cq.message.chat.id, tg_message_id=cq.message.message_id,
                          tg_user_id=cq.from_user.id, sender_name=emp.full_name,
                          text=f"[tugma] Eskalatsiya #{esc_id} bo'yicha qarorim: {choice}",
                          is_private=cq.message.chat.type == "private"))


@dp.message()
async def on_any(m: Message):
    # Userbot ishlayotgan bo'lsa, guruh xabarlarini u qabul qiladi (takrorlanmasin)
    if clients.userbot is not None and m.chat.type != "private":
        return
    from app.router import is_allowed
    if not await is_allowed(m.chat.id, m.from_user.id if m.from_user else None, m.chat.type == "private"):
        return
    media_path = None
    d = ROOT / "data" / "media"
    d.mkdir(parents=True, exist_ok=True)
    if m.photo:
        media_path = str(d / f"bot_{m.chat.id}_{m.message_id}.jpg")
        await m.bot.download(m.photo[-1], destination=media_path)
    elif m.document and (m.document.file_name or "").lower().endswith((".xlsx", ".xlsm", ".jpg", ".jpeg", ".png")):
        ext = "." + m.document.file_name.rsplit(".", 1)[-1].lower()
        media_path = str(d / f"bot_{m.chat.id}_{m.message_id}{ext}")
        await m.bot.download(m.document, destination=media_path)
    me = await m.bot.me()
    text = m.text or m.caption
    await handle(Incoming(
        tg_chat_id=m.chat.id, tg_message_id=m.message_id, tg_user_id=m.from_user.id if m.from_user else None,
        sender_name=m.from_user.full_name if m.from_user else None, text=text, media_path=media_path,
        reply_to_msg_id=m.reply_to_message.message_id if m.reply_to_message else None,
        is_private=m.chat.type == "private",
        mentions_agent=bool(text and f"@{me.username}".lower() in text.lower()),
        chat_title=m.chat.title))


async def start() -> Bot | None:
    token = settings().tg_bot_token
    if not token:
        log.warning("Rasmiy bot o'chirilgan (TG_BOT_TOKEN yo'q)")
        return None
    bot = Bot(token, default=DefaultBotProperties(parse_mode="HTML"))
    me = await bot.me()
    clients.bot = bot
    clients.bot_user_id = me.id
    log.info("Bot ishga tushdi: @%s", me.username)
    return bot


async def poll(bot: Bot) -> None:
    await dp.start_polling(bot, handle_signals=False)

