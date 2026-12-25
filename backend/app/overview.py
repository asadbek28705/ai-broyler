"""Boshliq uchun umumiy ko'rinish: bo'limlar, hisobotlar, xodimlar intizomi.

Ma'lumot agent xodimlar bilan gaplashib o'rgangan narsalardan (onboarding, bo'lim profili),
hisobot jadvallari, topshiriqlar va eskalatsiyalardan yig'iladi.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta

from fastapi import APIRouter, HTTPException
from sqlalchemy import func, select

from app.calls.voice import uz_latin
from app.db import now, session
from app.models import (
    Department, Employee, Escalation, InboundMessage, Onboarding, ReportSchedule, ReportSubmission, Task,
)

router = APIRouter(prefix="/api/overview")

_DAYS = {"mon": 1, "tue": 2, "wed": 3, "thu": 4, "fri": 5, "sat": 6, "sun": 7,
         "du": 1, "se": 2, "ch": 3, "pa": 4, "ju": 5, "sh": 6, "ya": 7}
TOPICS = {
    "vazifa": "Vazifasi", "kim": "Kim", "xodimlar": "Xodimlar", "ish_vaqti": "Ish vaqti", "jarayon": "Ish jarayoni",
    "hisobotlar": "Hisobotlar", "muammolar": "Muammolar", "nazorat": "Nazorat", "boshqa": "Boshqa",
}


def name(e: Employee | None) -> str | None:
    if not e:
        return None
    n = uz_latin(e.full_name)
    n = "".join(ch for ch in n if ch.isalnum() or ch in " '’-.").strip()  # bayroqcha, emoji va h.k.siz
    return re.sub(r"\s+", " ", n) or e.full_name


def _weekdays(s: str | None) -> set[int]:
    s = (s or "1234567").lower()
    out = {int(c) for c in s if c.isdigit() and 1 <= int(c) <= 7}
    for k, v in _DAYS.items():
        if k in s:
            out.add(v)
    return out or set(range(1, 8))


def _notes(ob: Onboarding | None) -> list[dict]:
    if not ob or not ob.notes:
        return []
    try:
        items = json.loads(ob.notes)
    except ValueError:
        return []
    return [{"topic": TOPICS.get(str(i.get("topic")), str(i.get("topic") or "").replace("_", " ").capitalize()),
             "answer": uz_latin(str(i.get("answer") or ""))} for i in items if i.get("answer")]


def _says_head(ob: Onboarding | None) -> bool:
    txt = uz_latin((ob.summary or "")[:160]).lower() if ob else ""
    return "boshli" in txt and "emas" not in txt


def _task_line(profile: str | None, notes: list[dict]) -> str | None:
    if profile:
        m = re.search(r"\*\*Vazifa(?:si)?:\*\*\s*(.+)", profile)
        if m:
            return uz_latin(m.group(1).strip())
    for n in notes:
        if n["topic"] == "Vazifasi":
            return n["answer"][:220]
    return None


async def _load():
    t = now()
    today = t.date()
    async with session() as db:
        deps = (await db.execute(select(Department).order_by(Department.name))).scalars().all()
        emps = (await db.execute(select(Employee).where(Employee.active.is_(True)))).scalars().all()
        obs = (await db.execute(select(Onboarding).order_by(Onboarding.id))).scalars().all()
        scheds = (await db.execute(select(ReportSchedule).where(ReportSchedule.active.is_(True)))).scalars().all()
        subs = (await db.execute(select(ReportSubmission).where(ReportSubmission.for_date == today))).scalars().all()
        tasks = (await db.execute(select(Task).where(
            (Task.status.in_(["open", "in_progress", "blocked"])) | (Task.closed_at > t - timedelta(days=2))))).scalars().all()
        escs = (await db.execute(select(Escalation).where(Escalation.status != "resolved"))).scalars().all()
        noreply = dict((await db.execute(select(Escalation.subject_employee_id, func.count()).where(
            Escalation.kind == "no_reply", Escalation.created_at > t - timedelta(days=7)).group_by(
            Escalation.subject_employee_id))).all())
        last_seen = dict((await db.execute(select(InboundMessage.employee_id, func.max(InboundMessage.created_at)).where(
            InboundMessage.employee_id.is_not(None)).group_by(InboundMessage.employee_id))).all())
    return t, today, deps, emps, obs, scheds, subs, tasks, escs, noreply, last_seen


def _report_rows(t: datetime, scheds, subs, tasks, emp_by_id) -> list[dict]:
    """Bugungi hisobotlar: doimiy jadval + bugun muddati bo'lgan "hisobot" topshiriqlari."""
    rows = []
    sub_by = {s.schedule_id: s for s in subs}
    for s in scheds:
        if t.isoweekday() not in _weekdays(s.weekdays):
            continue
        e = emp_by_id.get(s.employee_id)
        if not e:
            continue
        sub = sub_by.get(s.id)
        hh, mm = (s.due_time or "18:00").split(":")[:2]
        due = t.replace(hour=int(hh), minute=int(mm), second=0, microsecond=0)
        status = "done" if sub else ("late" if t > due else "waiting")
        rows.append({"kind": "schedule", "id": s.id, "title": uz_latin(s.title), "employee_id": e.id,
                     "employee": name(e), "department_id": e.department_id, "due": due.isoformat(),
                     "status": status, "at": sub.submitted_at.isoformat() if sub else None,
                     "text": (sub.text or "")[:300] if sub else None})
    for k in tasks:
        if not k.due_at or k.due_at.date() != t.date() or "hisobot" not in (k.title or "").lower():
            continue
        e = emp_by_id.get(k.assignee_id)
        if not e:
            continue
        status = "done" if k.status == "done" else ("late" if t > k.due_at else "waiting")
        rows.append({"kind": "task", "id": k.id, "title": uz_latin(re.sub(r"^\d{1,2}\.\d{1,2}\s*hisoboti:\s*", "", k.title)),
                     "employee_id": e.id, "employee": name(e), "department_id": e.department_id,
                     "due": k.due_at.isoformat(), "status": status,
                     "at": k.closed_at.isoformat() if k.closed_at else None,
                     "text": uz_latin(k.last_update or "")[:300] or None})
    rows.sort(key=lambda r: ({"late": 0, "waiting": 1, "done": 2}[r["status"]], r["due"]))
    return rows


