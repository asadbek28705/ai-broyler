"""HTTP API: kamera hodisalari, tarozi, boshqaruv paneli."""
from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import json
import uuid

from fastapi import Depends, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlalchemy import select

from app.config import APP_DIR, ROOT
from app.db import now, session
from app.models import (
    AbsenceCase, AuditLog, CameraEvent, Chat, Client, Department, Employee, Escalation, Meeting,
    ProductMovement, ReportSchedule, Task,
)
from app.brain.roles import ROLES
from app.models import AgentActivity, Order, Weighing
from app.services import accounting, excel, presence, scale as scale_svc, vision_events, warehouse

app = FastAPI(title="Chorkesar AI Agent")
app.mount("/static", StaticFiles(directory=str(APP_DIR / "web")), name="static")


from app.auth.api import any_auth, machine_only, require_role  # noqa: E402

auth = any_auth  # o'qish: foydalanuvchi (cookie) yoki mashina (token)
admin_only = require_role("boss", "admin")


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


@app.post("/api/vision/event", dependencies=[Depends(machine_only)])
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


@app.post("/api/scale", dependencies=[Depends(machine_only)])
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
        sids = {x.subject_employee_id for x in escs if x.subject_employee_id}
        names = {e.id: e.full_name for e in (await db.execute(
            select(Employee).where(Employee.id.in_(sids)))).scalars()} if sids else {}
    return {
        "stats": st,
        "debtors": await accounting.debtors(),
        "tasks": [{"id": t.id, "title": t.title, "assignee": e.full_name, "status": t.status,
                   "due_at": t.due_at, "overdue": bool(t.due_at and t.due_at < now()),
                   "last_update": t.last_update} for t, e in tasks],
        "escalations": [{"id": x.id, "kind": x.kind, "summary": x.summary, "status": x.status,
                         "decision": x.head_decision, "at": x.created_at,
                         "subject_id": x.subject_employee_id,
                         "subject": names.get(x.subject_employee_id)} for x in escs],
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


@app.post("/api/employees", dependencies=[Depends(admin_only)])
async def add_employee(e: EmployeeIn):
    from app.seed import upsert_employee
    emp_id = await upsert_employee(e.model_dump())
    return {"id": emp_id}


class TaskIn(BaseModel):
    assignee_id: int
    title: str
    description: str | None = None
    due_at: str | None = None
    checkin_minutes: int | None = None


@app.post("/api/tasks")
async def give_task(p: TaskIn, u=Depends(admin_only)):
    """Boshliq dasturdan topshiriq beradi: agent uni xodimga Telegramda yuboradi va kuzatib boradi."""
    from app.brain.tools import Ctx, t_create_task
    if not p.title.strip():
        raise HTTPException(400, "Topshiriq matni bo'sh")
    async with session() as db:
        boss = await db.get(Employee, u.employee_id) if u and u.employee_id else None
        emp = await db.get(Employee, p.assignee_id)
    if not emp or not emp.active:
        raise HTTPException(404, "Xodim topilmadi")
    desc = (p.description or "").strip()
    desc = (desc + "\n" if desc else "") + "Rahbariyat topshirig'i"
    res = await t_create_task(Ctx(sender=boss), {
        "assignee_id": p.assignee_id, "title": p.title.strip(), "description": desc or None,
        "due_at": p.due_at or None, "checkin_minutes": p.checkin_minutes or None})
    return res


class ReplyIn(BaseModel):
    text: str


@app.post("/api/escalations/{esc_id}/reply")
async def reply_escalation(esc_id: int, p: ReplyIn, u=Depends(admin_only)):
    """Boshliq "Sizdan javob kutilmoqda" bandiga dasturdan javob (qaror) yozadi; agent uni bajaradi."""
    import asyncio

    from app.brain import agent
    from app.brain.tools import Ctx
    from app.services.escalation import record_decision
    text = p.text.strip()
    if not text:
        raise HTTPException(400, "Javob bo'sh")
    esc = await record_decision(esc_id, text)
    if not esc:
        raise HTTPException(404, "Topilmadi")
    async with session() as db:
        boss = await db.get(Employee, u.employee_id) if u and u.employee_id else None
    trigger = (f"[Boshliq dastur (panel) orqali eskalatsiya #{esc.id} bo'yicha qaror yozdi]\n"
               f"Eskalatsiya: {esc.summary}\n"
               f"Xodim id: {esc.subject_employee_id}\n"
               f"Boshliq qarori: {text}\n\n"
               "Shu qarorni bajaring: kerak bo'lsa xodimga send_message bilan yozing, topshiriq bering yoki "
               "eslatma qo'ying. Bu chat yo'q - reply ishlatmang. Xodimga boshliqning ismini aytmang, "
               "\"rahbariyat qarori\" deb yozing.")
    asyncio.create_task(agent.run(trigger, Ctx(sender=boss)))
    return {"ok": True}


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


@app.patch("/api/chats/{tg_chat_id}", dependencies=[Depends(admin_only)])
async def patch_chat(tg_chat_id: int, p: ChatPatch):
    async with session() as db:
        c = (await db.execute(select(Chat).where(Chat.tg_chat_id == tg_chat_id))).scalars().first()
        if not c:
            c = Chat(tg_chat_id=tg_chat_id)
            db.add(c)
        c.enabled = p.kind != "off"          # "off" - agent bu guruhda ishlamaydi
        c.kind = c.kind if p.kind == "off" else p.kind
        c.department_id, c.client_id = p.department_id, p.client_id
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
@app.post("/api/vision/live/{cam_id}", dependencies=[Depends(machine_only)])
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
@app.post("/api/scale/reading", dependencies=[Depends(machine_only)])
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


@app.post("/api/import/{kind}", dependencies=[Depends(admin_only)])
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


@app.get("/api/office/company", dependencies=[Depends(auth)])
async def office_company():
    """3D ofis: rahbariyat, bo'limlar (xonalar), xodimlar, o'rganish holati, yaqin yig'ilish."""
    from app.config import settings
    from app.models import Department, Employee, Meeting, MeetingInvite, Onboarding
    from app.services.onboarding import TOPICS
    topic_names = dict(TOPICS)

    def person(e: Employee, ob: Onboarding | None = None) -> dict:
        notes = json.loads(ob.notes or "[]") if ob else []
        return {"id": e.id, "name": e.full_name, "address": e.address_as, "position": e.position,
                "is_head": e.is_head, "is_director": e.is_director, "username": e.tg_username,
                "onboarding": ({"status": ob.status, "done": len({n["topic"] for n in notes}),
                                "total": len(TOPICS), "started_at": ob.started_at,
                                "notes": [{"topic": n["topic"], "label": topic_names.get(n["topic"], n["topic"]),
                                           "answer": n["answer"]} for n in notes]} if ob else None)}

    async with session() as db:
        emps = (await db.execute(select(Employee).where(Employee.active.is_(True)))).scalars().all()
        obs = {o.employee_id: o for o in (await db.execute(select(Onboarding).order_by(Onboarding.id))).scalars()}
        deps = {d.id: d for d in (await db.execute(select(Department))).scalars()}
        directors = [person(e, obs.get(e.id)) for e in emps if e.is_director]
        rooms: dict[int, dict] = {}
        for e in emps:
            if e.is_director or not e.department_id or e.department_id not in deps:
                continue
            d = deps[e.department_id]
            r = rooms.setdefault(d.id, {"id": d.id, "name": d.name, "pending": d.name.startswith("Aniqlanmoqda"),
                                        "profile": d.profile, "head": None, "staff": []})
            p = person(e, obs.get(e.id))
            if d.head_id == e.id or (e.is_head and r["head"] is None):
                r["head"] = p
            else:
                r["staff"].append(p)
        for r in rooms.values():
            if r["pending"]:
                r["name"] = "Aniqlanmoqda"
        m = (await db.execute(select(Meeting).where(Meeting.status == "scheduled",
                                                    Meeting.starts_at >= now() - timedelta(hours=2)).order_by(
            Meeting.starts_at))).scalars().first()
        meeting = None
        if m:
            inv = (await db.execute(select(MeetingInvite).where(MeetingInvite.meeting_id == m.id))).scalars().all()
            names = {e.id: e.full_name for e in emps}
            meeting = {"id": m.id, "title": m.title, "starts_at": m.starts_at, "location": m.location,
                       "invites": [{"employee_id": i.employee_id, "name": names.get(i.employee_id, "?"),
                                    "status": i.status} for i in inv]}
    return {"company": settings().company_name, "directors": directors,
            "departments": sorted(rooms.values(), key=lambda r: (r["pending"], r["id"])),
            "meeting": meeting, "agents": [{"key": k, "name": r["name"], "color": r["color"]} for k, r in ROLES.items()]}


# ------------------------------------------------------------------ eski HTML sahifalar (vaqtincha, /eski/...)
def _page(name: str) -> str:
    return (APP_DIR / "web" / name).read_text(encoding="utf-8")


_LEGACY = {"": "index.html", "markaz": "center.html", "office": "office.html", "kameralar": "cameras.html",
           "tarozi": "scale.html", "sozlash": "setup.html"}


@app.get("/eski/{name:path}", response_class=HTMLResponse, include_in_schema=False)
async def legacy_page(name: str):
    f = _LEGACY.get(name.strip("/"))
    if not f:
        raise HTTPException(404)
    return _page(f)


@app.get("/api/system", dependencies=[Depends(auth)])
async def system_status():
    """Tizim holati (chap menyu pastidagi nuqtalar) - kalitlarsiz."""
    from app.setup_api import status
    s = await status()
    s["anthropic"].pop("masked", None)
    return {k: s[k] for k in ("anthropic", "bot", "userbot", "cameras_online", "scale_recent")}


@app.get("/api/usage", dependencies=[Depends(auth)])
async def ai_usage():
    from app.services import usage
    return usage.summary()


@app.get("/healthz", include_in_schema=False)
async def health():
    return {"ok": True, "time": datetime.now().isoformat()}


from app.setup_api import router as setup_router  # noqa: E402

app.include_router(setup_router, dependencies=[Depends(admin_only)])

from app.auth.api import router as auth_router  # noqa: E402

app.include_router(auth_router)

from app.stream import router as stream_router  # noqa: E402

app.include_router(stream_router)

from app.overview import router as overview_router  # noqa: E402

app.include_router(overview_router, dependencies=[Depends(auth)])


# ------------------------------------------------------------------ yangi dastur (React) - eng oxirida
SPA_DIR = ROOT / "frontend" / "dist"
if (SPA_DIR / "assets").exists():
    app.mount("/assets", StaticFiles(directory=str(SPA_DIR / "assets")), name="spa-assets")


@app.get("/{path:path}", include_in_schema=False)
async def spa(path: str):
    if path.startswith("api/"):
        raise HTTPException(404)
    if path:
        # public/ fayllari (manifest, service worker, ikonkalar) - faqat dist ichidan
        f = (SPA_DIR / path).resolve()
        if f.is_file() and f.is_relative_to(SPA_DIR.resolve()) and f.name != "index.html":
            no_cache = f.name in ("sw.js", "manifest.webmanifest")
            if f.suffix == ".apk":
                return FileResponse(f, media_type="application/vnd.android.package-archive",
                                    filename="Chorkesar-AI.apk", headers={"Cache-Control": "no-cache"})
            return FileResponse(f, headers={"Cache-Control": "no-cache"} if no_cache else None)
    index = SPA_DIR / "index.html"
    if not index.exists():
        return HTMLResponse("<p>Frontend yig'ilmagan: <code>cd frontend && npm run build</code></p>", status_code=503)
    return FileResponse(index, headers={"Cache-Control": "no-cache"})
