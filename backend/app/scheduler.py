"""Davriy ishlar: nazorat (har daqiqa), kunlik hisobot, qarz eslatmalari."""
from __future__ import annotations

import functools
import logging

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy import select

from app.config import settings
from app.db import now, session
from app.models import Chat, Meeting, MeetingInvite
from app.brain.roles import activity, current_role
from app.services import accounting, excel, followup, presence, vision_events, warehouse
from app.telegram.messenger import send, send_to_employee

log = logging.getLogger("scheduler")


def as_role(role: str):
    """Scheduler ishini qaysi agent bajarayotganini belgilaydi (imzo + virtual ofis)."""
    def deco(fn):
        @functools.wraps(fn)
        async def wrapper(*a, **kw):
            token = current_role.set(role)
            try:
                return await fn(*a, **kw)
            finally:
                current_role.reset(token)
        return wrapper
    return deco


@as_role("tahlilchi")
async def daily_summary() -> None:
    await activity("working", "kunlik hisobot tayyorlayapti")
    st = await accounting.stats("today")
    text = f"📊 <b>Kunlik hisobot - {now():%d.%m.%Y}</b>\n\n" + accounting.stats_text(st)
    pres = await presence.day_report()
    if pres:
        text += "\n\n🪑 <b>Ish joyida (kamera)</b>\n" + "\n".join(
            f"• {p['name']}: {p['present_pct'] if p['present_pct'] is not None else '-'}% "
            f"(keldi {p['arrived'] or '—'}, yo'q {p['absent_min']} daq, izohsiz {p['unexplained']})" for p in pres)
    low = [x for x in await warehouse.stock_levels() if x["low"]]
    if low:
        text += "\n\n📦 Kam qolgan: " + ", ".join(f"{x['product']} {x['free_kg']:.0f} kg" for x in low)
    xlsx = await excel.export_file("today")
    async with session() as db:
        mgmt = [c.tg_chat_id for c in (await db.execute(select(Chat).where(
            Chat.kind == "management", Chat.enabled.is_(True)))).scalars()]
    from app.services.people import directors
    dirs = await directors()
    for chat_id in mgmt:
        await send(chat_id, text, kind="summary")
        await send(chat_id, "📎 Kunlik Excel hisobot", file=xlsx, kind="summary", sign=False)
    for director in ([] if mgmt else dirs):
        await send_to_employee(director, text, kind="summary")
        await send_to_employee(director, "📎 Kunlik Excel hisobot", file=xlsx, kind="summary", sign=False)
    await activity("idle")


@as_role("buxgalter")
async def debt_reminders() -> None:
    """Haftada bir marta mijoz guruhlariga qarz qoldig'ini eslatadi."""
    for d in await accounting.debtors(min_amount=100_000):
        if d["tg_chat_id"]:
            await send(d["tg_chat_id"],
                       f"Assalomu alaykum! {d['name']}, eslatma: joriy qarzingiz <b>{d['debt_text']}</b>. "
                       f"To'lov qilgach chekni shu guruhga tashlang.", kind="debt")


@as_role("omborchi")
async def orders_and_stock() -> None:
    for chat, text in await warehouse.due_orders_reminder():
        await send(chat, text, kind="order")
    today = now().date()
    for x in await warehouse.stock_levels():
        key = (today, x["product"])
        if x["low"] and key not in _low_stock_sent:
            _low_stock_sent.add(key)
            async with session() as db:
                mgmt = [c.tg_chat_id for c in (await db.execute(select(Chat).where(Chat.kind == "management", Chat.enabled.is_(True)))).scalars()]
            for chat in mgmt:
                await send(chat, f"📦 Omborda {x['product']} kam qoldi: bo'sh {x['free_kg']:.0f} kg "
                                 f"(minimum {x['min_kg']:.0f} kg, band {x['reserved_kg']:.0f} kg).", kind="stock")


_low_stock_sent: set = set()


@as_role("kuzatuvchi")
async def late_arrivals() -> None:
    """Ish boshlangandan 15 daqiqa o'tib stolida ko'rinmaganlardan so'raydi."""
    if now().isoweekday() == 7:
        return
    for e in await presence.not_arrived():
        await send_to_employee(e, f"{e.full_name.split()[0]}, soat {now():%H:%M}, ish joyingizda ko'rinmayapsiz. "
                                  f"Qayerdasiz, qachon kelasiz?", kind="absence", requires_reply=True)
        await activity("tool", f"{e.full_name} ishga kelmadi - so'radi")


@as_role("tahlilchi")
async def weekly_excel() -> None:
    path = await excel.export_file("week")
    from app.services.people import directors
    for director in await directors():
        await send_to_employee(director, "📎 Haftalik Excel hisobot (7 kun)", file=path, kind="summary")


@as_role("nazoratchi")
async def run_followups() -> None:
    await followup.run_all()


@as_role("nazoratchi")
async def onboarding_silence() -> None:
    from app.services import onboarding
    await onboarding.check_silence()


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
    from app.services import quiet
    sch.add_job(quiet.guard(run_followups), "interval", minutes=1, id="followup", max_instances=1, coalesce=True)
    sch.add_job(quiet.guard(onboarding_silence), "interval", minutes=5, id="onboarding_silence", max_instances=1, coalesce=True)
    sch.add_job(quiet.guard(orders_and_stock), "interval", minutes=5, id="orders", max_instances=1, coalesce=True)
    sch.add_job(quiet.flush, "interval", minutes=2, id="quiet_flush", max_instances=1, coalesce=True)
    h0, m0 = map(int, s.work_start.split(":"))
    late = h0 * 60 + m0 + 15
    sch.add_job(late_arrivals, "cron", day_of_week="mon-sat", hour=late // 60, minute=late % 60, id="late")
    sch.add_job(weekly_excel, "cron", day_of_week="mon", hour=9, minute=0, id="weekly_excel")
    sch.add_job(quiet.guard(as_role("kuzatuvchi")(vision_events.check_long_absences)), "interval", minutes=5, id="absences",
                max_instances=1)
    sch.add_job(close_finished_meetings, "interval", minutes=10, id="meetings_close", max_instances=1)
    hh, mm = s.daily_summary_time.split(":")
    sch.add_job(daily_summary, "cron", hour=int(hh), minute=int(mm), id="daily_summary")
    sch.add_job(debt_reminders, "cron", day_of_week="mon", hour=10, minute=0, id="debt_reminders")
    from app.services import groups as _groups
    sch.add_job(_groups.learn_daily, "cron", hour=21, minute=30, id="groups_learn", max_instances=1)
    sch.add_job(_groups.cleanup_old_notes, "cron", hour=3, minute=10, id="groups_notes_cleanup")
    return sch
