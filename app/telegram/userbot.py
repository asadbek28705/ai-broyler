"""Agentning Telegram akkaunti (alohida telefon raqam). Guruhlarda oddiy a'zo bo'lib o'tiradi,
hamma xabarni ko'radi va kim o'qiganini biladi.

Birinchi marta: `python -m app.login` (telefon raqam va SMS kod so'raydi).
"""
from __future__ import annotations

import logging
from pathlib import Path

from telethon import TelegramClient, events

from app.config import ROOT, settings
from app.router import Incoming, handle
from app.services import followup
from app.telegram.messenger import clients

log = logging.getLogger("userbot")
MEDIA_DIR = ROOT / "data" / "media"


def make_client() -> TelegramClient:
    s = settings()
    if not (s.tg_api_id and s.tg_api_hash):
        raise RuntimeError("TG_API_ID va TG_API_HASH .env da yo'q (my.telegram.org dan olinadi)")
    c = TelegramClient(s.tg_session, s.tg_api_id, s.tg_api_hash)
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
    MEDIA_DIR.mkdir(parents=True, exist_ok=True)

    @client.on(events.NewMessage(incoming=True))
    async def on_message(ev: events.NewMessage.Event):
        msg = ev.message
        sender = await ev.get_sender()
        chat = await ev.get_chat()
        media_path = None
        mime = (msg.file.mime_type or "") if msg.file else ""
        is_excel = bool(msg.document and (msg.file.name or "").lower().endswith((".xlsx", ".xlsm")))
        if msg.photo or (msg.document and mime.startswith("image/")) or is_excel:
            try:
                name = f"{ev.chat_id}_{msg.id}" + (".xlsx" if is_excel else "")
                media_path = await msg.download_media(file=str(MEDIA_DIR / name))
            except Exception:  # noqa: BLE001
                log.exception("rasm yuklanmadi")
        mentions_agent = bool(msg.mentioned) or (
            me.username and f"@{me.username.lower()}" in (msg.raw_text or "").lower())
        name = " ".join(filter(None, [getattr(sender, "first_name", None), getattr(sender, "last_name", None)])) \
            or getattr(sender, "title", None)
        await handle(Incoming(
            tg_chat_id=ev.chat_id, tg_message_id=msg.id, tg_user_id=getattr(sender, "id", None),
            sender_name=name, text=msg.raw_text, media_path=str(media_path) if media_path else None,
            reply_to_msg_id=msg.reply_to_msg_id, is_private=ev.is_private, mentions_agent=mentions_agent,
            chat_title=getattr(chat, "title", None)))

    @client.on(events.MessageRead(inbox=False))
    async def on_read(ev: events.MessageRead.Event):
        # Shaxsiy chatda xodim agent xabarini o'qidi
        await followup.mark_read_private(ev.chat_id, ev.max_id)

    log.info("Userbot ishga tushdi: @%s (%s)", me.username, me.id)
    return client


def media_path(name: str) -> Path:
    return MEDIA_DIR / name
