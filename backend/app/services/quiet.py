"""Tungi tinch vaqt (standart 00:00-08:00): hech kim bezovta qilinmaydi.

- Eslatma/nazorat ishlari (followup, tanishuv eslatmasi, yo'qlik nazorati) bu vaqtda umuman ishlamaydi.
- Agent yozmoqchi bo'lgan boshqa xabarlar navbatga qo'yiladi va ertalab (tinch vaqt tugaganda) yuboriladi.
- Faqat odam o'zi shaxsiy chatda yozsa, unga javob darhol ketadi (bu bezovta qilish emas).
"""
from __future__ import annotations

import asyncio
import json
import logging
import threading
from datetime import datetime
from pathlib import Path

from app.config import ROOT, policy
from app.db import now

log = logging.getLogger("quiet")
FILE = ROOT / "data" / "quiet_queue.json"
_lock = threading.Lock()


def _window() -> tuple[int, int]:
    try:
        raw = policy().get("quiet_hours") or "00:00-08:00"
    except Exception:  # noqa: BLE001
        raw = "00:00-08:00"
    a, b = raw.split("-")
    ha, ma = map(int, a.split(":"))
    hb, mb = map(int, b.split(":"))
    return ha * 60 + ma, hb * 60 + mb


def in_window(t: datetime, a: int, b: int) -> bool:
    m = t.hour * 60 + t.minute
    return a <= m < b if a < b else (m >= a or m < b)


def is_quiet(t: datetime | None = None) -> bool:
    a, b = _window()
    return in_window(t or now(), a, b)


def end_time_str() -> str:
    b = _window()[1]
    return f"{b // 60:02d}:{b % 60:02d}"


def allowed(chat_id: int, kind: str) -> bool:
    """Tinch vaqtda ham ruxsat: shaxsiy chatda yozgan odamga javob."""
    return chat_id > 0 and kind == "chat"


def _load() -> list:
    try:
        return json.loads(Path(FILE).read_text())
    except (OSError, ValueError):
        return []


def enqueue(chat_id: int, text: str, kw: dict) -> None:
    with _lock:
        q = _load()
        q.append({"chat_id": chat_id, "text": text, "kw": kw, "at": now().isoformat()})
        FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(q, ensure_ascii=False))
        tmp.replace(FILE)
    log.info("Tinch vaqt: xabar navbatga qo'yildi (chat=%s, %s)", chat_id, kw.get("kind"))


async def flush() -> int:
    """Tinch vaqt tugaganda navbatdagi xabarlarni yuboradi."""
    from app.telegram.messenger import Button, send
    if is_quiet():
        return 0
    with _lock:
        q = _load()
        if not q:
            return 0
        Path(FILE).write_text("[]")
    n = 0
    for it in q:
        kw = dict(it.get("kw") or {})
        if kw.get("buttons"):
            kw["buttons"] = [[Button(**b) for b in row] for row in kw["buttons"]]
        try:
            await send(it["chat_id"], it["text"], **kw, _from_queue=True)
            n += 1
        except Exception:  # noqa: BLE001
            log.exception("navbatdagi xabar yuborilmadi")
        await asyncio.sleep(1.2)
    log.info("Ertalabki navbat: %d ta xabar yuborildi", n)
    return n


def guard(fn):
    """Scheduler ishi: tinch vaqtda ishlamaydi."""
    async def wrapper(*a, **k):
        if is_quiet():
            return None
        return await fn(*a, **k)
    wrapper.__name__ = getattr(fn, "__name__", "job")
    return wrapper
