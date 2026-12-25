"""Agentning Telegram akkaunti (alohida telefon raqam). Guruhlarda oddiy a'zo bo'lib o'tiradi,
hamma xabarni ko'radi va kim o'qiganini biladi.

Birinchi marta: `python -m app.login` (telefon raqam va SMS kod so'raydi).
"""
from __future__ import annotations

import logging
from pathlib import Path

from telethon import TelegramClient, events

from app.config import ROOT, settings
from app.router import Incoming, handle, is_allowed
from app.services import followup
from app.telegram.messenger import clients

log = logging.getLogger("userbot")
MEDIA_DIR = ROOT / "data" / "media"
_ME_USERNAME: str | None = None


def make_client() -> TelegramClient:
    s = settings()
    if not (s.tg_api_id and s.tg_api_hash):
        raise RuntimeError("TG_API_ID va TG_API_HASH .env da yo'q (my.telegram.org dan olinadi)")
    # connection_retries=-1: uzilishda cheksiz qayta urinadi (5 martadan keyin to'xtab qolmaydi)
    c = TelegramClient(s.tg_session, s.tg_api_id, s.tg_api_hash, connection_retries=-1, retry_delay=3,
                       auto_reconnect=True, request_retries=5)
    c.parse_mode = "html"
    return c


async def start(client: TelegramClient | None = None) -> TelegramClient | None:
    """Agent akkauntini ishga tushiradi. client berilsa (Sozlash sahifasida kirilgan) - o'shani ishlatadi."""
    s = settings()
    if client is None:
        if not (s.tg_api_id and s.tg_api_hash):
            log.warning("Userbot o'chirilgan (TG_API_ID/TG_API_HASH yo'q)")
            return None
        client = make_client()
        await client.connect()
    if not await client.is_user_authorized():
        log.error("Userbot avtorizatsiyadan o'tmagan - panelda Sozlash sahifasidan kiring")
        await client.disconnect()
        return None
    client.parse_mode = "html"
    me = await client.get_me()
    clients.userbot = client
    clients.agent_user_id = me.id
    global _ME_USERNAME
    _ME_USERNAME = me.username
    MEDIA_DIR.mkdir(parents=True, exist_ok=True)

    @client.on(events.NewMessage(incoming=True))
    async def on_message(ev: events.NewMessage.Event):
        await process_message(client, ev.message, ev.chat_id, ev.is_private)

    @client.on(events.ChatAction())
    async def on_action(ev: events.ChatAction.Event):
        # agent akkaunti yangi guruhga qo'shildi
        try:
            if (ev.user_added or ev.user_joined) and clients.agent_user_id in (ev.user_ids or []):
                chat = await ev.get_chat()
                by = await ev.get_added_by() if ev.user_added else None
                from app.services import groups
                await groups.on_joined(ev.chat_id, getattr(chat, "title", None), getattr(chat, "participants_count", None),
                                       " ".join(filter(None, [getattr(by, "first_name", None), getattr(by, "last_name", None)])) or None)
        except Exception:  # noqa: BLE001
            log.exception("yangi guruhni qayta ishlashda xato")

    @client.on(events.MessageRead(inbox=False))
    async def on_read(ev: events.MessageRead.Event):
        # Shaxsiy chatda xodim agent xabarini o'qidi
        await followup.mark_read_private(ev.chat_id, ev.max_id)

    log.info("Userbot ishga tushdi: @%s (%s)", me.username, me.id)
    return client


