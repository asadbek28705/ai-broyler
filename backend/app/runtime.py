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


# ------------------------------------------------------------------ ulanish nazorati
WATCH_SEC = 20
state = {"userbot_online": False, "last_ok": None, "reconnects": 0, "last_error": None}


async def ensure_userbot_connected(client) -> bool:
    """Ulanish uzilgan bo'lsa (kompyuter uxladi, internet almashdi) qayta ulanadi."""
    from datetime import datetime
    if client.is_connected():
        state.update(userbot_online=True, last_ok=datetime.now().isoformat(timespec="seconds"))
        return True
    state["userbot_online"] = False
    try:
        await client.connect()
        if await client.is_user_authorized():
            await client.get_me()               # ulanish haqiqatan ishlayotganini tekshirish
            state["reconnects"] += 1
            state.update(userbot_online=True, last_error=None,
                         last_ok=datetime.now().isoformat(timespec="seconds"))
            log.warning("Telegram ulanishi tiklandi (%s-marta)", state["reconnects"])
            return True
        state["last_error"] = "Sessiya bekor qilingan - Sozlash'dan qayta kiring"
    except Exception as e:  # noqa: BLE001
        state["last_error"] = f"{type(e).__name__}: {e}"
        log.warning("Telegram'ga qayta ulanib bo'lmadi: %s", e)
    return False


async def watchdog() -> None:
    """Har WATCH_SEC soniyada Telegram ulanishini tekshiradi va kerak bo'lsa tiklaydi."""
    while True:
        await asyncio.sleep(WATCH_SEC)
        if settings().tg_bot_token and clients.bot is None:     # bot ishga tushmagan (masalan, internet uzilgan)
            try:
                name = await start_bot()
                if name:
                    log.warning("Bot qayta ulandi: @%s", name)
            except Exception as e:  # noqa: BLE001
                log.warning("bot hali ulanmadi: %s", e)
        ub = clients.userbot
        if ub is None:
            continue
        try:
            await ensure_userbot_connected(ub)
            t = _tasks.get("userbot")
            if ub.is_connected() and (t is None or t.done()):
                _tasks["userbot"] = asyncio.create_task(ub.run_until_disconnected())
        except Exception:  # noqa: BLE001
            log.exception("watchdog xatosi")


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
    _tasks["watchdog"] = asyncio.create_task(watchdog())

    async def _recover():
        await asyncio.sleep(8)
        try:
            from app.router import recover_unanswered
            n = await recover_unanswered()
            if n:
                log.info("Javobsiz qolgan %d ta xabar qayta ishlanmoqda", n)
        except Exception:  # noqa: BLE001
            log.exception("javobsiz xabarlarni tiklashda xato")
        try:
            from app.services import groups
            n = await groups.scan_new_groups()
            if n:
                log.info("O'chiq paytda qo'shilgan %d ta yangi guruh yoqildi", n)
        except Exception:  # noqa: BLE001
            log.exception("yangi guruhlarni tekshirishda xato")
        try:
            from app.telegram.userbot import backfill
            got = await backfill(hours=24)
            if got:
                log.info("Agent o'chiq paytda kelgan %d ta xabar olindi", len(got))
        except Exception:  # noqa: BLE001
            log.exception("o'tkazib yuborilgan xabarlarni olishda xato")
    if clients.userbot is not None or clients.bot is not None:
        _tasks["recover"] = asyncio.create_task(_recover())
