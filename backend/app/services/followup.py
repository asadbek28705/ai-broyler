"""Nazorat dvigateli: javob bermaganlarni, topshiriqlarni, hisobotlarni, yig'ilishlarni kuzatadi.

Scheduler har daqiqada chaqiradi. Har bosqichda ohang qat'iylashadi,
oxirida bo'lim boshlig'iga eskalatsiya qilinadi.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

from sqlalchemy import select

from app.config import policy, settings
from app.db import now, session
from app.models import (
    Employee, Meeting, MeetingInvite, OutboundMessage, ReportNag, ReportSchedule,
    ReportSubmission, Task,
)
from app.services import escalation
from app.telegram.messenger import clients, mention, send, send_to_employee

log = logging.getLogger("followup")


def _tpl(group: str, level: int, **kw) -> str:
    items = policy().get("followup_templates", {}).get(group) or ["{name}, javob kuting."]
    return items[min(level, len(items) - 1)].format(**kw)


# ------------------------------------------------------------------ o'qildi/javob
async def refresh_group_read_status(om: OutboundMessage) -> None:
    """Guruhdagi xabarni kim o'qiganini tekshiradi (Telegram: <100 a'zoli guruh, 7 kun)."""
    if om.via != "userbot" or clients.userbot is None or om.read_at or not om.tg_message_id:
        return
    if om.tg_chat_id > 0:  # shaxsiy chat - MessageRead hodisasi orqali keladi
        return
    try:
        from telethon.tl.functions.messages import GetMessageReadParticipantsRequest

        async with session() as db:
            emp = await db.get(Employee, om.employee_id) if om.employee_id else None
        if not emp or not emp.tg_user_id:
            return
        peer = await clients.userbot.get_input_entity(om.tg_chat_id)
        res = await clients.userbot(GetMessageReadParticipantsRequest(peer=peer, msg_id=om.tg_message_id))
        readers = {getattr(r, "user_id", r) for r in res}
        if emp.tg_user_id in readers:
            async with session() as db:
                m = await db.get(OutboundMessage, om.id)
                m.read_at = now()
    except Exception as e:  # noqa: BLE001
        log.debug("read participants olinmadi: %s", e)


def _plain(text: str | None) -> str:
    """Telegram HTML belgilarisiz oddiy matn (eskalatsiya matnlari uchun)."""
    import html
    import re
    t = text or ""
    for _ in range(2):
        t = html.unescape(re.sub(r"<[^>]+>", "", t))
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", t)).strip()


async def check_outbound() -> None:
    s = settings()
    async with session() as db:
        pending = (await db.execute(select(OutboundMessage).where(
            OutboundMessage.requires_reply.is_(True), OutboundMessage.resolved.is_(False),
            OutboundMessage.next_check_at <= now()))).scalars().all()

    for om in pending:
        await refresh_group_read_status(om)
        async with session() as db:
            om = await db.get(OutboundMessage, om.id)
            emp = await db.get(Employee, om.employee_id) if om.employee_id else None
            if om.replied_at or om.acked_at:
                om.resolved = True
                continue
            if not emp:
                om.resolved = True
                continue
            level = om.nag_level
            om.nag_level += 1
            om.next_check_at = now() + timedelta(minutes=s.reply_wait_min)
            max_n = s.max_nags_before_escalation

        name = mention(emp)
        if level + 1 >= max_n:
            if emp.is_director or om.kind == "escalation":
                # Rahbar javob bermasa - o'ziga o'zi eskalatsiya qilinmaydi (aks holda zanjir bo'lib ketadi)
                async with session() as db:
                    (await db.get(OutboundMessage, om.id)).resolved = True
                continue
            await escalation.escalate(
                "no_reply",
                f"{max_n} marta eslatildi, javob yo'q. Xabar: \"{_plain(om.text)[:220]}\""
                + (f"\nO'qigan: {om.read_at:%H:%M}" if om.read_at else "\nXabarni o'qimagan."),
                subject_employee_id=emp.id, ref_type="outbound", ref_id=om.id)
            async with session() as db:
                (await db.get(OutboundMessage, om.id)).resolved = True
            continue

        group = "read_no_reply" if om.read_at or om.via != "userbot" else "unread"
        text = _tpl(group, level, name=name)
        await send(om.tg_chat_id, text, employee_id=emp.id, kind="followup",
                   reply_to=om.tg_message_id, ref_type="outbound", ref_id=om.id)


async def mark_replied(tg_chat_id: int, employee_id: int, reply_to_msg_id: int | None) -> list[OutboundMessage]:
    """Xodim yozganda - shu chatdagi javob kutilayotgan xabarlarini yopadi."""
    async with session() as db:
        q = select(OutboundMessage).where(
            OutboundMessage.employee_id == employee_id, OutboundMessage.resolved.is_(False),
            OutboundMessage.requires_reply.is_(True))
        items = (await db.execute(q)).scalars().all()
        closed = []
        for om in items:
            same_chat = om.tg_chat_id == tg_chat_id
            is_reply = reply_to_msg_id and om.tg_message_id == reply_to_msg_id
            if same_chat or is_reply:
                om.replied_at = now()
                om.read_at = om.read_at or now()
                om.resolved = True
                closed.append(om)
        return closed


async def mark_read_private(tg_chat_id: int, max_id: int) -> None:
    async with session() as db:
        items = (await db.execute(select(OutboundMessage).where(
            OutboundMessage.tg_chat_id == tg_chat_id, OutboundMessage.read_at.is_(None),
            OutboundMessage.tg_message_id <= max_id))).scalars().all()
        for om in items:
            om.read_at = now()


# ------------------------------------------------------------------ topshiriqlar
async def check_tasks() -> None:
    s = settings()
    async with session() as db:
        due = (await db.execute(select(Task).where(
            Task.status.in_(["open", "in_progress", "blocked"]), Task.next_checkin_at <= now()))).scalars().all()
    for t in due:
        async with session() as db:
            t = await db.get(Task, t.id)
            emp = await db.get(Employee, t.assignee_id)
            level = t.nag_level
            t.nag_level += 1
            overdue = t.due_at and t.due_at < now()
            # muddat o'tgan bo'lsa tezroq so'raydi
            interval = max(30, t.checkin_interval_min // (2 if overdue else 1))
            t.next_checkin_at = now() + timedelta(minutes=interval)
        if not emp:
            continue
        # javobsizlik check_outbound'da eskalatsiya qilinadi; bu yerda - muddati o'tib ketgan topshiriq
        if overdue and level + 1 >= s.max_nags_before_escalation:
            await escalation.escalate(
                "task_overdue",
                f"Topshiriq #{t.id} \"{t.title}\"" + (f", muddat: {t.due_at:%d.%m %H:%M}" if t.due_at else "")
                + f". {level + 1} marta so'raldi. Oxirgi holat: {t.last_update or 'javob yo`q'}",
                subject_employee_id=emp.id, ref_type="task", ref_id=t.id)
            async with session() as db:
                (await db.get(Task, t.id)).nag_level = 0
            continue
        text = _tpl("task_checkin", min(level, 1), name=mention(emp), task=t.title)
        if overdue:
            text += f"\n⏰ Muddat {t.due_at:%d.%m %H:%M} da tugagan."
        chat = t.tg_chat_id
        if chat:
            await send(chat, text, employee_id=emp.id, kind="followup", ref_type="task", ref_id=t.id,
                       requires_reply=True)
        else:
            await send_to_employee(emp, text, kind="followup", ref_type="task", ref_id=t.id, requires_reply=True)


# ------------------------------------------------------------------ hisobotlar
def _due_today(sch: ReportSchedule, ts: datetime) -> datetime | None:
    if str(ts.isoweekday()) not in sch.weekdays:
        return None
    hh, mm = map(int, sch.due_time.split(":"))
    return ts.replace(hour=hh, minute=mm, second=0, microsecond=0)


async def check_reports() -> None:
    ts = now()
    today = ts.date()
    async with session() as db:
        schedules = (await db.execute(select(ReportSchedule).where(ReportSchedule.active.is_(True)))).scalars().all()
    for sch in schedules:
        due = _due_today(sch, ts)
        if due is None:
            continue
        # 30 daqiqa oldin eslatma, keyin har 30 daqiqada
        if ts < due - timedelta(minutes=30):
            continue
        async with session() as db:
            done = (await db.execute(select(ReportSubmission).where(
                ReportSubmission.schedule_id == sch.id, ReportSubmission.for_date == today))).scalars().first()
            if done:
                continue
            nag = (await db.execute(select(ReportNag).where(
                ReportNag.schedule_id == sch.id, ReportNag.for_date == today))).scalars().first()
            if nag and nag.last_at > ts - timedelta(minutes=30):
                continue
            if not nag:
                nag = ReportNag(schedule_id=sch.id, for_date=today, level=0)
                db.add(nag)
            else:
                nag.level += 1
            nag.last_at = ts
            level = nag.level
            emp = await db.get(Employee, sch.employee_id)
        if not emp:
            continue
        before_due = ts < due
        tpl_level = 0 if before_due else min(level, 2)
        text = _tpl("report_missing", tpl_level, name=mention(emp), report=sch.title, due=sch.due_time)
        if sch.tg_chat_id:
            await send(sch.tg_chat_id, text, employee_id=emp.id, kind="report", ref_type="report_schedule",
                       ref_id=sch.id)
        else:
            await send_to_employee(emp, text, kind="report", ref_type="report_schedule", ref_id=sch.id)
        if not before_due and level >= 2:
            await escalation.escalate(
                "report_missing", f"\"{sch.title}\" ({today:%d.%m}) muddat {sch.due_time}, hali tashlanmadi.",
                subject_employee_id=emp.id, ref_type="report_day", ref_id=sch.id * 100000 + today.toordinal() % 100000)


# ------------------------------------------------------------------ yig'ilishlar
async def check_meetings() -> None:
    ts = now()
    async with session() as db:
        meetings = (await db.execute(select(Meeting).where(
            Meeting.status == "scheduled", Meeting.starts_at > ts - timedelta(hours=2)))).scalars().all()
    for m in meetings:
        mins = (m.starts_at - ts).total_seconds() / 60
        flag = None
        if mins <= 60 and not m.reminded_60 and mins > 15:
            flag = "reminded_60"
        elif mins <= 15 and not m.reminded_15 and mins > -5:
            flag = "reminded_15"
        if flag:
            async with session() as db:
                mm = await db.get(Meeting, m.id)
                setattr(mm, flag, True)
                invs = (await db.execute(select(MeetingInvite).where(
                    MeetingInvite.meeting_id == m.id, MeetingInvite.status.in_(["pending", "accepted"])))).scalars().all()
                emps = [await db.get(Employee, i.employee_id) for i in invs]
            for e in emps:
                if e:
                    await send_to_employee(
                        e, f"🔔 Eslatma: \"{m.title}\" yig'ilishi {m.starts_at:%H:%M} da"
                           + (f", joy: {m.location}" if m.location else "") + f". {int(mins)} daqiqa qoldi.",
                        kind="meeting", ref_type="meeting", ref_id=m.id)


async def notify_meeting_absentees(meeting_id: int) -> None:
    """Yig'ilish yakunlangach kelmaganlardan sababini so'raydi."""
    async with session() as db:
        m = await db.get(Meeting, meeting_id)
        invs = (await db.execute(select(MeetingInvite).where(
            MeetingInvite.meeting_id == meeting_id, MeetingInvite.status == "absent"))).scalars().all()
        emps = [await db.get(Employee, i.employee_id) for i in invs]
    for e in emps:
        if e:
            await send_to_employee(
                e, f"Bugungi \"{m.title}\" yig'ilishiga kelmadingiz. Sababini yozing.",
                kind="meeting", ref_type="meeting", ref_id=meeting_id, requires_reply=True)


async def run_all() -> None:
    for fn in (check_outbound, check_tasks, check_reports, check_meetings, escalation.check_stale_escalations):
        try:
            await fn()
        except Exception:  # noqa: BLE001
            log.exception("%s xato", fn.__name__)
