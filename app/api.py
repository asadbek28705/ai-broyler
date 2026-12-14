"""HTTP API: kamera hodisalari, tarozi, boshqaruv paneli."""
from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import json
import uuid

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlalchemy import select

from app.config import ROOT, settings
from app.db import now, session
from app.models import (
    AbsenceCase, AuditLog, CameraEvent, Chat, Client, Department, Employee, Escalation, Meeting,
    ProductMovement, ReportSchedule, Task,
)
from app.brain.roles import ROLES
from app.models import AgentActivity, Order, Weighing
from app.services import accounting, excel, presence, scale as scale_svc, vision_events, warehouse

app = FastAPI(title="Chorkesar AI Agent")
app.mount("/static", StaticFiles(directory=str(ROOT / "app" / "web")), name="static")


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
    """Oddiy JSON (tarozi dasturi rasmsiz yuborsa). scale_id berilsa - to'liq tarozi oqimi (netto, Telegram)."""
    scale_id: str | None = None
    kind: str = "out"  # produced | out | in | waste
    weight_kg: float
    product: str = "tovuq go'shti"
    units: int | None = None
    vehicle: str | None = None
    document_no: str | None = None
    client_id: int | None = None


@app.post("/api/scale", dependencies=[Depends(auth)])
async def scale(r: ScaleReading):
    if r.scale_id:
        return await scale_svc.reading(r.scale_id, r.weight_kg, vehicle=r.vehicle, source="api")
    async with session() as db:
        pm = ProductMovement(source="scale", **r.model_dump(exclude={"scale_id"}))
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


# ------------------------------------------------------------------ jonli kamera
@app.post("/api/vision/live/{cam_id}", dependencies=[Depends(auth)])
async def live_push(cam_id: str, frame: UploadFile = File(...), state: str = Form("{}")):
    presence.LIVE[cam_id] = {"jpeg": await frame.read(), "ts": now(), "state": json.loads(state)}
    return {"ok": True}


