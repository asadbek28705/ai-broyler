"""Jonli oqim (Server-Sent Events): agent harakatlari, eskalatsiyalar, kamera ogohlantirishlari.

Brauzer `/api/stream` ga ulanadi va yangi hodisalarni darhol oladi.
"""
from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select

from app.auth.api import any_auth
from app.db import session
from app.models import AgentActivity, CameraEvent, Escalation

router = APIRouter()
POLL_SEC = 2.0


async def _max_ids() -> dict:
    async with session() as db:
        return {
            "activity": (await db.execute(select(func.coalesce(func.max(AgentActivity.id), 0)))).scalar_one(),
            "escalation": (await db.execute(select(func.coalesce(func.max(Escalation.id), 0)))).scalar_one(),
            "camera": (await db.execute(select(func.coalesce(func.max(CameraEvent.id), 0)))).scalar_one(),
        }


async def _new_events(last: dict) -> list[tuple[str, dict]]:
    out: list[tuple[str, dict]] = []
    async with session() as db:
        for a in (await db.execute(select(AgentActivity).where(AgentActivity.id > last["activity"]).order_by(
                AgentActivity.id).limit(100))).scalars():
            last["activity"] = a.id
            if a.state != "idle":
                out.append(("activity", {"id": a.id, "ts": a.ts.isoformat(), "agent": a.agent, "state": a.state,
                                         "text": a.text, "to": a.to_agent}))
        for e in (await db.execute(select(Escalation).where(Escalation.id > last["escalation"]).order_by(
                Escalation.id).limit(50))).scalars():
            last["escalation"] = e.id
            out.append(("escalation", {"id": e.id, "ts": e.created_at.isoformat(), "kind": e.kind,
                                       "summary": e.summary, "status": e.status}))
        for c in (await db.execute(select(CameraEvent).where(
                CameraEvent.id > last["camera"], CameraEvent.severity.in_(["warn", "alert"])).order_by(
                CameraEvent.id).limit(50))).scalars():
            last["camera"] = c.id
            out.append(("camera", {"id": c.id, "ts": c.ts.isoformat(), "kind": c.kind, "camera": c.camera_id,
                                   "zone": c.zone, "severity": c.severity, "details": c.details}))
    return out


@router.get("/api/stream", dependencies=[Depends(any_auth)])
async def stream(request: Request):
    async def gen():
        last = await _max_ids()
        yield "retry: 3000\n\n"
        ticks = 0
        while not await request.is_disconnected():
            for kind, data in await _new_events(last):
                yield f"event: {kind}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
            ticks += 1
            if ticks % 15 == 0:
                yield ": ping\n\n"  # proksi ulanishni uzib qo'ymasligi uchun
            await asyncio.sleep(POLL_SEC)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
