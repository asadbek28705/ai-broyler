"""Kamera serveridan kelgan hodisalarni qayta ishlash (server tomoni)."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

from sqlalchemy import select

from app.brain.roles import activity, current_role
from app.config import policy, settings
from app.db import now, session
from app.models import AbsenceCase, CameraEvent, Chat, Employee, ProductMovement
from app.services import escalation
from app.telegram.messenger import send, send_to_employee

log = logging.getLogger("vision_events")

ALERT_TITLES = {
    "restricted_zone": "Ruxsatsiz zonada odam",
    "after_hours": "Ish vaqtidan tashqari harakat",
    "loitering": "Uzoq vaqt bir joyda turibdi",
    "vehicle_out": "Mashina chiqdi - hujjat topilmadi",
    "crowd": "Odam to'planishi",
}


def _in_work_hours(ts: datetime) -> bool:
    s = settings()
    return s.work_start <= ts.strftime("%H:%M") < s.work_end


async def _management_chats() -> list[int]:
    async with session() as db:
        return [c.tg_chat_id for c in (await db.execute(select(Chat).where(Chat.kind == "management", Chat.enabled.is_(True)))).scalars()]


async def handle(ev: dict) -> CameraEvent:
    """ev: {camera_id, zone, kind, count, severity, ts, duration_sec, snapshot_path, details}"""
    token = current_role.set("kuzatuvchi")
    try:
        return await _handle(ev)
    finally:
        current_role.reset(token)


async def _handle(ev: dict) -> CameraEvent:
    ts = datetime.fromisoformat(ev["ts"]) if ev.get("ts") else now()
    async with session() as db:
        emp = None
        if ev.get("zone"):
            emp = (await db.execute(select(Employee).where(Employee.desk_zone == ev["zone"]))).scalars().first()
        ce = CameraEvent(ts=ts, camera_id=ev["camera_id"], zone=ev.get("zone"), kind=ev["kind"],
                         count=ev.get("count", 1), severity=ev.get("severity", "info"),
                         employee_id=emp.id if emp else None, duration_sec=ev.get("duration_sec"),
                         snapshot_path=ev.get("snapshot_path"), details=ev.get("details"))
        db.add(ce)
        await db.flush()
        ce_id = ce.id

    kind = ev["kind"]
    if kind != "visitor_in" or ev.get("count", 1) >= 5:
        desc = {"desk_absent": f"{emp.full_name if emp else ev.get('zone')} joyida yo'q",
                "desk_present": f"{emp.full_name if emp else ev.get('zone')} joyida",
                "visitor_in": f"do'konga {ev.get('count')} mijoz kirdi"}.get(kind, ALERT_TITLES.get(kind, kind))
        await activity("watching" if ev.get("severity", "info") == "info" else "tool", desc)
    if kind == "desk_absent" and emp and _in_work_hours(ts):
        await _on_desk_absent(emp, ts, ev.get("duration_sec") or 0)
    elif kind == "desk_present" and emp:
        await _on_desk_present(emp, ts)
    elif kind == "vehicle_out":
        await _on_vehicle_out(ce_id, ev, ts)
    elif ev.get("severity") == "alert" or kind in ("restricted_zone", "after_hours", "loitering"):
        await _alert(ce_id, ev, ts)
    return ce


async def _on_desk_absent(emp: Employee, ts: datetime, duration_sec: int) -> None:
    started = ts - timedelta(seconds=duration_sec)
    async with session() as db:
        case = (await db.execute(select(AbsenceCase).where(
            AbsenceCase.employee_id == emp.id, AbsenceCase.ended_at.is_(None)))).scalars().first()
        if case is None:
            case = AbsenceCase(employee_id=emp.id, started_at=started)
            db.add(case)
            await db.flush()
        if case.declared_reason or case.asked:
            return  # oldindan aytib ketgan yoki allaqachon so'ralgan
        case.asked = True
        case_id = case.id
    mins = max(1, duration_sec // 60)
    await send_to_employee(
        emp, f"{emp.full_name.split()[0]}, kamera bo'yicha {mins} daqiqadan beri ish joyingizda emassiz "
             f"({started:%H:%M} dan). Qayerdasiz va qachon qaytasiz?",
        kind="absence", ref_type="absence", ref_id=case_id, requires_reply=True)


async def _on_desk_present(emp: Employee, ts: datetime) -> None:
    async with session() as db:
        case = (await db.execute(select(AbsenceCase).where(
            AbsenceCase.employee_id == emp.id, AbsenceCase.ended_at.is_(None)))).scalars().first()
        if case:
            case.ended_at = ts


async def _on_vehicle_out(ce_id: int, ev: dict, ts: datetime) -> None:
    window = policy().get("vision", {}).get("vehicle_document_window_min", 30)
    async with session() as db:
        doc = (await db.execute(select(ProductMovement).where(
            ProductMovement.kind == "out",
            ProductMovement.ts >= ts - timedelta(minutes=window),
            ProductMovement.ts <= ts + timedelta(minutes=window)))).scalars().first()
    if doc:
        return
    # hujjat hali kiritilmagan bo'lishi mumkin - shu yerda ogohlantirib qo'yamiz
    await _alert(ce_id, {**ev, "details": (ev.get("details") or "") +
                         f" | {window} daqiqa ichida chiqim (nakladnoy/tarozi) yozuvi yo'q"}, ts)


async def _alert(ce_id: int, ev: dict, ts: datetime) -> None:
    title = ALERT_TITLES.get(ev["kind"], ev["kind"])
    text = (f"🚨 <b>{title}</b>\nKamera: {ev['camera_id']}" + (f", zona: {ev['zone']}" if ev.get("zone") else "")
            + f"\nVaqt: {ts:%d.%m %H:%M}" + (f"\n{ev['details']}" if ev.get("details") else ""))
    for chat_id in await _management_chats():
        await send(chat_id, text, kind="alert", ref_type="camera_event", ref_id=ce_id,
                   file=ev.get("snapshot_path"))
    await escalation.escalate("suspicious", f"{title}. {ev.get('details') or ''} ({ts:%H:%M}, {ev['camera_id']})",
                              ref_type="camera_event", ref_id=ce_id, snapshot=ev.get("snapshot_path"))
    async with session() as db:
        (await db.get(CameraEvent, ce_id)).handled = True


async def check_long_absences() -> None:
    """So'ralgan, lekin izoh bermagan va uzoq yo'q xodimlar -> rahbarga."""
    threshold = settings().desk_absence_alert_min * 3
    async with session() as db:
        cases = (await db.execute(select(AbsenceCase).where(
            AbsenceCase.ended_at.is_(None), AbsenceCase.declared_reason.is_(None),
            AbsenceCase.started_at < now() - timedelta(minutes=threshold)))).scalars().all()
    for c in cases:
        await escalation.escalate(
            "absence", f"{c.started_at:%H:%M} dan beri ish joyida yo'q, sababini aytmadi.",
            subject_employee_id=c.employee_id, ref_type="absence", ref_id=c.id)