@app.get("/api/vision/live/{cam_id}.jpg", dependencies=[Depends(auth)])
async def live_frame(cam_id: str):
    item = presence.LIVE.get(cam_id)
    if not item:
        raise HTTPException(404, "Kadr yo'q")
    return Response(item["jpeg"], media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@app.get("/api/cameras", dependencies=[Depends(auth)])
async def cameras():
    async with session() as db:
        zones = {e.desk_zone: e.full_name for e in (await db.execute(
            select(Employee).where(Employee.desk_zone.is_not(None)))).scalars()}
    out = []
    for cam_id, item in presence.LIVE.items():
        st = item["state"]
        for d in st.get("desks", []):
            d["employee"] = zones.get(d["zone"])
        out.append({"id": cam_id, "ts": item["ts"], "online": (now() - item["ts"]).total_seconds() < 30, **st})
    return {"cameras": out, "presence": await presence.day_report()}


# ------------------------------------------------------------------ tarozi
@app.post("/api/scale/reading", dependencies=[Depends(auth)])
async def scale_reading(scale_id: str = Form(...), weight_kg: float = Form(...), vehicle: str | None = Form(None),
                        photo: UploadFile | None = File(None)):
    path = None
    if photo is not None:
        d = ROOT / "data" / "scale"
        d.mkdir(parents=True, exist_ok=True)
        path = str(d / f"{scale_id}_{now():%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:6]}.jpg")
        Path(path).write_bytes(await photo.read())
    return await scale_svc.reading(scale_id, weight_kg, photo_path=path, vehicle=vehicle)


@app.get("/api/weighings", dependencies=[Depends(auth)])
async def weighings(limit: int = 100):
    rows = await scale_svc.recent(limit)
    today = now().replace(hour=0, minute=0, second=0, microsecond=0)
    async with session() as db:
        closed = (await db.execute(select(Weighing).where(Weighing.ts >= today, Weighing.net_kg.is_not(None),
                                                          Weighing.stage != "first"))).scalars().all()
    totals = {"out_kg": sum(w.net_kg for w in closed if w.direction == "out"),
              "in_kg": sum(w.net_kg for w in closed if w.direction == "in"),
              "produced_kg": sum(w.net_kg for w in closed if w.direction == "produced"),
              "count": len(closed)}
    return {"weighings": rows, "today": totals, "open": [r for r in rows if r["status"] == "open"]}


@app.get("/api/weighing/{wid}/photo", dependencies=[Depends(auth)])
async def weighing_photo(wid: int):
    async with session() as db:
        w = await db.get(Weighing, wid)
    if not w or not w.photo_path or not Path(w.photo_path).exists():
        raise HTTPException(404)
    return FileResponse(w.photo_path)


# ------------------------------------------------------------------ ombor, buyurtmalar
@app.get("/api/warehouse", dependencies=[Depends(auth)])
async def warehouse_view():
    async with session() as db:
        rows = (await db.execute(select(Order, Client).join(Client, Order.client_id == Client.id).where(
            Order.status.in_(["new", "confirmed", "loading"])).order_by(Order.deliver_at))).all()
    return {"stock": await warehouse.stock_levels(),
            "orders": [{"id": o.id, "client": c.name, "product": o.product, "qty_kg": o.qty_kg,
                        "deliver_at": o.deliver_at, "status": o.status, "vehicle": o.vehicle} for o, c in rows]}


# ------------------------------------------------------------------ Excel
@app.get("/api/export.xlsx", dependencies=[Depends(auth)])
async def export_xlsx(period: str = "today"):
    data = await excel.build(period)
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="chorkesar_{period}_{now():%Y%m%d}.xlsx"'})


@app.post("/api/import/{kind}", dependencies=[Depends(auth)])
async def import_xlsx(kind: str, file: UploadFile = File(...)):
    data = await file.read()
    try:
        if kind == "clients":
            return await excel.import_clients(data)
        if kind == "employees":
            return await excel.import_employees(data)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    raise HTTPException(404, "kind: clients | employees")


# ------------------------------------------------------------------ virtual ofis
@app.get("/api/office", dependencies=[Depends(auth)])
async def office():
    async with session() as db:
        feed = (await db.execute(select(AgentActivity).order_by(AgentActivity.ts.desc()).limit(60))).scalars().all()
        agents = []
        for key, r in ROLES.items():
            last = (await db.execute(select(AgentActivity).where(AgentActivity.agent == key).order_by(
                AgentActivity.ts.desc()).limit(1))).scalars().first()
            last_busy = (await db.execute(select(AgentActivity).where(
                AgentActivity.agent == key, AgentActivity.state != "idle").order_by(
                AgentActivity.ts.desc()).limit(1))).scalars().first()
            today = now().replace(hour=0, minute=0, second=0, microsecond=0)
            done = (await db.execute(select(AgentActivity.id).where(
                AgentActivity.agent == key, AgentActivity.ts >= today,
                AgentActivity.state.in_(["tool", "escalating", "meeting", "message"])))).all()
            age = (now() - last.ts).total_seconds() if last else 1e9
            state = last.state if last and age < 90 else "idle"
            agents.append({"key": key, "name": r["name"], "emoji": r["emoji"], "color": r["color"], "room": r["room"],
                           "about": r["about"], "state": state, "to": last.to_agent if last and age < 90 else None,
                           "text": (last_busy.text if last_busy else None),
                           "since": last_busy.ts if last_busy else None, "done_today": len(done)})
        open_tasks = (await db.execute(select(Task.id).where(Task.status.in_(["open", "in_progress", "blocked"])))).all()
        waiting = (await db.execute(select(Escalation.id).where(Escalation.status != "resolved"))).all()
    st = await accounting.stats("today")
    return {"agents": agents, "kpis": {"open_tasks": len(open_tasks), "escalations": len(waiting),
                                       "meat_out_t": st["meat_out_t"], "visitors": st["shop_visitors"],
                                       "receivables": st["total_receivables"], "alerts": st["camera_alerts"]},
            "feed": [{"ts": a.ts, "agent": a.agent, "state": a.state, "text": a.text, "to": a.to_agent}
                     for a in feed if a.state != "idle"]}


# ------------------------------------------------------------------ sahifalar
def _page(name: str) -> str:
    return (ROOT / "app" / "web" / name).read_text(encoding="utf-8")


@app.get("/", response_class=HTMLResponse)
async def index():
    return _page("index.html")


@app.get("/markaz", response_class=HTMLResponse)
async def center_page():
    return _page("center.html")


@app.get("/office", response_class=HTMLResponse)
async def office_page():
    return _page("office.html")


@app.get("/kameralar", response_class=HTMLResponse)
async def cameras_page():
    return _page("cameras.html")


@app.get("/sozlash", response_class=HTMLResponse)
async def setup_page():
    return _page("setup.html")


@app.get("/tarozi", response_class=HTMLResponse)
async def scale_page():
    return _page("scale.html")


@app.get("/healthz")
async def health():
    return {"ok": True, "time": datetime.now().isoformat()}


from app.setup_api import router as setup_router  # noqa: E402

app.include_router(setup_router, dependencies=[Depends(auth)])