def _task_dict(k: Task, emp_by_id, t: datetime) -> dict:
    e = emp_by_id.get(k.assignee_id)
    return {"id": k.id, "title": uz_latin(k.title), "employee_id": k.assignee_id, "employee": name(e),
            "department_id": e.department_id if e else None, "status": k.status,
            "due": k.due_at.isoformat() if k.due_at else None,
            "overdue": bool(k.due_at and k.due_at < t and k.status not in ("done", "cancelled")),
            "update": uz_latin(k.last_update or "") or None}


def _clean(s: str) -> str:
    import html
    for _ in range(2):
        s = html.unescape(re.sub(r"<[^>]+>", "", s or ""))
    return uz_latin(re.sub(r"\s+", " ", s).strip())


@router.get("")
async def overview():
    t, today, deps, emps, obs, scheds, subs, tasks, escs, noreply, last_seen = await _load()
    emp_by_id = {e.id: e for e in emps}
    ob_by_emp: dict[int, Onboarding] = {}
    for o in obs:
        ob_by_emp[o.employee_id] = o  # oxirgisi
    reports = _report_rows(t, scheds, subs, tasks, emp_by_id)
    open_tasks = [k for k in tasks if k.status in ("open", "in_progress", "blocked") and k.assignee_id in emp_by_id]

    departments = []
    for d in deps:
        staff = [e for e in emps if e.department_id == d.id and not e.is_director]
        if not staff and not d.head_id:
            continue
        head = emp_by_id.get(d.head_id) if d.head_id else next((e for e in staff if e.is_head), None)
        if not head:  # boshliq belgilanmagan: tanishuvda o'zini "boshliq" deb aytgan xodim
            head = next((e for e in staff if _says_head(ob_by_emp.get(e.id))), None)
        dep_obs = [ob_by_emp[e.id] for e in staff if e.id in ob_by_emp]
        notes = [n for o in dep_obs for n in _notes(o)]
        learn = ("done" if any(o.status in ("done", "review") for o in dep_obs)
                 else "progress" if dep_obs else "none")
        ids = {e.id for e in staff}
        d_tasks = [k for k in open_tasks if k.assignee_id in ids]
        d_reps = [r for r in reports if r["employee_id"] in ids]
        d_escs = [x for x in escs if x.subject_employee_id in ids]
        late = sum(r["status"] == "late" for r in d_reps) + sum(
            bool(k.due_at and k.due_at < t) for k in d_tasks)
        departments.append({
            "id": d.id, "name": uz_latin(d.name), "pending": d.name.startswith("Aniqlanmoqda"),
            "head": {"id": head.id, "name": name(head), "position": uz_latin(head.position or "")} if head else None,
            "staff": len(staff), "task_line": _task_line(d.profile, notes), "learn": learn,
            "facts": len(notes) + (1 if d.profile else 0),
            "tasks_open": len(d_tasks), "reports_total": len(d_reps),
            "reports_done": sum(r["status"] == "done" for r in d_reps), "late": late, "issues": len(d_escs),
            "state": "bad" if late or d_escs else ("ok" if d_reps or d_tasks else "idle"),
        })

    attention = []
    for r in reports:
        if r["status"] == "late":
            attention.append({"type": "report", "title": f"{r['employee']}: «{r['title']}» hisoboti kelmadi",
                              "sub": f"Muddat {r['due'][11:16]}", "employee_id": r["employee_id"], "at": r["due"]})
    for k in open_tasks:
        if k.due_at and k.due_at < t and "hisobot" not in k.title.lower():
            attention.append({"type": "task", "title": f"{name(emp_by_id[k.assignee_id])}: topshiriq muddati o'tdi",
                              "sub": uz_latin(k.title), "employee_id": k.assignee_id, "task_id": k.id,
                              "at": k.due_at.isoformat()})
    for x in escs:
        if x.status in ("open", "waiting_head"):
            e = emp_by_id.get(x.subject_employee_id)
            attention.append({"type": "escalation", "title": f"{name(e) or 'Xodim'}: javob bermayapti" if x.kind == "no_reply"
                              else (name(e) or "Masala"), "sub": _clean(x.summary)[:180], "employee_id": x.subject_employee_id,
                              "escalation_id": x.id, "at": x.created_at.isoformat()})

    people_done = sum(1 for e in emps if ob_by_emp.get(e.id) and ob_by_emp[e.id].status in ("done", "review"))
    return {
        "now": t.isoformat(),
        "summary": {
            "departments": len(departments), "people": len(emps), "learned_people": people_done,
            "learning_people": sum(1 for e in emps if ob_by_emp.get(e.id) and ob_by_emp[e.id].status == "in_progress"),
            "reports_total": len(reports), "reports_done": sum(r["status"] == "done" for r in reports),
            "reports_late": sum(r["status"] == "late" for r in reports),
            "tasks_open": len(open_tasks), "tasks_overdue": sum(bool(k.due_at and k.due_at < t) for k in open_tasks),
            "waiting": sum(x.status in ("open", "waiting_head") for x in escs),
        },
        "attention": attention[:30],
        "departments": departments,
        "reports": reports,
        "schedules": [{"id": s.id, "title": uz_latin(s.title), "employee": name(emp_by_id.get(s.employee_id)),
                       "employee_id": s.employee_id, "due_time": s.due_time, "weekdays": sorted(_weekdays(s.weekdays))}
                      for s in scheds if s.employee_id in emp_by_id],
        "people": [{
            "id": e.id, "name": name(e), "position": uz_latin(e.position or "") or None,
            "department_id": e.department_id,
            "department": uz_latin(next((d.name for d in deps if d.id == e.department_id), "") or "") or None,
            "role": "director" if e.is_director else ("head" if e.is_head else "staff"),
            "telegram": bool(e.tg_user_id),
            "learn": (ob_by_emp[e.id].status if e.id in ob_by_emp else None),
            "tasks_open": sum(k.assignee_id == e.id for k in open_tasks),
            "tasks_overdue": sum(k.assignee_id == e.id and bool(k.due_at and k.due_at < t) for k in open_tasks),
            "no_reply_7d": 0 if e.is_director else int(noreply.get(e.id, 0)),
            "last_seen": last_seen[e.id].isoformat() if e.id in last_seen else None,
        } for e in sorted(emps, key=lambda e: (not e.is_director, not e.is_head, uz_latin(e.full_name)))],
    }


