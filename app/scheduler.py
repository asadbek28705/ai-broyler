"""Davriy ishlar: nazorat (har daqiqa), kunlik hisobot, qarz eslatmalari."""
from __future__ import annotations

import logging

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy import select

from app.config import settings
from app.db import now, session
from app.models import Chat, Employee, Meeting, MeetingInvite
from app.services import accounting, followup, vision_events
from app.telegram.messenger import send, send_to_employee

log = logging.getLogger("scheduler")


async def daily_summary() -> None:
    st = await accounting.stats("today")
    text = f"📊 <b>Kunlik hisobot - {now():%d.%m.%Y}</b>\n\n" + accounting.stats_text(st)
    async with session() as db:
        director = (await db.execute(select(Employee).where(Employee.is_director.is_(True)))).scalars().first()
        mgmt = [c.tg_chat_id for c in (await db.execute(select(Chat).where(Chat.kind == "management"))).scalars()]
    for chat_id in mgmt:
        await send(chat_id, text, kind="summary")
    if director and not mgmt:
        await send_to_employee(director, text, kind="summary")


async def debt_reminders() -> None:
    """Haftada bir marta mijoz guruhlariga qarz qoldig'ini eslatadi."""
    for d in await accounting.debtors(min_amount=100_000):
        if d["tg_chat_id"]:
            await send(d["tg_chat_id"],
                       f"Assalomu alaykum! {d['name']}, eslatma: joriy qarzingiz <b>{d['debt_text']}</b>. "
                       f"To'lov qilgach chekni shu guruhga tashlang.", kind="debt")


async def close_finished_meetings() -> None:
    """Boshlanganiga 2 soat bo'lgan yig'ilishlar: 'accepted'/'pending' qolganlar kamera/ro'yxatsiz - so'raymiz."""
    from datetime import timedelta
    async with session() as db:
        ms = (await db.execute(select(Meeting).where(
            Meeting.status == "scheduled", Meeting.starts_at < now() - timedelta(hours=2)))).scalars().all()
        ids = []
        for m in ms:
            m.status = "done"
            for inv in (await db.execute(select(MeetingInvite).where(
                    MeetingInvite.meeting_id == m.id, MeetingInvite.status == "pending"))).scalars():
                inv.status = "absent"
            ids.append(m.id)
    for mid in ids:
        await followup.notify_meeting_absentees(mid)


def build() -> AsyncIOScheduler:
    s = settings()
    sch = AsyncIOScheduler(timezone=s.timezone)
    sch.add_job(followup.run_all, "interval", minutes=1, id="followup", max_instances=1, coalesce=True)
    sch.add_job(vision_events.check_long_absences, "interval", minutes=5, id="absences", max_instances=1)
    sch.add_job(close_finished_meetings, "interval", minutes=10, id="meetings_close", max_instances=1)
    hh, mm = s.daily_summary_time.split(":")
    sch.add_job(daily_summary, "cron", hour=int(hh), minute=int(mm), id="daily_summary")
    sch.add_job(debt_reminders, "cron", day_of_week="mon", hour=10, minute=0, id="debt_reminders")
    return sch
