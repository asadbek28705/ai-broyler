"""Telegram ulanishlarini server ishlab turgan paytda yoqish/o'chirish (Sozlash sahifasi uchun)."""
from __future__ import annotations

import asyncio
import logging
import re

from app.config import ROOT, settings
from app.telegram.messenger import clients

log = logging.getLogger("runtime")
_tasks: dict[str, asyncio.Task] = {}
ENV = ROOT / ".env"


def save_env(**values) -> None:
    """.env faylga kalitlarni yozadi (bor bo'lsa almashtiradi) va sozlamalarni qayta o'qiydi."""
    text = ENV.read_text(encoding="utf-8") if ENV.exists() else ""
    for k, v in values.items():
        key = k.upper()
        line = f"{key}={v}"
        if re.search(rf"^{key}=.*$", text, flags=re.M):
            text = re.sub(rf"^{key}=.*$", line.replace("\\", "\\\\"), text, flags=re.M)
        else:
            text += ("" if text.endswith("\n") or not text else "\n") + line + "\n"
    ENV.write_text(text, encoding="utf-8")
    ENV.chmod(0o600)
    settings.cache_clear()


async def start_bot() -> str | None:
    from app.telegram import bot as tg_bot

    await stop_bot()
    bot = await tg_bot.start()
    if not bot:
        return None
    _tasks["bot"] = asyncio.create_task(tg_bot.poll(bot))
    me = await bot.me()
    return me.username


async def stop_bot() -> None:
    from app.telegram.bot import dp

    t = _tasks.pop("bot", None)
    if t:
        try:
            await dp.stop_polling()
        except Exception:  # noqa: BLE001
            pass
        t.cancel()
    if clients.bot is not None:
        await clients.bot.session.close()
        clients.bot = None


async def start_userbot(client=None) -> str | None:
    from app.telegram import userbot

    ub = await userbot.start(client)
    if not ub:
        return None
    _tasks["userbot"] = asyncio.create_task(ub.run_until_disconnected())
    me = await ub.get_me()
    return me.username or str(me.id)


async def start_all() -> None:
    try:
        await start_userbot()
    except Exception:  # noqa: BLE001
        log.exception("userbot ishga tushmadi")
    try:
        await start_bot()
    except Exception:  # noqa: BLE001
        log.exception("bot ishga tushmadi")
    if clients.userbot is None and clients.bot is None:
        log.warning("Telegram ulanmagan - panelda /sozlash sahifasidan ulang")
