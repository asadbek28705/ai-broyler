"""HTTP API: kamera hodisalari, tarozi, boshqaruv paneli."""
from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel
from sqlalchemy import select

from app.config import ROOT, settings
from app.db import now, session
from app.models import (
    AbsenceCase, AuditLog, CameraEvent, Chat, Client, Department, Employee, Escalation, Meeting,
    ProductMovement, ReportSchedule, Task,
)
from app.services import accounting, vision_events

app = FastAPI(title="Chorkesar AI Agent")


def auth(authorization: str = Header(default=""), token: str | None = None):
    t = authorization.removeprefix("Bearer ").strip() or (token or "")
    if t != settings().api_token:
        raise HTTPException(401, "Token noto'g'ri")


# ------------------------------------------------------------------ kamera va tarozi
class VisionEvent(BaseModel):
    camera_id: str
    kind: str
    zone: str | None = None
    count: int = 1
    severity: str = "info"
    ts: str | None = None
    duration_sec: int | None = None
    snapshot_path: str | None = None
    details: str | None = None


@app.post("/api/vision/event", dependencies=[Depends(auth)])
async def vision_event(ev: VisionEvent):
    ce = await vision_events.handle(ev.model_dump())
    return {"id": ce.id}


class ScaleReading(BaseModel):
    """Elektron tarozi (yoki uning dasturi) shu manzilga yuboradi."""
    kind: str = "out"  # produced | out | in | waste
    weight_kg: float
    product: str = "tovuq go'shti"
    units: int | None = None
    vehicle: str | None = None
    document_no: str | None = None
    client_id: int | None = None


@app.post("/api/scale", dependencies=[Depends(auth)])
async def scale(r: ScaleReading):
    async with session() as db:
        pm = ProductMovement(source="scale", **r.model_dump())
        db.add(pm)
        await db.flush()
        return {"id": pm.id}


