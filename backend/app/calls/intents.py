"""Qo'ng'iroqdagi savolga javob (Claude kalitisiz vaqtinchalik: kalit so'zlar bo'yicha bazadan javob).

Claude ulangach bu qism "Yordamchi" agenti bilan almashtiriladi (erkin suhbat, istalgan savol).
"""
from __future__ import annotations

import difflib
import re

from sqlalchemy import select

from app.calls.report import _mln, _t, daily_report_uz
from app.db import now, session
from app.models import Employee, Escalation, InboundMessage, OutboundMessage, Task
from app.services import accounting, presence


def norm(s: str) -> str:
    s = s.lower().replace("ʻ", "'").replace("’", "'").replace("‘", "'").replace("`", "'")
    return re.sub(r"[^a-zа-яё0-9' ]+", " ", s)


def has(t: str, *words: str) -> bool:
    return any(w in t for w in words)


async def find_employee(t: str) -> Employee | None:
    """Savoldagi ismni xodimlar ro'yxatidan topadi (Whisper ozgina xato yozsa ham)."""
    async with session() as db:
        emps = (await db.execute(select(Employee).where(Employee.active.is_(True)))).scalars().all()
    tokens = t.split()
    best, score = None, 0.0
    for e in emps:
        for part in e.full_name.lower().split():
            for tok in tokens:
                r = difflib.SequenceMatcher(None, part, tok.strip("'")).ratio()
                if r > score:
                    best, score = e, r
    return best if score >= 0.75 else None


async def employee_news(e: Employee) -> str:
    async with session() as db:
        msgs = (await db.execute(select(InboundMessage).where(InboundMessage.employee_id == e.id).order_by(
            InboundMessage.created_at.desc()).limit(3))).scalars().all()
        outs = (await db.execute(select(OutboundMessage).where(OutboundMessage.employee_id == e.id).order_by(
            OutboundMessage.sent_at.desc()).limit(1))).scalars().all()
        esc = (await db.execute(select(Escalation).where(
            Escalation.subject_employee_id == e.id, Escalation.status != "resolved").order_by(
            Escalation.created_at.desc()))).scalars().first()
        task = (await db.execute(select(Task).where(Task.assignee_id == e.id, Task.status.in_(
            ["open", "in_progress", "blocked"])))).scalars().first()
    name = e.full_name
    if msgs:
        last = msgs[0]
        parts = [f"{name} oxirgi marta soat {last.created_at:%H:%M} da yozdi: {last.text or 'rasm yubordi'}."]
        if len(msgs) > 1 and msgs[1].text:
            parts.append(f"Undan oldin: {msgs[1].text}.")
        return " ".join(parts)
    parts = [f"{name} hali hech narsa yozmadi."]
    if esc:
        parts.append(re.sub(r"\([^)]*\)|[\"«»]", "", esc.summary).strip().rstrip(".") + ".")
    elif outs:
        o = outs[0]
        parts.append(f"Unga soat {o.sent_at:%H:%M} da xabar yuborilgan"
                     + (", o'qigan, lekin javob bermagan." if o.read_at and not o.replied_at else "."))
    if task:
        parts.append(f"Unda ochiq topshiriq bor: {task.title}.")
    return " ".join(parts)


async def answer(text: str) -> tuple[str, bool]:
    """(javob matni, suhbat tugadimi)"""
    t = norm(text)
    if not t.strip():
        return "", False
    if has(t, "xayr", "rahmat", "tamom", "bo'ldi", "boldi", "yetadi", "спасибо", "пока") and len(t.split()) <= 6:
        return "Xayr, yaxshi kun! Kerak bo'lsa yana qo'ng'iroq qilaman.", True

    emp = await find_employee(t)
    if emp and has(t, "yozdi", "yozgan", "dedi", "degan", "javob", "xabar", "nima", "qayerda", "ahvol"):
        return await employee_news(emp), False

    if has(t, "hisobot", "otchot", "otchet", "atchyot", "bugun nima", "ahvol"):
        rep = await daily_report_uz("")
        return rep.split("Bugungi hisobotni aytaman.")[-1].replace("Batafsil ma'lumot Telegramda va dasturda. Xayr, yaxshi kun!", "").strip(), False

    if has(t, "go'sht", "gosht", "tonna", "so'yil", "soyil", "tarozi", "chiqdi", "chiqib"):
        s = await accounting.stats("today")
        return (f"Bugun {_t(s['meat_produced_kg'])} go'sht so'yildi va {_t(s['meat_out_kg'])} chiqib ketdi, "
                f"{s['shipments']} ta jo'natma bo'ldi."), False

    if has(t, "qarz", "to'lov", "tolov", "pul"):
        debts = await accounting.debtors()
        cl = None
        for d in debts:
            first = norm(d["name"]).split()[0]
            if difflib.get_close_matches(first, t.split(), n=1, cutoff=0.75):
                cl = d
        if cl:
            return f"{cl['name']}ning qarzi {_mln(cl['debt'])} so'm.", False
        total = sum(d["debt"] for d in debts)
        top = debts[0] if debts else None
        return (f"Jami debitor qarz {_mln(total)} so'm, {len(debts)} ta mijozda."
                + (f" Eng kattasi {top['name']}: {_mln(top['debt'])} so'm." if top else "")), False

    if has(t, "kelmadi", "joyida", "ishda", "davomat", "kech qol", "yo'q"):
        rows = await presence.day_report()
        away = [r for r in rows if r["now"] != "joyida"]
        late = [r for r in rows if (r["late_min"] or 0) > 10]
        if not rows:
            return "Kamera bo'yicha xodimlar ma'lumoti hali yo'q.", False
        txt = (f"Hozir {len(rows) - len(away)} kishi joyida. "
               + (("Joyida yo'q: " + ", ".join(r["name"] for r in away) + ". ") if away else "Hamma joyida. ")
               + (("Kech qolganlar: " + ", ".join(f"{r['name']} {r['late_min']} daqiqa" for r in late) + ".") if late else ""))
        return txt, False

    if has(t, "topshiriq", "vazifa", "zadacha"):
        async with session() as db:
            tasks = (await db.execute(select(Task).where(Task.status.in_(["open", "in_progress", "blocked"])))).scalars().all()
            overdue = [x for x in tasks if x.due_at and x.due_at < now()]
        return (f"{len(tasks)} ta ochiq topshiriq bor, shundan {len(overdue)} tasining muddati o'tgan."
                + (f" Masalan: {overdue[0].title}." if overdue else "")), False

    return ("Kechirasiz, tushunmadim. Hozircha hisobot, go'sht, qarzlar, xodimlar va topshiriqlar haqida so'rashingiz "
            "mumkin. Masalan: Sardor nima deb yozdi?"), False
