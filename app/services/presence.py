"""Xodimlar kun davomida qancha vaqt ish joyida bo'lgani (kamera ma'lumotidan).

Jonli holat (kamera serveridan har soniyada keladi) xotirada saqlanadi.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

from sqlalchemy import select

from app.config import settings
from app.db import now, session
from app.models import AbsenceCase, CameraEvent, Employee

# kamera_id -> {"jpeg": bytes, "ts": datetime, "desks": [...], "counts": {...}}
LIVE: dict[str, dict] = {}


def _work_bounds(d: date) -> tuple[datetime, datetime]:
    s = settings()
    h1, m1 = map(int, s.work_start.split(":"))
    h2, m2 = map(int, s.work_end.split(":"))
    base = datetime(d.year, d.month, d.day)
    return base.replace(hour=h1, minute=m1), base.replace(hour=h2, minute=m2)


async def day_report(d: date | None = None) -> list[dict]:
    d = d or now().date()
    start, end = _work_bounds(d)
    upto = min(end, now()) if d == now().date() else end
    work_min = max(0, (upto - start).total_seconds() / 60)
    async with session() as db:
        emps = (await db.execute(select(Employee).where(Employee.desk_zone.is_not(None),
                                                        Employee.active.is_(True)))).scalars().all()
        out = []
        for e in emps:
            evs = (await db.execute(select(CameraEvent).where(
                CameraEvent.employee_id == e.id, CameraEvent.ts >= datetime(d.year, d.month, d.day),
                CameraEvent.ts < datetime(d.year, d.month, d.day) + timedelta(days=1),
                CameraEvent.kind.in_(["desk_present", "desk_absent"])).order_by(CameraEvent.ts))).scalars().all()
            cases = (await db.execute(select(AbsenceCase).where(
                AbsenceCase.employee_id == e.id, AbsenceCase.started_at < upto,
                (AbsenceCase.ended_at.is_(None)) | (AbsenceCase.ended_at > start)))).scalars().all()
            absent = 0.0
            longest = 0.0
            unexplained = 0
            for c in cases:
                a = max(c.started_at, start)
                b = min(c.ended_at or upto, upto)
                mins = max(0, (b - a).total_seconds() / 60)
                absent += mins
                longest = max(longest, mins)
                if not c.declared_reason:
                    unexplained += 1
            presents = [x.ts for x in evs if x.kind == "desk_present"]
            first = presents[0] if presents else None
            late_min = max(0, (first - start).total_seconds() / 60) if first else None
            if first is None and work_min > 0:
                absent = work_min  # umuman kelmagan
            effective_start = max(start, first) if first else upto
            present = max(0, (upto - effective_start).total_seconds() / 60 - absent) if first else 0
            last_state = evs[-1].kind if evs else None
            out.append({
                "employee_id": e.id, "name": e.full_name, "position": e.position, "zone": e.desk_zone,
                "arrived": first.strftime("%H:%M") if first else None,
                "late_min": round(late_min) if late_min is not None else None,
                "present_min": round(present), "absent_min": round(absent), "absences": len(cases),
                "unexplained": unexplained, "longest_absence_min": round(longest),
                "present_pct": round(100 * present / work_min) if work_min else None,
                "now": "yo'q" if any(c.ended_at is None for c in cases) else
                       "joyida" if last_state == "desk_present" else ("yo'q" if last_state else "kelmagan"),
            })
    return sorted(out, key=lambda x: (x["present_pct"] is None, x["present_pct"] or 0))


async def not_arrived() -> list[Employee]:
    """Ish boshlanganidan keyin hali stolida ko'rinmagan xodimlar."""
    d = now().date()
    async with session() as db:
        emps = (await db.execute(select(Employee).where(Employee.desk_zone.is_not(None),
                                                        Employee.active.is_(True)))).scalars().all()
        res = []
        for e in emps:
            seen = (await db.execute(select(CameraEvent.id).where(
                CameraEvent.employee_id == e.id, CameraEvent.kind == "desk_present",
                CameraEvent.ts >= datetime(d.year, d.month, d.day)).limit(1))).first()
            has_case = (await db.execute(select(AbsenceCase.id).where(
                AbsenceCase.employee_id == e.id, AbsenceCase.ended_at.is_(None),
                AbsenceCase.declared_reason.is_not(None)).limit(1))).first()
            if not seen and not has_case:
                res.append(e)
    return res