# ------------------------------------------------------------------ panel ma'lumotlari
@app.get("/api/dashboard", dependencies=[Depends(auth)])
async def dashboard(period: str = "today"):
    st = await accounting.stats(period)
    async with session() as db:
        tasks = (await db.execute(select(Task, Employee).join(Employee, Task.assignee_id == Employee.id).where(
            Task.status.in_(["open", "in_progress", "blocked"])).order_by(Task.due_at))).all()
        escs = (await db.execute(select(Escalation).order_by(Escalation.created_at.desc()).limit(30))).scalars().all()
        alerts = (await db.execute(select(CameraEvent).where(CameraEvent.severity.in_(["alert", "warn"])).order_by(
            CameraEvent.ts.desc()).limit(30))).scalars().all()
        absences = (await db.execute(select(AbsenceCase, Employee).join(
            Employee, AbsenceCase.employee_id == Employee.id).where(
            AbsenceCase.started_at > now() - timedelta(days=1)).order_by(AbsenceCase.started_at.desc()))).all()
        meetings = (await db.execute(select(Meeting).where(Meeting.starts_at > now() - timedelta(hours=3)).order_by(
            Meeting.starts_at))).scalars().all()
        log = (await db.execute(select(AuditLog).order_by(AuditLog.ts.desc()).limit(40))).scalars().all()
    return {
        "stats": st,
        "debtors": await accounting.debtors(),
        "tasks": [{"id": t.id, "title": t.title, "assignee": e.full_name, "status": t.status,
                   "due_at": t.due_at, "overdue": bool(t.due_at and t.due_at < now()),
                   "last_update": t.last_update} for t, e in tasks],
        "escalations": [{"id": x.id, "kind": x.kind, "summary": x.summary, "status": x.status,
                         "decision": x.head_decision, "at": x.created_at} for x in escs],
        "alerts": [{"id": a.id, "ts": a.ts, "camera": a.camera_id, "kind": a.kind, "zone": a.zone,
                    "details": a.details, "snapshot": bool(a.snapshot_path)} for a in alerts],
        "absences": [{"employee": e.full_name, "from": c.started_at, "to": c.ended_at,
                      "minutes": int(((c.ended_at or now()) - c.started_at).total_seconds() // 60),
                      "reason": c.declared_reason, "accepted": c.accepted} for c, e in absences],
        "meetings": [{"id": m.id, "title": m.title, "starts_at": m.starts_at, "status": m.status} for m in meetings],
        "log": [{"ts": l.ts, "actor": l.actor, "action": l.action, "details": l.details} for l in log],
    }


@app.get("/api/snapshot/{event_id}", dependencies=[Depends(auth)])
async def snapshot(event_id: int):
    async with session() as db:
        ev = await db.get(CameraEvent, event_id)
    if not ev or not ev.snapshot_path or not Path(ev.snapshot_path).exists():
        raise HTTPException(404)
    return FileResponse(ev.snapshot_path)


# ------------------------------------------------------------------ ma'lumotnomalar (sozlash)
class EmployeeIn(BaseModel):
    full_name: str
    position: str | None = None
    phone: str | None = None
    tg_user_id: int | None = None
    tg_username: str | None = None
    department: str | None = None
    is_head: bool = False
    is_director: bool = False
    desk_zone: str | None = None


@app.get("/api/employees", dependencies=[Depends(auth)])
async def employees():
    async with session() as db:
        rows = (await db.execute(select(Employee, Department).outerjoin(
            Department, Employee.department_id == Department.id))).all()
    return [{"id": e.id, "full_name": e.full_name, "position": e.position, "department": d.name if d else None,
             "tg_user_id": e.tg_user_id, "tg_username": e.tg_username, "is_head": e.is_head,
             "is_director": e.is_director, "desk_zone": e.desk_zone, "active": e.active} for e, d in rows]


@app.post("/api/employees", dependencies=[Depends(auth)])
async def add_employee(e: EmployeeIn):
    from app.seed import upsert_employee
    emp_id = await upsert_employee(e.model_dump())
    return {"id": emp_id}


@app.get("/api/chats", dependencies=[Depends(auth)])
async def chats():
    async with session() as db:
        rows = (await db.execute(select(Chat))).scalars().all()
    return [{"id": c.id, "tg_chat_id": c.tg_chat_id, "title": c.title, "kind": c.kind,
             "department_id": c.department_id, "client_id": c.client_id} for c in rows]


class ChatPatch(BaseModel):
    kind: str
    department_id: int | None = None
    client_id: int | None = None


@app.patch("/api/chats/{tg_chat_id}", dependencies=[Depends(auth)])
async def patch_chat(tg_chat_id: int, p: ChatPatch):
    async with session() as db:
        c = (await db.execute(select(Chat).where(Chat.tg_chat_id == tg_chat_id))).scalars().first()
        if not c:
            c = Chat(tg_chat_id=tg_chat_id)
            db.add(c)
        c.kind, c.department_id, c.client_id = p.kind, p.department_id, p.client_id
        if p.department_id:
            dep = await db.get(Department, p.department_id)
            if dep:
                dep.group_chat_id = tg_chat_id
        if p.client_id:
            cl = await db.get(Client, p.client_id)
            if cl:
                cl.tg_chat_id = tg_chat_id
    return {"ok": True}


@app.get("/api/reports", dependencies=[Depends(auth)])
async def reports():
    async with session() as db:
        rows = (await db.execute(select(ReportSchedule))).scalars().all()
    return [{"id": r.id, "title": r.title, "employee_id": r.employee_id, "due_time": r.due_time,
             "weekdays": r.weekdays, "tg_chat_id": r.tg_chat_id} for r in rows]


@app.get("/", response_class=HTMLResponse)
async def index():
    return (ROOT / "app" / "web" / "index.html").read_text(encoding="utf-8")


@app.get("/healthz")
async def health():
    return {"ok": True, "time": datetime.now().isoformat()}