@router.get("/department/{dep_id}")
async def department(dep_id: int):
    t, today, deps, emps, obs, scheds, subs, tasks, escs, noreply, last_seen = await _load()
    d = next((x for x in deps if x.id == dep_id), None)
    if not d:
        raise HTTPException(404, "Bo'lim topilmadi")
    emp_by_id = {e.id: e for e in emps}
    staff = [e for e in emps if e.department_id == d.id and not e.is_director]
    ids = {e.id for e in staff}
    ob_by_emp = {o.employee_id: o for o in obs}
    reports = [r for r in _report_rows(t, scheds, subs, tasks, emp_by_id) if r["employee_id"] in ids]
    head = emp_by_id.get(d.head_id) if d.head_id else next((e for e in staff if e.is_head), None)
    return {
        "id": d.id, "name": uz_latin(d.name),
        "head": {"id": head.id, "name": name(head)} if head else None,
        "profile": uz_latin(d.profile) if d.profile else None,
        "learned": [{"employee": name(emp_by_id.get(o.employee_id)), "status": o.status,
                     "summary": uz_latin(o.summary) if o.summary else None, "notes": _notes(o)}
                    for o in obs if o.employee_id in ids and (o.notes or o.summary)],
        "staff": [{"id": e.id, "name": name(e), "position": uz_latin(e.position or "") or None,
                   "head": e.is_head, "telegram": bool(e.tg_user_id),
                   "learn": ob_by_emp[e.id].status if e.id in ob_by_emp else None,
                   "last_seen": last_seen[e.id].isoformat() if e.id in last_seen else None,
                   "no_reply_7d": int(noreply.get(e.id, 0))} for e in staff],
        "reports": reports,
        "schedules": [{"id": s.id, "title": uz_latin(s.title), "employee": name(emp_by_id.get(s.employee_id)),
                       "due_time": s.due_time, "weekdays": sorted(_weekdays(s.weekdays))}
                      for s in scheds if s.employee_id in ids],
        "tasks": [_task_dict(k, emp_by_id, t) for k in tasks if k.assignee_id in ids],
        "issues": [{"id": x.id, "summary": _clean(x.summary)[:300], "status": x.status, "at": x.created_at.isoformat(),
                    "employee": name(emp_by_id.get(x.subject_employee_id)), "employee_id": x.subject_employee_id}
                   for x in escs if x.subject_employee_id in ids],
    }


