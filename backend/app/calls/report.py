"""Boshliqqa qo'ng'iroqda aytiladigan kunlik hisobot matni (o'zbek/rus)."""
from __future__ import annotations

from sqlalchemy import select

from app.db import now, session
import re

from app.models import Employee, Escalation
from app.services import accounting


def _mln(x: float) -> str:
    """5821000 -> '5 million 800 ming'"""
    m, k = int(x // 1_000_000), int(round((x % 1_000_000) / 100_000)) * 100
    if k == 1000:
        m, k = m + 1, 0
    parts = []
    if m:
        parts.append(f"{m} million")
    if k:
        parts.append(f"{k} ming")
    return " ".join(parts) or "0"


def _t(kg: float) -> str:
    t = kg / 1000
    return f"{t:.1f}".replace(".", " butun ").replace(" butun 0", "") + " tonna"


async def daily_report_uz(boss_name: str = "") -> str:
    s = await accounting.stats("today")
    async with session() as db:
        open_esc = (await db.execute(select(Escalation).where(Escalation.status != "resolved").order_by(
            Escalation.created_at.desc()))).scalars().all()
    h = now().hour
    salom = "Xayrli tong" if h < 11 else ("Xayrli kech" if h >= 18 else "Assalomu alaykum")
    lines = [
        f"{salom}{', ' + boss_name if boss_name else ''}! Men Chorkesar Broyler sun'iy intellekt yordamchisiman. "
        f"Bugungi hisobotni aytaman.",
        f"Bugun {_t(s['meat_produced_kg'])} go'sht so'yildi, {_t(s['meat_out_kg'])} chiqib ketdi.",
        f"Do'konga {s['shop_visitors']} kishi kirdi, {s['shop_sales_count']} ta xarid bo'ldi, "
        f"savdo {_mln(s['shop_sales_sum'])} so'm.",
        f"Mijozlardan {_mln(s['client_payments_sum'])} so'm to'lov tushdi. "
        f"Jami debitor qarz {_mln(s['total_receivables'])} so'm, {s['debtors_count']} ta mijozda.",
    ]
    if s["camera_alerts"]:
        lines.append(f"Kameralar bugun {s['camera_alerts']} ta shubhali holatni qayd etdi.")
    if open_esc:
        e = open_esc[0]
        async with session() as db:
            who = await db.get(Employee, e.subject_employee_id) if e.subject_employee_id else None
        summary = re.sub(r"\([^)]*\)|[\"«»]", "", e.summary).strip()   # ovoz uchun qavs va qo'shtirnoqsiz
        lines.append(f"Sizdan javob kutayotgan {len(open_esc)} ta masala bor. "
                     + (f"{who.full_name} bo'yicha: " if who else "") + summary.rstrip(".") + ".")
    else:
        lines.append("Sizdan javob kutayotgan masala yo'q.")
    lines.append("Batafsil ma'lumot Telegramda va dasturda. Xayr, yaxshi kun!")
    return " ".join(lines)
