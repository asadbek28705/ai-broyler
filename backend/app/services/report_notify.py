"""Har bir topshirilgan hisobot rahbarlarga (barcha is_director) aniq xulosa bo'lib boradi.

Xodim bir nechta rasm/jadvalni ketma-ket tashlaydi - har biriga alohida xabar emas: oxirgi hisobotdan
keyin WAIT soniya kutib, bitta jamlangan xabar yuboriladi (raqamlar, tekshiruv, nomuvofiqliklar).
"""
from __future__ import annotations

import asyncio
import html as _html
import logging
import re

from sqlalchemy import select

from app.db import session
from app.models import Department, Employee

log = logging.getLogger("report_notify")
WAIT = 240  # soniya
SITE = "https://agent.chorkesar-broyler.uz/hisobotlar"
_items: dict[int, list[dict]] = {}
_timers: dict[int, asyncio.Task] = {}

ISSUE_WORDS = ("farq", "diqqat", "noto'g'ri", "notog'ri", "xato", "mos emas", "mos kelmaydi", "yangilanmagan",
               "kamomad", "ortiqcha", "takror", "bir xil", "summa yo'q", "tushib qolgan")
_OK_PHRASES = ("farq yo'q", "xato yo'q", "xato topilmadi", "farq topilmadi", "nomuvofiqlik yo'q", "kamomad yo'q")


def esc(s: str) -> str:
    return _html.escape(s, quote=False)


def issue_text(note: str | None) -> str:
    """Tekshiruv izohidan faqat muammo haqidagi gaplarni oladi."""
    parts = re.split(r"(?<=[.;])\s+", note or "")
    keep = [p for p in parts if has_issue(p)]
    return " ".join(keep) or (note or "")


def _num(v) -> str:
    if isinstance(v, (int, float)):
        s = f"{v:,.2f}".rstrip("0").rstrip(".") if isinstance(v, float) and v % 1 else f"{int(round(v)):,}"
        return s.replace(",", " ").replace(".", ",")
    return esc(str(v))


def has_issue(note: str | None) -> bool:
    t = (note or "").lower().replace("‘", "'").replace("’", "'")
    for ok in _OK_PHRASES:
        t = t.replace(ok, "")
    return any(w in t for w in ISSUE_WORDS)


def queue(employee_id: int | None, *, title: str, totals: dict | None = None, check: str | None = None,
          kind: str = "hisobot", columns: list | None = None) -> None:
    """Hisobot qabul qilinganda chaqiriladi (agent vositalari ichidan)."""
    key = employee_id or 0
    items = _items.setdefault(key, [])
    items[:] = [i for i in items if i["title"] != title]   # tuzatilgan nusxa eskisining o'rnini oladi
    items.append({"title": title, "totals": totals or {}, "check": check, "kind": kind, "columns": columns or []})
    old = _timers.get(key)
    if old and not old.done():
        old.cancel()
    try:
        _timers[key] = asyncio.get_running_loop().create_task(_later(key))
    except RuntimeError:  # event loop yo'q (testlar)
        pass


async def _later(key: int) -> None:
    try:
        await asyncio.sleep(WAIT)
    except asyncio.CancelledError:
        return
    items = _items.pop(key, [])
    _timers.pop(key, None)
    if items:
        try:
            await send_digest(key or None, items)
        except Exception:  # noqa: BLE001
            log.exception("hisobot xulosasi yuborilmadi")


def build_text(emp: Employee | None, dept: str | None, items: list[dict]) -> str:
    from app.calls.voice import uz_latin
    from app.db import now
    who = uz_latin(emp.full_name) if emp else "Xodim"
    who = re.sub(r"[^\w\s'’.-]", "", who).strip()
    issues = [i for i in items if has_issue(i.get("check"))]
    lines = [f"📊 <b>Hisobot topshirildi</b> — {esc(who)}" + (f" ({esc(uz_latin(dept))})" if dept else ""),
             f"🕒 {now():%d.%m.%Y %H:%M} · {len(items)} ta hisobot", ""]
    for i, it in enumerate(items, 1):
        lines.append(f"<b>{i}. {esc(uz_latin(it['title']))}</b>")
        tot = [(k, v) for k, v in (it.get("totals") or {}).items() if v is not None]
        for k, v in tot[:8]:
            if isinstance(v, list):   # ustunlar bo'yicha jami - ustun nomi bilan
                heads = (it.get("columns") or [])[-len(v):] if it.get("columns") else [f"{j + 1}" for j in range(len(v))]
                pairs = [f"{uz_latin(str(h))}: {_num(x)}" for h, x in zip(heads, v) if x not in (None, 0)]
                lines.append(f"   • <b>{esc(uz_latin(str(k)))}</b> — " + esc("; ".join(pairs[:8])))
            else:
                lines.append(f"   • {esc(uz_latin(str(k)))}: <b>{_num(v)}</b>")
        lines.append("")
    if issues:
        lines.append("⚠️ <b>Kamchilik va nomuvofiqliklar:</b>")
        for it in issues:
            short = re.sub(r"^Chorkesar Broyler \(So'yish sexi\)\s*", "", uz_latin(it["title"]))[:70]
            lines.append(f"• <i>{esc(short)}</i>: {esc(uz_latin(issue_text(it['check'])))[:600]}")
    else:
        lines.append("✅ Hisob-kitob tekshirildi — xato topilmadi.")
    lines += ["", f"To'liq jadvallar: {SITE}"]
    text = "\n".join(lines)
    return text[:3900]


async def send_digest(employee_id: int | None, items: list[dict]) -> int:
    from app.telegram.messenger import send
    async with session() as db:
        emp = await db.get(Employee, employee_id) if employee_id else None
        dep = await db.get(Department, emp.department_id) if emp and emp.department_id else None
        bosses = (await db.execute(select(Employee).where(
            Employee.is_director.is_(True), Employee.active.is_(True)))).scalars().all()
    text = build_text(emp, dep.name if dep else None, items)
    sent = 0
    for b in bosses:
        if emp and b.id == emp.id:
            continue
        if not b.tg_user_id:
            continue
        # faqat shaxsiy chat (lichka): moliyaviy ma'lumot guruhga tushmasligi kerak
        om = await send(b.tg_user_id, text, employee_id=b.id, kind="report")
        if om and om.via != "failed":
            sent += 1
        else:
            log.warning("Hisobot xulosasi %s ga shaxsan yetmadi", b.full_name)
    log.info("Hisobot xulosasi %d rahbarga yuborildi (%s, %d ta)", sent, employee_id, len(items))
    return sent