@router.get("/report-data")
async def report_data(day: str | None = None):
    """Rasmdan o'qilgan hisobotlar (to'liq jadval). day=YYYY-MM-DD, bo'lmasa bugun."""
    from datetime import date as _date

    from app.models import ReportData
    d = _date.fromisoformat(day) if day else now().date()
    async with session() as db:
        items = (await db.execute(select(ReportData).where(ReportData.for_date == d).order_by(ReportData.id))).scalars().all()
        emps = {e.id: e for e in (await db.execute(select(Employee))).scalars()}
        days = [x for (x,) in (await db.execute(select(ReportData.for_date).distinct().order_by(
            ReportData.for_date.desc()).limit(60))).all()]
    return {"day": d.isoformat(), "days": [x.isoformat() for x in days], "items": [{
        "id": r.id, "kind": r.kind, "title": uz_latin(r.title), "employee": name(emps.get(r.employee_id)),
        "columns": json.loads(r.columns), "rows": json.loads(r.rows),
        "totals": json.loads(r.totals) if r.totals else {}, "check": uz_latin(r.check_note) if r.check_note else None,
        "photo": bool(r.media_path), "at": r.created_at.isoformat()} for r in items]}


@router.get("/report-data/{rid}/photo")
async def report_photo(rid: int):
    from fastapi.responses import FileResponse

    from app.config import ROOT
    from app.models import ReportData
    async with session() as db:
        r = await db.get(ReportData, rid)
    if not r or not r.media_path:
        raise HTTPException(404)
    from pathlib import Path
    p = Path(r.media_path).resolve()
    if not p.is_file() or not p.is_relative_to((ROOT / "data").resolve()):
        raise HTTPException(404)
    return FileResponse(p)