async def process_message(client: TelegramClient, msg, chat_id: int, is_private: bool,
                          note: str | None = None) -> bool:
    """Bitta kiruvchi xabarni yuklab (rasm, ovoz) agentga beradi. Ruxsatsiz chat bo'lsa False."""
    if not await is_allowed(chat_id, msg.sender_id, is_private):
        return False
    sender = await msg.get_sender()
    chat = await msg.get_chat()
    media_path = None
    mime = (msg.file.mime_type or "") if msg.file else ""
    is_excel = bool(msg.document and (msg.file.name or "").lower().endswith((".xlsx", ".xlsm")))
    if msg.photo or (msg.document and mime.startswith("image/")) or is_excel:
        try:
            name = f"{chat_id}_{msg.id}" + (".xlsx" if is_excel else "")
            media_path = await msg.download_media(file=str(MEDIA_DIR / name))
        except Exception:  # noqa: BLE001
            log.exception("rasm yuklanmadi")
    voice_text = None
    if msg.voice or (msg.audio and (msg.file and (msg.file.duration or 0) < 300)):
        try:
            vpath = await msg.download_media(file=str(MEDIA_DIR / f"{chat_id}_{msg.id}.ogg"))
            voice_text = await transcribe_file(str(vpath))
        except Exception:  # noqa: BLE001
            log.exception("ovozli xabar o'qilmadi")
            voice_text = "(ovozli xabar - tushunib bo'lmadi)"
    me_username = _ME_USERNAME
    mentions_agent = bool(msg.mentioned) or bool(
        me_username and f"@{me_username.lower()}" in (msg.raw_text or "").lower())
    name = " ".join(filter(None, [getattr(sender, "first_name", None), getattr(sender, "last_name", None)])) \
        or getattr(sender, "title", None)
    text = f"🎤 [ovozli xabar] {voice_text}" if voice_text else msg.raw_text
    if note and text:
        text = f"{note} {text}"
    await handle(Incoming(
        tg_chat_id=chat_id, tg_message_id=msg.id, tg_user_id=getattr(sender, "id", None),
        sender_name=name, text=text,
        media_path=str(media_path) if media_path else None,
        reply_to_msg_id=msg.reply_to_msg_id, is_private=is_private, mentions_agent=mentions_agent,
        chat_title=getattr(chat, "title", None)))
    return True


async def backfill(hours: float = 48, dry: bool = False) -> list[dict]:
    """Agent o'chiq paytda kelgan, bazada yo'q va javobsiz qolgan xabarlarni Telegramdan olib ishlaydi.
    Har chatda faqat agentning oxirgi xabaridan KEYIN kelganlar olinadi."""
    from datetime import datetime, timedelta, timezone

    from sqlalchemy import select

    from app.db import session
    from app.models import InboundMessage
    client = clients.userbot
    if client is None:
        return []
    since = datetime.now(timezone.utc) - timedelta(hours=hours)
    done: list[dict] = []
    async for d in client.iter_dialogs(limit=200):
        if d.date and d.date < since:
            break
        is_private = bool(d.is_user)
        if is_private and getattr(d.entity, "bot", False):
            continue
        pending = []
        async for m in client.iter_messages(d.id, limit=40):
            if m.date < since:
                break
            if m.out:
                break  # agent bu chatda shundan keyin yozgan - oldingilari ko'rilgan
            pending.append(m)
        if not pending:
            continue
        async with session() as db:
            have = set((await db.execute(select(InboundMessage.tg_message_id).where(
                InboundMessage.tg_chat_id == d.id,
                InboundMessage.tg_message_id.in_([m.id for m in pending])))).scalars())
        for m in reversed(pending):
            if m.id in have or not (m.raw_text or m.voice or m.photo or m.document or m.audio):
                continue
            if not await is_allowed(d.id, m.sender_id, is_private):
                break
            done.append({"chat": d.name, "msg": m.id, "date": m.date.isoformat()})
            if not dry:
                when = m.date.astimezone().strftime("%d.%m %H:%M")
                await process_message(client, m, d.id, is_private,
                                      note=f"[{when} da yuborilgan, agent o'chiq edi - kechikib javob bering]")
    return done


async def transcribe_file(path: str) -> str:
    """Ovozli xabarni matnga o'giradi (Whisper)."""
    import asyncio

    def _run():
        from app.calls.voice import _ensure_ffmpeg
        _ensure_ffmpeg()
        from app.calls.live import stt
        return stt(path)
    return await asyncio.to_thread(_run)


def media_path(name: str) -> Path:
    return MEDIA_DIR / name
