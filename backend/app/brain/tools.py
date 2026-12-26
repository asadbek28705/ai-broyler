"""Agent ishlata oladigan asboblar (Claude tool use). Har bir asbob - bazaga yoki Telegramga harakat."""
from __future__ import annotations

from pathlib import Path

import html
import json
import re
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Awaitable, Callable

from sqlalchemy import or_, select

from app.db import now, session
from app.models import (
    AbsenceCase, AgentNote, Chat, Client, Department, Employee, Expense, FlockRecord, Meeting,
    MeetingInvite, ProductMovement, ReportSchedule, ReportSubmission, ShopSale, Task, TaskUpdate,
)
from app.services import accounting, escalation, excuses
from app.telegram.messenger import Button, mention, send, send_to_employee

log = logging.getLogger("tools")


@dataclass
class Ctx:
    """Agent ishlayotgan vaziyat."""
    chat_id: int | None = None
    reply_to: int | None = None
    sender: Employee | None = None
    media_path: str | None = None
    sent: list[str] = field(default_factory=list)
    depth: int = 0  # agentlararo topshiriq chuqurligi
    ai_error: str | None = None
    voice: bool = False   # telefon suhbati: reply matni Telegramga emas, ovozga aytiladi
    raw_sender_id: int | None = None   # ro'yxatda yo'q yozuvchining Telegram ID si
    retry_n: int = 0                   # Claude bilan aloqa uzilganda qayta urinishlar soni


Handler = Callable[[Ctx, dict], Awaitable[Any]]
TOOLS: list[dict] = []
HANDLERS: dict[str, Handler] = {}


def tool(name: str, description: str, properties: dict, required: list[str] | None = None):
    def deco(fn: Handler):
        TOOLS.append({"name": name, "description": description,
                      "input_schema": {"type": "object", "properties": properties,
                                       "required": required or []}})
        HANDLERS[name] = fn
        return fn
    return deco


def _dt(v: str | None) -> datetime | None:
    if not v:
        return None
    return datetime.fromisoformat(v.replace("Z", "")).replace(tzinfo=None)


async def _emp(emp_id: int) -> Employee:
    async with session() as db:
        e = await db.get(Employee, emp_id)
    if not e:
        raise ValueError(f"Xodim #{emp_id} topilmadi")
    return e


# =================================================================== Xabar yuborish
@tool("reply", "Hozirgi chatga javob yozish (kelgan xabarga reply). Matn HTML bo'lishi mumkin (<b>, <i>).",
      {"text": {"type": "string"},
       "require_reply": {"type": "boolean", "description": "Javob kutilsinmi (javob bermasa nazorat qilinadi)"},
       "employee_id": {"type": "integer", "description": "Javob kimdan kutilmoqda (require_reply=true bo'lsa)"}},
      ["text"])
async def t_reply(ctx: Ctx, a: dict):
    if ctx.voice:                       # telefon suhbati - gap ovoz bilan aytiladi
        ctx.sent.append(re.sub(r"<[^>]+>", "", a["text"]))
        return {"ok": True, "spoken": True}
    if ctx.chat_id is None:
        return {"error": "Hozirgi chat yo'q - send_message ishlating"}
    om = await send(ctx.chat_id, a["text"], reply_to=ctx.reply_to, requires_reply=a.get("require_reply", False),
                    employee_id=a.get("employee_id") or (ctx.sender.id if ctx.sender else None), kind="chat")
    if om.via == "failed":
        return {"ok": False, "error": "Xabar YETKAZILMADI (Telegram xatosi). Yetkazildi deb aytmang."}
    ctx.sent.append(a["text"])
    if om.via == "queued":
        return {"ok": True, "queued": True, "note": "Tungi tinch vaqt (00:00-08:00): xabar ertalab 08:00 da yuboriladi."}
    return {"ok": True}


@tool("send_message",
      "Xabar yuborish: xodimga shaxsan (employee_id), guruhga (tg_chat_id) yoki mijoz guruhiga (client_id). "
      "require_reply=true bo'lsa agent javobni kuzatadi: o'qib javob bermasa qayta so'raydi, oxiri rahbarga yetkazadi. "
      "ack_button=true - '✅ Qabul qildim' tugmasi qo'shiladi.",
      {"employee_id": {"type": "integer"}, "tg_chat_id": {"type": "integer"}, "client_id": {"type": "integer"},
       "text": {"type": "string"}, "require_reply": {"type": "boolean"}, "ack_button": {"type": "boolean"},
       "mention_employee_ids": {"type": "array", "items": {"type": "integer"},
                                "description": "Guruh xabarida belgilanadigan xodimlar"}},
      ["text"])
async def t_send(ctx: Ctx, a: dict):
    text = a["text"]
    buttons = [[Button("✅ Qabul qildim", "ack")]] if a.get("ack_button") else None
    if a.get("mention_employee_ids"):
        async with session() as db:
            ems = [await db.get(Employee, i) for i in a["mention_employee_ids"]]
        text = " ".join(mention(e) for e in ems if e) + "\n" + text
    if a.get("employee_id") and not a.get("tg_chat_id") and not a.get("client_id"):
        emp = await _emp(a["employee_id"])
        om = await send_to_employee(emp, text, requires_reply=a.get("require_reply", False), kind="agent",
                                    buttons=buttons)
        if not om or om.via == "failed":
            return {"ok": False, "error": f"{emp.full_name}ga xabar YETKAZILMADI. Yetkazildi deb aytmang."}
        ctx.sent.append(text)
        if om.via == "queued":
            return {"ok": True, "queued": True, "note": "Tungi tinch vaqt (00:00-08:00): xabar ertalab 08:00 da yuboriladi."}
        return {"ok": True, "outbound_id": om.id}
    chat_id = a.get("tg_chat_id")
    if a.get("client_id"):
        async with session() as db:
            c = await db.get(Client, a["client_id"])
        if not c or not c.tg_chat_id:
            return {"error": "Mijozning Telegram guruhi kiritilmagan"}
        chat_id = c.tg_chat_id
    if not chat_id:
        return {"error": "employee_id, tg_chat_id yoki client_id kerak"}
    om = await send(chat_id, text, requires_reply=a.get("require_reply", False), employee_id=a.get("employee_id"),
                    kind="agent", buttons=buttons)
    if om.via == "failed":
        return {"ok": False, "error": "Xabar YETKAZILMADI (bunday guruh yo'q yoki agent a'zo emas). "
                                      "Yetkazildi deb aytmang, boshliqqa rostini ayting."}
    ctx.sent.append(text)
    if om.via == "queued":
        return {"ok": True, "queued": True, "note": "Tungi tinch vaqt (00:00-08:00): xabar ertalab 08:00 da yuboriladi."}
    return {"ok": True, "outbound_id": om.id}


# =================================================================== Ma'lumot qidirish
@tool("find_employee", "Xodimni ism, lavozim yoki bo'lim bo'yicha qidirish.", {"query": {"type": "string"}}, ["query"])
async def t_find_emp(ctx: Ctx, a: dict):
    q = f"%{a['query']}%"
    async with session() as db:
        rows = (await db.execute(select(Employee, Department).outerjoin(
            Department, Employee.department_id == Department.id).where(
            or_(Employee.full_name.ilike(q), Employee.position.ilike(q), Department.name.ilike(q),
                Employee.tg_username.ilike(q)), Employee.active.is_(True)).limit(15))).all()
        if not rows:   # kirill/lotin, x/h, o'/u farqlari bilan yozilgan ism
            from app.services.people import _norm_words
            qw = _norm_words(a["query"])
            if qw:
                allr = (await db.execute(select(Employee, Department).outerjoin(
                    Department, Employee.department_id == Department.id).where(Employee.active.is_(True)))).all()
                rows = [(e, d) for e, d in allr
                        if any(w.startswith(x[:5]) or x.startswith(w[:5]) for x in qw for w in _norm_words(e.full_name))][:15]
        need = [e for e, _ in rows if not e.phone]
        texts = None
        if need:   # kartochkada yo'q bo'lsa - agent o'rgangan matnlardan (bo'lim profili, tanishuv) qidiriladi
            from app.services.people import knowledge_texts, phone_from_texts
            texts = await knowledge_texts(db)
            for e in need:
                p = phone_from_texts(e.full_name, texts)
                if p:
                    (await db.get(Employee, e.id)).phone = p
                    e.phone = p
    return [{"id": e.id, "name": e.full_name, "position": e.position, "department": d.name if d else None,
             "is_head": e.is_head, "phone": e.phone, "telegram": bool(e.tg_user_id), "username": e.tg_username}
            for e, d in rows]


@tool("update_employee", "Xodim kartochkasini yangilash: telefon raqami va/yoki lavozimi (aytilgan yoki topilgan bo'lsa).",
      {"employee_id": {"type": "integer"}, "phone": {"type": "string"}, "position": {"type": "string"}}, ["employee_id"])
async def t_update_employee(ctx: Ctx, a: dict):
    from app.services.people import norm_phone
    async with session() as db:
        e = await db.get(Employee, a["employee_id"])
        if not e:
            return {"error": "topilmadi"}
        if a.get("phone"):
            p = norm_phone(a["phone"])
            if not p:
                return {"error": "Telefon raqami noto'g'ri (masalan +998901234567)"}
            e.phone = p
        if a.get("position"):
            e.position = a["position"][:120]
        return {"ok": True, "phone": e.phone, "position": e.position}


@tool("list_departments", "Bo'limlar va ularning boshliqlari ro'yxati.", {})
async def t_departments(ctx: Ctx, a: dict):
    async with session() as db:
        deps = (await db.execute(select(Department))).scalars().all()
        out = []
        for d in deps:
            head = await db.get(Employee, d.head_id) if d.head_id else None
            head = head if head and head.active else None
            members = (await db.execute(select(Employee).where(Employee.department_id == d.id,
                                                              Employee.active.is_(True)))).scalars().all()
            if not head and not members:
                continue          # bo'sh / eski sinov bo'limi
            out.append({"id": d.id, "name": d.name, "head": head.full_name if head else None,
                        "head_id": d.head_id, "group_chat_id": d.group_chat_id,
                        "members": [{"id": m.id, "name": m.full_name} for m in members]})
    return out


# =================================================================== Topshiriqlar
@tool("create_task",
      "Xodimga topshiriq berish. Agent xodimga yuboradi va checkin_minutes oralig'ida 'nima bo'ldi?' deb so'rab turadi.",
      {"assignee_id": {"type": "integer"}, "title": {"type": "string"}, "description": {"type": "string"},
       "due_at": {"type": "string", "description": "ISO sana-vaqt, masalan 2026-12-15T17:00"},
       "checkin_minutes": {"type": "integer", "description": "Necha daqiqada bir holat so'ralsin (standart 240)"},
       "post_in_current_chat": {"type": "boolean"}},
      ["assignee_id", "title"])
async def t_create_task(ctx: Ctx, a: dict):
    emp = await _emp(a["assignee_id"])
    interval = a.get("checkin_minutes") or 240
    chat = ctx.chat_id if a.get("post_in_current_chat") and ctx.chat_id and ctx.chat_id < 0 else None
    async with session() as db:
        t = Task(title=a["title"], description=a.get("description"), assignee_id=emp.id,
                 created_by_id=ctx.sender.id if ctx.sender else None, tg_chat_id=chat,
                 due_at=_dt(a.get("due_at")), checkin_interval_min=interval,
                 next_checkin_at=now() + timedelta(minutes=interval))
        db.add(t)
        await db.flush()
        tid = t.id
    text = (f"📌 <b>Yangi topshiriq #{tid}</b>\n{html.escape(a['title'])}"
            + (f"\n{html.escape(a['description'])}" if a.get("description") else "")
            + (f"\n⏰ Muddat: {_dt(a['due_at']):%d.%m.%Y %H:%M}" if a.get("due_at") else "")
            + "\n\nQabul qilganingizni yozing.")
    buttons = [[Button("✅ Qabul qildim", f"task:{tid}:ack"), Button("✔️ Bajarildi", f"task:{tid}:done")]]
    if chat:
        await send(chat, f"{mention(emp)}\n{text}", employee_id=emp.id, kind="task", ref_type="task", ref_id=tid,
                   requires_reply=True, buttons=buttons)
    else:
        await send_to_employee(emp, text, kind="task", ref_type="task", ref_id=tid, requires_reply=True,
                               buttons=buttons)
    return {"task_id": tid, "assignee": emp.full_name}


@tool("update_task", "Topshiriq holatini yangilash (xodim hisobot berganda yoki bajarganda).",
      {"task_id": {"type": "integer"},
       "status": {"type": "string", "enum": ["open", "in_progress", "blocked", "done", "cancelled"]},
       "note": {"type": "string", "description": "Xodim aytgan holat"},
       "new_due_at": {"type": "string"}},
      ["task_id"])
async def t_update_task(ctx: Ctx, a: dict):
    async with session() as db:
        t = await db.get(Task, a["task_id"])
        if not t:
            return {"error": "topilmadi"}
        if a.get("status"):
            t.status = a["status"]
            if a["status"] in ("done", "cancelled"):
                t.closed_at = now()
                t.next_checkin_at = None
        if a.get("note"):
            t.last_update = a["note"]
            db.add(TaskUpdate(task_id=t.id, author_id=ctx.sender.id if ctx.sender else None, text=a["note"]))
        if a.get("status") == "done" and "hisobot" in (t.title or "").lower():
            from app.services import report_notify
            report_notify.queue(t.assignee_id, title=t.title, check=a.get("note"), kind="topshiriq")
        if a.get("new_due_at"):
            t.due_at = _dt(a["new_due_at"])
        if t.status not in ("done", "cancelled"):
            t.nag_level = 0
            t.next_checkin_at = now() + timedelta(minutes=t.checkin_interval_min)
        return {"task_id": t.id, "status": t.status}


@tool("list_tasks", "Topshiriqlar ro'yxati (filtrlash mumkin).",
      {"assignee_id": {"type": "integer"}, "status": {"type": "string"}, "only_overdue": {"type": "boolean"}})
async def t_list_tasks(ctx: Ctx, a: dict):
    async with session() as db:
        q = select(Task, Employee).join(Employee, Task.assignee_id == Employee.id)
        if a.get("assignee_id"):
            q = q.where(Task.assignee_id == a["assignee_id"])
        if a.get("status"):
            q = q.where(Task.status == a["status"])
        else:
            q = q.where(Task.status.in_(["open", "in_progress", "blocked"]))
        if a.get("only_overdue"):
            q = q.where(Task.due_at < now())
        rows = (await db.execute(q.limit(50))).all()
    return [{"id": t.id, "title": t.title, "assignee": e.full_name, "assignee_id": e.id, "status": t.status,
             "due_at": t.due_at.isoformat() if t.due_at else None, "last_update": t.last_update} for t, e in rows]


# =================================================================== Uzrlar va yo'qlik
@tool("register_excuse",
      "Xodim kela olmasligi/bajara olmasligi sababini qayd etish. Siz FAQAT toifani aniqlaysiz - qabul qilish "
      "yoki rad etish qoidaga ko'ra avtomatik hal bo'ladi va natijada ko'rsatma qaytadi.",
      {"employee_id": {"type": "integer"},
       "category": {"type": "string", "enum": excuses.ALL_CATEGORIES},
       "text": {"type": "string", "description": "Xodim aytgan sabab"},
       "ref_type": {"type": "string", "enum": ["meeting", "task", "report", "absence", "work_day"]},
       "ref_id": {"type": "integer"}},
      ["employee_id", "category", "text"])
async def t_excuse(ctx: Ctx, a: dict):
    return await excuses.register(a["employee_id"], a["category"], a["text"], a.get("ref_type"), a.get("ref_id"))


@tool("explain_absence",
      "Xodim ish joyidan ketish sababini aytdi (masalan 'bankka ketyapman, 1 soatda qaytaman'). "
      "Kamera yo'qlikni ko'rganda qayta so'ramaydi. Oldindan aytilgan bo'lsa ham shu bilan yoziladi.",
      {"employee_id": {"type": "integer"}, "reason": {"type": "string"},
       "category": {"type": "string", "enum": excuses.ALL_CATEGORIES},
       "expected_back_minutes": {"type": "integer"}},
      ["employee_id", "reason", "category"])
async def t_absence(ctx: Ctx, a: dict):
    accepted = excuses.is_accepted(a["category"])
    async with session() as db:
        case = (await db.execute(select(AbsenceCase).where(
            AbsenceCase.employee_id == a["employee_id"], AbsenceCase.ended_at.is_(None)))).scalars().first()
        if not case:
            case = AbsenceCase(employee_id=a["employee_id"], started_at=now(), asked=True)
            db.add(case)
        case.declared_reason = a["reason"] + (f" (~{a['expected_back_minutes']} daq)"
                                              if a.get("expected_back_minutes") else "")
        case.accepted = accepted
    return {"accepted": accepted,
            "instruction": "Qabul qilindi, qaytgach xabar bersin." if accepted else
            "Sabab uzrli emas: ish joyiga qaytishini so'rang; bo'lim boshlig'iga escalate qiling."}


# =================================================================== Eskalatsiya
@tool("escalate",
      "Muammoni bo'lim boshlig'iga (yoki direktorga) yetkazish va undan 'nima qilay?' deb so'rash. "
      "Xodim qat'iy rad etsa, uzrsiz kelmasa, shubhali holat, katta qarz va h.k.",
      {"kind": {"type": "string", "enum": list(escalation.KIND_TITLES)},
       "summary": {"type": "string"}, "employee_id": {"type": "integer"}, "department_id": {"type": "integer"},
       "question": {"type": "string", "description": "Rahbarga beriladigan aniq savol"}},
      ["kind", "summary"])
async def t_escalate(ctx: Ctx, a: dict):
    esc = await escalation.escalate(a["kind"], a["summary"], subject_employee_id=a.get("employee_id"),
                                    department_id=a.get("department_id"), question=a.get("question"),
                                    ref_type="manual", ref_id=None)
    return {"escalation_id": esc.id, "head_id": esc.head_id}


@tool("record_head_decision",
      "Rahbar eskalatsiya bo'yicha qaror aytdi - qayd etish. Keyin qarorni bajaring (xodimga yetkazing, "
      "yig'ilish chaqiring va h.k.).",
      {"escalation_id": {"type": "integer"}, "decision": {"type": "string"}}, ["escalation_id", "decision"])
async def t_decision(ctx: Ctx, a: dict):
    esc = await escalation.record_decision(a["escalation_id"], a["decision"])
    if not esc:
        return {"error": "topilmadi"}
    return {"ok": True, "subject_employee_id": esc.subject_employee_id, "kind": esc.kind, "summary": esc.summary}


# =================================================================== Yig'ilishlar
@tool("schedule_meeting",
      "Yig'ilish belgilash va qatnashchilarga taklif yuborish (har biridan tasdiq so'raladi, 60 va 15 daqiqa "
      "oldin eslatiladi, kelmaganlardan sabab so'raladi).",
      {"title": {"type": "string"}, "agenda": {"type": "string"}, "starts_at": {"type": "string"},
       "location": {"type": "string"}, "attendee_ids": {"type": "array", "items": {"type": "integer"}},
       "department_id": {"type": "integer", "description": "Butun bo'limni chaqirish uchun"}},
      ["title", "starts_at"])
async def t_meeting(ctx: Ctx, a: dict):
    ids = set(a.get("attendee_ids") or [])
    async with session() as db:
        if a.get("department_id"):
            ids |= {e.id for e in (await db.execute(select(Employee).where(
                Employee.department_id == a["department_id"], Employee.active.is_(True)))).scalars()}
            dep = await db.get(Department, a["department_id"])
            if dep and dep.head_id:
                ids.add(dep.head_id)
        m = Meeting(title=a["title"], agenda=a.get("agenda"), starts_at=_dt(a["starts_at"]),
                    location=a.get("location"), department_id=a.get("department_id"),
                    organizer_id=ctx.sender.id if ctx.sender else None)
        db.add(m)
        await db.flush()
        invites = []
        for i in ids:
            inv = MeetingInvite(meeting_id=m.id, employee_id=i)
            db.add(inv)
            await db.flush()
            invites.append((inv.id, i))
        mid, starts = m.id, m.starts_at
    for inv_id, emp_id in invites:
        emp = await _emp(emp_id)
        text = (f"📅 <b>Yig'ilish</b>: {html.escape(a['title'])}\n🕐 {starts:%d.%m.%Y %H:%M}"
                + (f"\n📍 {html.escape(a['location'])}" if a.get("location") else "")
                + (f"\n📝 {html.escape(a['agenda'])}" if a.get("agenda") else "")
                + "\n\nKelishingiz shart. Tasdiqlang.")
        await send_to_employee(emp, text, kind="meeting", ref_type="meeting", ref_id=mid, requires_reply=True,
                               buttons=[[Button("✅ Kelaman", f"meet:{inv_id}:yes"),
                                         Button("❌ Kela olmayman", f"meet:{inv_id}:no")]])
    return {"meeting_id": mid, "invited": len(invites)}


@tool("meeting_response", "Xodimning yig'ilishga javobini qayd etish (kelaman / keldi / kelmadi).",
      {"meeting_id": {"type": "integer"}, "employee_id": {"type": "integer"},
       "status": {"type": "string", "enum": ["accepted", "attended", "absent"]}},
      ["meeting_id", "employee_id", "status"])
async def t_meet_resp(ctx: Ctx, a: dict):
    async with session() as db:
        inv = (await db.execute(select(MeetingInvite).where(
            MeetingInvite.meeting_id == a["meeting_id"], MeetingInvite.employee_id == a["employee_id"]))).scalars().first()
        if not inv:
            return {"error": "taklif topilmadi"}
        inv.status = a["status"]
    return {"ok": True}


@tool("list_meetings", "Yaqin yig'ilishlar va kim tasdiqlagani.", {})
async def t_list_meetings(ctx: Ctx, a: dict):
    async with session() as db:
        ms = (await db.execute(select(Meeting).where(Meeting.starts_at > now() - timedelta(days=1),
                                                     Meeting.status == "scheduled"))).scalars().all()
        out = []
        for m in ms:
            invs = (await db.execute(select(MeetingInvite, Employee).join(
                Employee, MeetingInvite.employee_id == Employee.id).where(MeetingInvite.meeting_id == m.id))).all()
            out.append({"id": m.id, "title": m.title, "starts_at": m.starts_at.isoformat(),
                        "invites": [{"employee_id": e.id, "name": e.full_name, "status": i.status} for i, e in invs]})
    return out


# =================================================================== Hisobotlar
@tool("save_report_data",
      "Xodim tashlagan hisobot RASMI yoki jadvalidagi BARCHA ma'lumotni bazaga saqlash. Har bir hisobot rasmi uchun "
      "alohida chaqiring. Rasmdagi har bir qatorni, har bir ustunni o'zgartirmasdan, yaxlitlamasdan, tushirib "
      "qoldirmasdan yozing (sonlar - raqam ko'rinishida, masalan 52870650). Jami qatorlarni totals ga yozing. "
      "Hisob-kitobni (kg x narx = summa, ustunlar yig'indisi) tekshirib, natijasini check_note ga yozing.",
      {"kind": {"type": "string", "enum": ["chakana_savdo", "magazin_berilgan", "ulgurji_savdo", "qarzdorlik",
                                           "kirim_pullar", "omborga_kirim", "ishlab_chiqarish", "xarajat", "boshqa"]},
       "for_date": {"type": "string", "description": "Hisobot sanasi YYYY-MM-DD (rasmda yozilgani)"},
       "title": {"type": "string", "description": "Rasmdagi sarlavha aynan"},
       "columns": {"type": "array", "items": {"type": "string"}, "description": "Ustun nomlari, chapdan o'ngga"},
       "rows": {"type": "array", "items": {"type": "array"}, "description": "Har bir qator: ustunlar tartibida qiymatlar"},
       "totals": {"type": "object", "description": "Jami/yakuniy qiymatlar: {\"Jami kg\": 2310.3, ...}"},
       "check_note": {"type": "string", "description": "Tekshiruv: to'g'ri yoki qaysi qatorda farq bor"},
       "employee_id": {"type": "integer", "description": "Hisobotni tashlagan xodim"}},
      ["kind", "for_date", "title", "columns", "rows"])
async def t_save_report_data(ctx: Ctx, a: dict):
    import json
    import shutil
    from datetime import date as _date

    from app.config import ROOT
    from app.models import ReportData
    try:
        d = _date.fromisoformat(str(a["for_date"])[:10])
    except ValueError:
        return {"error": "for_date YYYY-MM-DD bo'lishi kerak"}
    rows = a.get("rows") or []
    if not rows:
        return {"error": "rows bo'sh - rasmdagi barcha qatorlarni yozing"}
    media = None
    if ctx.media_path:
        try:  # rasmni doimiy joyga ko'chiramiz (zaxiraga ham tushadi)
            dst = ROOT / "data" / "reports" / f"{d.isoformat()}"
            dst.mkdir(parents=True, exist_ok=True)
            src = Path(ctx.media_path)
            target = dst / src.name
            if not target.exists():
                shutil.copy2(src, target)
            media = str(target)
        except Exception:  # noqa: BLE001
            media = ctx.media_path
    emp_id = a.get("employee_id") or (ctx.sender.id if ctx.sender else None)
    dep_id = None
    if emp_id:
        e = await _emp(emp_id)
        dep_id = e.department_id
    async with session() as db:
        # bitta hisobotning takror yoki tuzatilgan nusxasi (guruhga ham, lichkaga ham tashlangan) - oxirgisi qoladi
        olds = (await db.execute(select(ReportData).where(ReportData.for_date == d, or_(
            (ReportData.tg_chat_id == ctx.chat_id) & (ReportData.tg_message_id == ctx.reply_to),
            (ReportData.title == a["title"][:300]) & (ReportData.employee_id == emp_id))))).scalars().all()
        for old in olds:
            await db.delete(old)
        r = ReportData(for_date=d, kind=a["kind"], title=a["title"][:300], employee_id=emp_id, department_id=dep_id,
                       tg_chat_id=ctx.chat_id, tg_message_id=ctx.reply_to,
                       columns=json.dumps(a.get("columns") or [], ensure_ascii=False),
                       rows=json.dumps(rows, ensure_ascii=False),
                       totals=json.dumps(a.get("totals") or {}, ensure_ascii=False) if a.get("totals") else None,
                       check_note=a.get("check_note"), media_path=media)
        db.add(r)
        await db.flush()
        rid = r.id
    from app.services import report_notify
    report_notify.queue(emp_id, title=a["title"], totals=a.get("totals"), check=a.get("check_note"), kind=a["kind"],
                        columns=a.get("columns"))
    return {"ok": True, "report_data_id": rid, "rows_saved": len(rows),
            "note": "Rahbarlarga (Asadbek aka, Xurshid aka, Rashid aka) shaxsiy chatda jamlangan xulosa avtomatik boradi - "
                    "ularga alohida yozmang."}


@tool("get_report_data",
      "Saqlangan hisobot ma'lumotlarini o'qish (rasmdan o'qilgan jadvallar): sana bo'yicha, ixtiyoriy tur bo'yicha. "
      "Savdo, magazin, ulgurji, qarzdorlik, kirim pullar haqidagi savollarga aniq raqam bilan javob berish uchun.",
      {"for_date": {"type": "string", "description": "YYYY-MM-DD, bo'lmasa bugun"},
       "kind": {"type": "string", "description": "chakana_savdo, magazin_berilgan, ulgurji_savdo, qarzdorlik, kirim_pullar..."},
       "with_rows": {"type": "boolean", "description": "Har bir qatorni ham qaytarish (mijoz yoki mahsulot bo'yicha savolda)"}})
async def t_get_report_data(ctx: Ctx, a: dict):
    import json
    from datetime import date as _date

    from app.models import ReportData
    try:
        d = _date.fromisoformat(a["for_date"][:10]) if a.get("for_date") else now().date()
    except ValueError:
        return {"error": "for_date YYYY-MM-DD"}
    async with session() as db:
        q = select(ReportData).where(ReportData.for_date == d)
        if a.get("kind"):
            q = q.where(ReportData.kind == a["kind"])
        items = (await db.execute(q.order_by(ReportData.id))).scalars().all()
    if not items:
        return {"for_date": d.isoformat(), "reports": [], "note": "Bu kunda saqlangan hisobot yo'q"}
    return {"for_date": d.isoformat(), "reports": [{
        "kind": r.kind, "title": r.title, "totals": json.loads(r.totals) if r.totals else {},
        "check": r.check_note, **({"columns": json.loads(r.columns), "rows": json.loads(r.rows)} if a.get("with_rows") else {}),
    } for r in items]}


@tool("submit_report", "Xodim tashlagan hisobotni qabul qilib qayd etish (rejali hisobot uchun).",
      {"schedule_id": {"type": "integer"}, "employee_id": {"type": "integer"}, "summary": {"type": "string"}},
      ["schedule_id", "employee_id"])
async def t_submit_report(ctx: Ctx, a: dict):
    async with session() as db:
        db.add(ReportSubmission(schedule_id=a["schedule_id"], employee_id=a["employee_id"], for_date=now().date(),
                                text=a.get("summary"), media_path=ctx.media_path))
        sch = await db.get(ReportSchedule, a["schedule_id"])
    if not ctx.media_path:   # rasmli hisobot save_report_data orqali alohida boradi
        from app.services import report_notify
        report_notify.queue(a["employee_id"], title=sch.title if sch else "Hisobot", check=a.get("summary"), kind="matn")
    return {"ok": True}


@tool("list_report_schedules", "Kim qaysi hisobotni qachon tashlashi kerakligi va bugun tashlanganmi.",
      {"employee_id": {"type": "integer"}})
async def t_list_reports(ctx: Ctx, a: dict):
    async with session() as db:
        q = select(ReportSchedule).where(ReportSchedule.active.is_(True))
        if a.get("employee_id"):
            q = q.where(ReportSchedule.employee_id == a["employee_id"])
        out = []
        for s in (await db.execute(q)).scalars().all():
            done = (await db.execute(select(ReportSubmission).where(
                ReportSubmission.schedule_id == s.id, ReportSubmission.for_date == now().date()))).scalars().first()
            out.append({"schedule_id": s.id, "title": s.title, "employee_id": s.employee_id, "due": s.due_time,
                        "submitted_today": bool(done)})
    return out


# =================================================================== Buxgalteriya
@tool("find_client", "Mijozni nomi yoki telefoni bo'yicha qidirish.", {"query": {"type": "string"}}, ["query"])
async def t_find_client(ctx: Ctx, a: dict):
    res = await accounting.find_client(a["query"])
    return [{"id": c.id, "name": c.name, "phone": c.phone, "tg_chat_id": c.tg_chat_id,
             "debt": await accounting.balance(c.id)} for c in res]


@tool("create_client", "Yangi mijoz qo'shish.",
      {"name": {"type": "string"}, "phone": {"type": "string"}, "tg_chat_id": {"type": "integer"},
       "credit_limit": {"type": "number"}}, ["name"])
async def t_create_client(ctx: Ctx, a: dict):
    async with session() as db:
        c = Client(name=a["name"], phone=a.get("phone"), tg_chat_id=a.get("tg_chat_id") or (
            ctx.chat_id if ctx.chat_id and ctx.chat_id < 0 else None), credit_limit=a.get("credit_limit") or 0)
        db.add(c)
        await db.flush()
        if c.tg_chat_id:
            chat = (await db.execute(select(Chat).where(Chat.tg_chat_id == c.tg_chat_id))).scalars().first()
            if chat:
                chat.kind, chat.client_id = "client", c.id
        return {"client_id": c.id}


@tool("record_credit_sale", "Mijozga qarzga mahsulot berildi (qarz oshadi).",
      {"client_id": {"type": "integer"}, "amount": {"type": "number"}, "product": {"type": "string"},
       "weight_kg": {"type": "number"}, "note": {"type": "string"},
       "notify_client": {"type": "boolean", "description": "Mijoz guruhiga yangi qarz haqida yozilsinmi"}},
      ["client_id", "amount"])
async def t_credit(ctx: Ctx, a: dict):
    r = await accounting.add_entry(a["client_id"], "sale", a["amount"], product=a.get("product"),
                                   weight_kg=a.get("weight_kg"), note=a.get("note"),
                                   created_by_id=ctx.sender.id if ctx.sender else None)
    if a.get("notify_client"):
        async with session() as db:
            c = await db.get(Client, a["client_id"])
        if c and c.tg_chat_id:
            await send(c.tg_chat_id, f"📦 {html.escape(c.name)}: {accounting.fmt_sum(a['amount'])} lik mahsulot "
                                     f"qarzga berildi.\n💰 Umumiy qarz: <b>{r['balance_after_text']}</b>")
    return r


@tool("record_payment",
      "Mijoz to'lov qildi (chek/o'tkazma). Qarz kamayadi. notify_client=true bo'lsa mijoz guruhiga "
      "'X to'landi, Y qarz qoldi' deb yoziladi. Chek rasmidagi summani diqqat bilan o'qing.",
      {"client_id": {"type": "integer"}, "amount": {"type": "number"}, "note": {"type": "string"},
       "receipt": {"type": "object", "description": "Chekdan o'qilgan ma'lumot: sana, summa, to'lovchi, bank, raqam"},
       "notify_client": {"type": "boolean"}},
      ["client_id", "amount"])
async def t_payment(ctx: Ctx, a: dict):
    r = await accounting.add_entry(a["client_id"], "payment", a["amount"], note=a.get("note"),
                                   receipt_path=ctx.media_path,
                                   receipt_data=json.dumps(a.get("receipt"), ensure_ascii=False) if a.get("receipt") else None,
                                   created_by_id=ctx.sender.id if ctx.sender else None)
    async with session() as db:
        c = await db.get(Client, a["client_id"])
    msg = accounting.debt_message(html.escape(c.name), a["amount"], r["balance_after"])
    r["client_message"] = msg
    if a.get("notify_client", True) and c.tg_chat_id and c.tg_chat_id != ctx.chat_id:
        await send(c.tg_chat_id, msg)
        r["client_notified"] = True
    return r


@tool("client_balance", "Mijozning joriy qarzi va oxirgi harakatlari.", {"client_id": {"type": "integer"}}, ["client_id"])
async def t_balance(ctx: Ctx, a: dict):
    from app.models import LedgerEntry
    async with session() as db:
        rows = (await db.execute(select(LedgerEntry).where(LedgerEntry.client_id == a["client_id"]).order_by(
            LedgerEntry.created_at.desc()).limit(10))).scalars().all()
    b = await accounting.balance(a["client_id"])
    return {"debt": b, "debt_text": accounting.fmt_sum(b),
            "recent": [{"kind": r.kind, "amount": r.amount, "at": r.created_at.isoformat(), "note": r.note} for r in rows]}


@tool("list_debtors", "Barcha qarzdor mijozlar.", {"min_amount": {"type": "number"}})
async def t_debtors(ctx: Ctx, a: dict):
    return await accounting.debtors(a.get("min_amount") or 1)


@tool("record_expense", "Xarajatni qayd etish (yem, dori, elektr, gaz, maosh, transport, ta'mir...).",
      {"category": {"type": "string"}, "amount": {"type": "number"}, "note": {"type": "string"}},
      ["category", "amount"])
async def t_expense(ctx: Ctx, a: dict):
    async with session() as db:
        e = Expense(category=a["category"], amount=a["amount"], note=a.get("note"), receipt_path=ctx.media_path,
                    created_by_id=ctx.sender.id if ctx.sender else None)
        db.add(e)
        await db.flush()
        return {"expense_id": e.id}


# =================================================================== Ishlab chiqarish
@tool("record_production",
      "Go'sht harakatini yozish: produced - so'yilib hosil bo'ldi, out - chiqib ketdi (sotuv/jo'natma), "
      "in - kirim, waste - brak/chiqindi. Og'irlik kg da (1 tonna = 1000 kg).",
      {"kind": {"type": "string", "enum": ["produced", "out", "in", "waste"]}, "weight_kg": {"type": "number"},
       "product": {"type": "string"}, "units": {"type": "integer"}, "vehicle": {"type": "string"},
       "document_no": {"type": "string"}, "client_id": {"type": "integer"}},
      ["kind", "weight_kg"])
async def t_production(ctx: Ctx, a: dict):
    async with session() as db:
        pm = ProductMovement(kind=a["kind"], weight_kg=a["weight_kg"], product=a.get("product") or "tovuq go'shti",
                             units=a.get("units"), vehicle=a.get("vehicle"), document_no=a.get("document_no"),
                             client_id=a.get("client_id"), source="manual",
                             created_by_id=ctx.sender.id if ctx.sender else None)
        db.add(pm)
        await db.flush()
        return {"movement_id": pm.id}


@tool("record_shop_sale", "Do'kon savdosini yozish.",
      {"product": {"type": "string"}, "amount": {"type": "number"}, "weight_kg": {"type": "number"},
       "payment": {"type": "string", "enum": ["naqd", "karta", "qarz"]}, "client_id": {"type": "integer"}},
      ["product", "amount"])
async def t_shop_sale(ctx: Ctx, a: dict):
    async with session() as db:
        s = ShopSale(product=a["product"], amount=a["amount"], weight_kg=a.get("weight_kg"),
                     payment=a.get("payment") or "naqd", client_id=a.get("client_id"),
                     created_by_id=ctx.sender.id if ctx.sender else None)
        db.add(s)
        await db.flush()
        sid = s.id
    if a.get("payment") == "qarz" and a.get("client_id"):
        await accounting.add_entry(a["client_id"], "sale", a["amount"], product=a["product"],
                                   weight_kg=a.get("weight_kg"))
    return {"sale_id": sid}


@tool("record_flock", "Ferma (sex/korpus) kunlik ko'rsatkichlari: o'lim, yem, o'rtacha vazn, tirik bosh.",
      {"house": {"type": "string"}, "mortality": {"type": "integer"}, "feed_kg": {"type": "number"},
       "avg_weight_g": {"type": "number"}, "alive": {"type": "integer"}, "note": {"type": "string"}},
      ["house"])
async def t_flock(ctx: Ctx, a: dict):
    async with session() as db:
        db.add(FlockRecord(day=now().date(), house=a["house"], mortality=a.get("mortality") or 0,
                           feed_kg=a.get("feed_kg"), avg_weight_g=a.get("avg_weight_g"), alive=a.get("alive"),
                           note=a.get("note")))
    return {"ok": True}


@tool("get_stats",
      "Korxona statistikasi: hosil bo'lgan va chiqib ketgan go'sht (tonna), do'konga kirgan mijozlar, savdo, "
      "to'lovlar, qarzlar, xarajatlar, kamera ogohlantirishlari, o'lim.",
      {"period": {"type": "string", "enum": ["today", "yesterday", "week", "month"]}})
async def t_stats(ctx: Ctx, a: dict):
    return await accounting.stats(a.get("period") or "today")


@tool("camera_events", "Kamera hodisalari (shubhali holatlar, yo'qliklar) ro'yxati.",
      {"hours": {"type": "integer"}, "only_alerts": {"type": "boolean"}, "employee_id": {"type": "integer"}})
async def t_cam(ctx: Ctx, a: dict):
    from app.models import CameraEvent
    async with session() as db:
        q = select(CameraEvent).where(CameraEvent.ts > now() - timedelta(hours=a.get("hours") or 24))
        if a.get("only_alerts"):
            q = q.where(CameraEvent.severity == "alert")
        if a.get("employee_id"):
            q = q.where(CameraEvent.employee_id == a["employee_id"])
        evs = (await db.execute(q.order_by(CameraEvent.ts.desc()).limit(50))).scalars().all()
        abs_q = select(AbsenceCase).where(AbsenceCase.started_at > now() - timedelta(hours=a.get("hours") or 24))
        if a.get("employee_id"):
            abs_q = abs_q.where(AbsenceCase.employee_id == a["employee_id"])
        cases = (await db.execute(abs_q)).scalars().all()
    return {"events": [{"ts": e.ts.isoformat(), "camera": e.camera_id, "zone": e.zone, "kind": e.kind,
                        "severity": e.severity, "count": e.count, "details": e.details} for e in evs],
            "absences": [{"employee_id": c.employee_id, "from": c.started_at.isoformat(),
                          "to": c.ended_at.isoformat() if c.ended_at else None,
                          "minutes": int(((c.ended_at or now()) - c.started_at).total_seconds() // 60),
                          "reason": c.declared_reason, "accepted": c.accepted} for c in cases]}


# =================================================================== Xotira
@tool("remember", "Muhim faktni eslab qolish (rahbar qarori, xodim haqida kelishuv va h.k.).",
      {"subject": {"type": "string", "description": "Masalan 'employee:12' yoki 'client:5' yoki 'policy'"},
       "text": {"type": "string"}}, ["subject", "text"])
async def t_remember(ctx: Ctx, a: dict):
    async with session() as db:
        db.add(AgentNote(subject=a["subject"], text=a["text"]))
    return {"ok": True}


@tool("recall", "Eslab qolingan faktlarni o'qish.", {"subject": {"type": "string"}}, ["subject"])
async def t_recall(ctx: Ctx, a: dict):
    async with session() as db:
        rows = (await db.execute(select(AgentNote).where(AgentNote.subject.ilike(f"%{a['subject']}%")).order_by(
            AgentNote.created_at.desc()).limit(20))).scalars().all()
    return [{"at": r.created_at.isoformat(), "subject": r.subject, "text": r.text} for r in rows]


# =================================================================== Agentlararo
@tool("delegate",
      "Ishni boshqa agentga topshirish: nazoratchi (topshiriq, intizom), buxgalter (qarz, to'lov), "
      "kuzatuvchi (kamera), omborchi (ombor, buyurtma), tahlilchi (statistika, Excel). "
      "Masalan kuzatuvchi mashina chiqqanini ko'rsa - omborchidan nakladnoyni so'raydi.",
      {"to": {"type": "string", "enum": ["nazoratchi", "buxgalter", "kuzatuvchi", "omborchi", "tahlilchi"]},
       "message": {"type": "string", "description": "Hamkasb agentga aniq topshiriq"}},
      ["to", "message"])
async def t_delegate(ctx: Ctx, a: dict):
    from app.brain import agent as agent_mod
    from app.brain.roles import activity, current_role

    me = current_role.get()
    if a["to"] == me:
        return {"error": "O'zingizga topshira olmaysiz"}
    if ctx.depth >= 2:
        return {"error": "Topshiriq zanjiri juda uzun - o'zingiz hal qiling yoki escalate qiling"}
    await activity("message", a["message"], to=a["to"])
    sub = Ctx(chat_id=ctx.chat_id, reply_to=ctx.reply_to, sender=ctx.sender, media_path=ctx.media_path,
              depth=ctx.depth + 1)
    sent = await agent_mod.run(f"Hamkasbingiz {me} agentidan topshiriq: {a['message']}", sub, role=a["to"])
    ctx.sent.extend(sent)
    return {"ok": True, "colleague_sent_messages": sent}


# =================================================================== Kamera: ish joyida bo'lish
@tool("presence_report",
      "Xodimlar bugun (yoki berilgan sanada) qancha vaqt ish joyida bo'lgani: kelgan vaqt, kechikish, "
      "joyida/yo'q daqiqalar, chiqishlar soni, izohsiz chiqishlar.",
      {"date": {"type": "string", "description": "YYYY-MM-DD, bo'sh bo'lsa bugun"},
       "employee_id": {"type": "integer"}})
async def t_presence(ctx: Ctx, a: dict):
    from app.services import presence
    d = datetime.fromisoformat(a["date"]).date() if a.get("date") else None
    rows = await presence.day_report(d)
    if a.get("employee_id"):
        rows = [r for r in rows if r["employee_id"] == a["employee_id"]]
    return rows


# =================================================================== Ombor va buyurtmalar
@tool("stock_levels", "Ombordagi go'sht/mahsulot qoldig'i (kg), band qilingan va bo'sh qismi, minimumdan kamlari.", {})
async def t_stock(ctx: Ctx, a: dict):
    from app.services import warehouse
    return await warehouse.stock_levels()


@tool("create_order", "Mijoz buyurtmasini qabul qilish.",
      {"client_id": {"type": "integer"}, "qty_kg": {"type": "number"}, "product": {"type": "string"},
       "price_per_kg": {"type": "number"}, "deliver_at": {"type": "string", "description": "ISO sana-vaqt"},
       "note": {"type": "string"}},
      ["client_id", "qty_kg"])
async def t_create_order(ctx: Ctx, a: dict):
    from app.services import warehouse
    o = await warehouse.create_order(a["client_id"], a["qty_kg"], product=a.get("product") or "tovuq go'shti",
                                     price_per_kg=a.get("price_per_kg") or 0, deliver_at=_dt(a.get("deliver_at")),
                                     note=a.get("note"), created_by_id=ctx.sender.id if ctx.sender else None)
    stock = {s["product"]: s for s in await warehouse.stock_levels()}
    free = stock.get(o.product, {}).get("free_kg")
    return {"order_id": o.id, "free_stock_kg_after": free,
            "warning": "Omborda yetarli emas!" if free is not None and free < 0 else None}


@tool("update_order", "Buyurtma holatini o'zgartirish (confirmed, loading, delivered, cancelled).",
      {"order_id": {"type": "integer"},
       "status": {"type": "string", "enum": ["new", "confirmed", "loading", "delivered", "cancelled"]},
       "vehicle": {"type": "string", "description": "Yuklayotgan mashina raqami (tarozi shu bilan bog'laydi)"},
       "note": {"type": "string"}}, ["order_id", "status"])
async def t_update_order(ctx: Ctx, a: dict):
    from app.models import Order
    async with session() as db:
        o = await db.get(Order, a["order_id"])
        if not o:
            return {"error": "topilmadi"}
        o.status = a["status"]
        if a.get("vehicle"):
            from app.services.scale import norm_plate
            o.vehicle = norm_plate(a["vehicle"])
        if a.get("note"):
            o.note = (o.note or "") + f"\n{a['note']}"
    return {"ok": True}


@tool("ship_order",
      "Buyurtmani jo'natish: ombordan chiqim yoziladi, narx bo'lsa mijozga qarz qo'shiladi va mijoz guruhiga "
      "'jo'natildi, umumiy qarz ...' xabari ketadi.",
      {"order_id": {"type": "integer"}, "shipped_kg": {"type": "number"}, "vehicle": {"type": "string"},
       "document_no": {"type": "string"}, "notify_client": {"type": "boolean"}}, ["order_id"])
async def t_ship(ctx: Ctx, a: dict):
    from app.services import warehouse
    r = await warehouse.ship_order(a["order_id"], a.get("shipped_kg"), vehicle=a.get("vehicle"),
                                   document_no=a.get("document_no"),
                                   created_by_id=ctx.sender.id if ctx.sender else None)
    if a.get("notify_client", True) and r.get("client_chat") and r["client_chat"] != ctx.chat_id:
        await send(r["client_chat"], r["client_message"])
        r["client_notified"] = True
    return r


@tool("list_orders", "Buyurtmalar ro'yxati.",
      {"status": {"type": "string"}, "client_id": {"type": "integer"}, "only_today": {"type": "boolean"}})
async def t_list_orders(ctx: Ctx, a: dict):
    from app.models import Order
    async with session() as db:
        q = select(Order, Client).join(Client, Order.client_id == Client.id)
        if a.get("status"):
            q = q.where(Order.status == a["status"])
        else:
            q = q.where(Order.status.in_(["new", "confirmed", "loading"]))
        if a.get("client_id"):
            q = q.where(Order.client_id == a["client_id"])
        if a.get("only_today"):
            d0 = now().replace(hour=0, minute=0, second=0, microsecond=0)
            q = q.where(Order.deliver_at >= d0, Order.deliver_at < d0 + timedelta(days=1))
        rows = (await db.execute(q.order_by(Order.deliver_at).limit(50))).all()
    return [{"id": o.id, "client": c.name, "product": o.product, "qty_kg": o.qty_kg, "price_per_kg": o.price_per_kg,
             "deliver_at": o.deliver_at.isoformat() if o.deliver_at else None, "status": o.status} for o, c in rows]


# =================================================================== Excel
@tool("send_excel_report",
      "To'liq Excel hisobot (umumiy, qarzdorlar, to'lovlar, buyurtmalar, ombor, go'sht harakati, xarajatlar, "
      "topshiriqlar, ish joyida bo'lish, kamera) tayyorlab chatga yuborish.",
      {"period": {"type": "string", "enum": ["today", "yesterday", "week", "month"]},
       "tg_chat_id": {"type": "integer", "description": "Bo'sh bo'lsa - hozirgi chat"}})
async def t_excel(ctx: Ctx, a: dict):
    from app.services import excel
    path = await excel.export_file(a.get("period") or "today")
    chat = a.get("tg_chat_id") or ctx.chat_id
    if not chat:
        return {"file": path}
    await send(chat, "📎 Excel hisobot", file=path, reply_to=ctx.reply_to if chat == ctx.chat_id else None)
    ctx.sent.append("[Excel hisobot]")
    return {"ok": True, "file": path}


# =================================================================== Tarozi
@tool("record_weighing",
      "Tarozi ko'rsatkichini qo'lda kiritish - xodim tarozi ekranining rasmini yoki raqamini tashlaganda. "
      "Tovuqlar aravada tortiladi: weight_kg - tarozidagi umumiy (brutto) og'irlik, sof og'irlik = brutto - "
      "bo'sh arava og'irligi avtomatik hisoblanadi. Rasmdagi raqamni diqqat bilan o'qing.",
      {"weight_kg": {"type": "number"}, "scale_id": {"type": "string", "description": "Standart: tarozi_sex"},
       "vehicle": {"type": "string", "description": "Arava raqami (bo'lsa)"}, "note": {"type": "string"}},
      ["weight_kg"])
async def t_record_weighing(ctx: Ctx, a: dict):
    from app.services import scale
    return await scale.reading(a.get("scale_id") or "tarozi_sex", a["weight_kg"], photo_path=ctx.media_path,
                               vehicle=a.get("vehicle"), source="telegram", note=a.get("note"))


@tool("update_weighing", "Tortishga mashina raqami yoki buyurtmani biriktirish.",
      {"weighing_id": {"type": "integer"}, "vehicle": {"type": "string"}, "order_id": {"type": "integer"}},
      ["weighing_id"])
async def t_update_weighing(ctx: Ctx, a: dict):
    from app.models import Weighing
    from app.services.scale import norm_plate
    async with session() as db:
        w = await db.get(Weighing, a["weighing_id"])
        if not w:
            return {"error": "topilmadi"}
        if a.get("vehicle"):
            w.vehicle = norm_plate(a["vehicle"])
        if a.get("order_id"):
            w.order_id = a["order_id"]
    return {"ok": True}


@tool("list_weighings", "Oxirgi tarozi tortishlari (brutto, netto, mashina, buyurtma).",
      {"limit": {"type": "integer"}})
async def t_list_weighings(ctx: Ctx, a: dict):
    from app.services import scale
    return await scale.recent(a.get("limit") or 20)


# =================================================================== Agentni o'rgatish (bo'lim boshliqlari)
def _is_boss(ctx: Ctx) -> bool:
    return bool(ctx.sender and (ctx.sender.is_director or ctx.sender.is_head))


@tool("find_group_member",
      "Agent a'zo bo'lgan ish guruhlaridan odamni ismi bo'yicha topish (Telegram username'i bo'lmagan xodimlar uchun). "
      "tg_user_id qaytaradi.", {"name": {"type": "string"}}, ["name"])
async def t_find_member(ctx: Ctx, a: dict):
    from app.services import onboarding
    return await onboarding.find_member(a["name"])


@tool("register_department_head",
      "Katta boshliq tanishtirgan odamni bo'lim boshlig'i sifatida ro'yxatga olish (bo'lim bo'lmasa yaratiladi). "
      "Faqat katta boshliq buyrug'i bilan. tg_user_id - find_group_member dan, yoki tg_username.",
      {"full_name": {"type": "string"}, "department": {"type": "string"}, "tg_user_id": {"type": "integer"},
       "tg_username": {"type": "string"}, "address_as": {"type": "string", "description": "Masalan 'Zufar aka'"},
       "position": {"type": "string"}},
      ["full_name", "department"])
async def t_register_head(ctx: Ctx, a: dict):
    if not (ctx.sender and ctx.sender.is_director):
        return {"error": "Bo'lim boshlig'ini faqat katta boshliq tanishtira oladi"}
    from app.services import onboarding
    return await onboarding.register_head(a["full_name"], a["department"], a.get("tg_user_id"), a.get("tg_username"),
                                          a.get("address_as"), a.get("position"))


@tool("start_onboarding",
      "Bo'lim boshlig'i bilan o'rganish suhbatini boshlash: agent unga shaxsan yozib, bo'limi ishini savol-javob bilan "
      "o'rganadi. Faqat katta boshliq buyrug'i bilan.", {"employee_id": {"type": "integer"}}, ["employee_id"])
async def t_start_onboarding(ctx: Ctx, a: dict):
    import asyncio

    from app.services import onboarding
    if not (ctx.sender and ctx.sender.is_director):
        return {"error": "Faqat katta boshliq boshlay oladi"}
    head = await _emp(a["employee_id"])
    if not head.active:
        return {"error": f"{head.full_name} faol xodim emas (eski sinov ma'lumoti) - unga yozilmaydi"}
    if not head.tg_user_id:
        return {"error": f"{head.full_name}ning Telegrami ma'lum emas: find_group_member bilan toping yoki "
                         f"boshliqdan username so'rang"}
    ob = await onboarding.start(head.id, ctx.sender.id)
    asyncio.create_task(onboarding.kickoff(head, ctx.sender.address_as or ctx.sender.full_name))
    return {"onboarding_id": ob.id, "status": "boshlandi - boshliqqa birinchi xabar yuborilmoqda"}


_call_queue: list = []
_call_pending: dict[int, float] = {}   # employee_id -> navbatga qo'yilgan/qilingan vaqt (takrorlamaslik)


@tool("call_with_message",
      "Odamga qo'ng'iroq qilib, tayyor matnni OVOZ bilan aytib berish (masalan rahbar 'menga tel qilib hisobot ber' "
      "desa - hisobotni qisqa, aniq raqamlar bilan, o'zbek lotinida yozing; 150-200 so'z). FAQAT rahbar shu xabarda "
      "aniq so'raganda.",
      {"employee_id": {"type": "integer"}, "text": {"type": "string"}}, ["employee_id", "text"])
async def t_call_with_message(ctx: Ctx, a: dict):
    import asyncio
    if not (ctx.sender and ctx.sender.is_director):
        return {"error": "Qo'ng'iroq faqat rahbar so'raganda qilinadi."}
    emp = await _emp(a["employee_id"])
    if not emp.tg_user_id:
        return {"error": f"{emp.full_name}ning Telegrami ma'lum emas"}
    report_to = ctx.chat_id

    async def run():
        from app.calls.voice import tts, voice
        from app.telegram.messenger import send
        try:
            audio = await tts(a["text"], "uz")
            r = await voice.say_and_wait(emp.tg_user_id, audio, ring_timeout=45)
            msg = f"📞 {emp.full_name}ga qo'ng'iroq: {'aytildi' if r.status == 'answered' else r.status}."
        except Exception as e:  # noqa: BLE001
            msg = f"📞 {emp.full_name}ga qo'ng'iroq bo'lmadi: {e}"
        if report_to and report_to != emp.tg_user_id:
            await send(report_to, msg, agent="nazoratchi")
    asyncio.get_running_loop().create_task(run())
    return {"ok": True, "status": f"{emp.full_name}ga qo'ng'iroq qilinmoqda"}


@tool("call_employee",
      "Xodimga Telegram orqali OVOZLI qo'ng'iroq qilib, jonli suhbatlashish (siz ovoz bilan gaplashasiz, u javob "
      "beradi, suhbat yozib olinadi). FAQAT rahbar (Asadbek aka, Xurshid aka, Rashid aka) shu xabarda aniq "
      "'qo'ng'iroq qil' deb so'raganda. O'zingizdan hech qachon qo'ng'iroq qilmang. Bir nechta odamga "
      "qo'ng'iroq navbat bilan, bittadan bo'ladi. purpose - nega qo'ng'iroq qilinyapti (masalan, '20:00 dagi "
      "yig'ilishga qatnashishini tasdiqlatish').",
      {"employee_id": {"type": "integer"}, "purpose": {"type": "string"}}, ["employee_id", "purpose"])
async def t_call_employee(ctx: Ctx, a: dict):
    import asyncio
    import logging
    if ctx.voice:
        return {"error": "Hozir qo'ng'iroqdasiz - keyin qiling"}
    if not (ctx.sender and ctx.sender.is_director):
        return {"error": "Qo'ng'iroq faqat rahbar so'raganda qilinadi. Qo'ng'iroq qilmang - yozma xabar yuboring."}
    emp = await _emp(a["employee_id"])
    if not emp.tg_user_id:
        return {"error": f"{emp.full_name}ning Telegrami ma'lum emas"}
    import time
    log = logging.getLogger("calls")
    report_to = ctx.chat_id
    if time.time() - _call_pending.get(emp.id, 0) < 600:
        return {"ok": True, "status": f"{emp.full_name}ga qo'ng'iroq allaqachon navbatda yoki hozirgina qilindi - "
                                       f"qayta qilinmaydi. Natija chatga yoziladi."}
    _call_pending[emp.id] = time.time()

    async def run():
        from app.calls.live import live
        from app.telegram.messenger import send
        try:
            opening = await live.opening_line(emp.tg_user_id, emp.id, a["purpose"])
            r = await live.talk(emp.tg_user_id, opening, "uz", employee_id=emp.id, role="nazoratchi")
            log.info("Qo'ng'iroq %s: %s", emp.full_name, r)
            st = (r or {}).get("status", "?")
            heard = (r or {}).get("heard") or []
            msg = (f"📞 {emp.full_name} bilan qo'ng'iroq: {st}."
                   + ("\nU aytdi: " + " / ".join(h[:200] for h in heard[-5:]) if heard else ""))
        except Exception as e:  # noqa: BLE001
            log.exception("qo'ng'iroq xatosi")
            msg = f"📞 {emp.full_name}ga qo'ng'iroq bo'lmadi: {e}"
        _call_pending[emp.id] = time.time()
        if report_to:
            await send(report_to, msg, agent="nazoratchi")

    _call_queue.append(asyncio.create_task(run()))
    return {"ok": True, "status": f"{emp.full_name}ga qo'ng'iroq navbatga qo'yildi (natijasini keyin shu chatga "
                                   f"yozaman). Hali gaplashilmadi - natija haqida o'ylab topmang."}


@tool("save_onboarding_answer", "O'rganish suhbatida bo'lim boshlig'ining javobini mavzu bo'yicha saqlash.",
      {"onboarding_id": {"type": "integer"},
       "topic": {"type": "string", "enum": ["kim", "vazifa", "xodimlar", "hisobotlar", "korsatkichlar", "muammolar",
                                            "ogohlantirish", "yetkazish", "qoidalar", "boshqa"]},
       "answer": {"type": "string", "description": "Boshliq aytganining aniq, to'liq mazmuni"},
       "department_name": {"type": "string", "description": "topic=kim bo'lsa: bo'limning qisqa nomi, masalan "
                                                              "'Qurilish', 'Buxgalteriya', 'So'yish sexi'"},
       "position": {"type": "string", "description": "topic=kim bo'lsa: lavozimi, masalan 'bo'lim boshlig'i'"}},
      ["onboarding_id", "topic", "answer"])
async def t_save_answer(ctx: Ctx, a: dict):
    from app.services import onboarding
    r = await onboarding.save_answer(a["onboarding_id"], a["topic"], a["answer"])
    if a.get("department_name") or a.get("position"):
        r.update(await onboarding.set_identity(a["onboarding_id"], a.get("department_name"), a.get("position")))
    return r


@tool("register_employee",
      "Xodim o'zini tanishtirganda (guruhda yoki shaxsiy yozishmada) uni ro'yxatga olish: ismi, bo'limi, lavozimi. "
      "O'zini tanishtirayotgan bo'lsa is_sender=true (Telegrami avtomatik bog'lanadi). Bo'lim nomini mavjud "
      "bo'limlardan tanlang (list_departments).",
      {"full_name": {"type": "string"}, "department": {"type": "string"}, "position": {"type": "string"},
       "is_sender": {"type": "boolean"}, "tg_username": {"type": "string"}},
      ["full_name", "department"])
async def t_register_employee(ctx: Ctx, a: dict):
    from app.models import Department
    from app.calls.voice import uz_latin
    a["department"] = uz_latin(a["department"])        # bo'lim nomlari bir xil yozuvda (lotin) bo'lsin
    tg_id = ctx.sender.tg_user_id if (a.get("is_sender") and ctx.sender and ctx.sender.tg_user_id) else None
    if a.get("is_sender") and not tg_id and ctx.raw_sender_id:
        tg_id = ctx.raw_sender_id
    async with session() as db:
        dep = (await db.execute(select(Department).where(Department.name.ilike(a["department"].strip())))).scalars().first()
        if not dep:
            dep = (await db.execute(select(Department).where(
                Department.name.ilike(f"%{a['department'].strip()}%")))).scalars().first()
        if not dep:
            dep = Department(name=a["department"].strip())
            db.add(dep)
            await db.flush()
        emp = None
        if tg_id:
            emp = (await db.execute(select(Employee).where(Employee.tg_user_id == tg_id))).scalars().first()
        if not emp:
            emp = (await db.execute(select(Employee).where(
                Employee.full_name.ilike(a["full_name"].strip())))).scalars().first()
        if not emp:   # boshlig'i avval boshqa yozilishda aytgan bo'lishi mumkin ("Iles" = "Ilyos")
            from app.services.people import find_similar
            emp = await find_similar(db, a["full_name"], dep.id)
        new = emp is None
        if new:
            emp = Employee(full_name=a["full_name"].strip())
            db.add(emp)
        if emp.is_director:
            return {"error": "Bu katta boshliq - o'zgartirilmaydi"}
        emp.department_id, emp.active = dep.id, True
        if a.get("position"):
            emp.position = a["position"].strip()
        if tg_id and not emp.tg_user_id:
            emp.tg_user_id = tg_id
        if a.get("tg_username"):
            emp.tg_username = a["tg_username"].lstrip("@")
        await db.flush()
        return {"ok": True, "employee_id": emp.id, "new": new, "department": dep.name}


@tool("set_onboarding_review", "Barcha mavzular yig'ilgach xulosani saqlash (keyin boshliqdan tasdiq so'raladi).",
      {"onboarding_id": {"type": "integer"}, "summary": {"type": "string"}}, ["onboarding_id", "summary"])
async def t_review(ctx: Ctx, a: dict):
    from app.services import onboarding
    await onboarding.set_review(a["onboarding_id"], a["summary"])
    return {"ok": True, "next": "Xulosani boshliqqa yuboring va 'to'g'rimi?' deb so'rang"}


@tool("finish_onboarding",
      "Bo'lim boshlig'i xulosani TASDIQLAGANDAN keyin bilimni tizimga yozish: bo'lim profili (agent keyin shunga qarab "
      "ishlaydi), yetkazish qoidalari, xodimlar, hisobot jadvallari. Natija katta boshliqlarga yuboriladi.",
      {"onboarding_id": {"type": "integer"},
       "profile": {"type": "string", "description": "Bo'lim haqida to'liq bilim (markdown): vazifa, jarayon, "
                                                     "ko'rsatkichlar, muammolar, ogohlantirish holatlari, qoidalar"},
       "relay_rules": {"type": "string", "description": "Qaysi ma'lumot qaysi guruhga/kimga, darhol yoki kunlik"},
       "reports": {"type": "array", "items": {"type": "object", "properties": {
           "employee": {"type": "string"}, "title": {"type": "string"},
           "due_time": {"type": "string", "description": "HH:MM"}, "weekdays": {"type": "string"}}}},
       "employees": {"type": "array", "items": {"type": "object", "properties": {
           "full_name": {"type": "string"}, "position": {"type": "string"}, "tg_username": {"type": "string"}}}},
       "intro": {"type": "string", "description": "Ish guruhiga tashlanadigan qisqa tanishtiruv (3-5 gap): kim, "
                                                   "qaysi bo'lim, lavozimi, nima ish qiladi, qanday hisobot beradi"},
       "department_name": {"type": "string", "description": "Bo'limning haqiqiy nomi (suhbatda aniqlangan)"},
       "position": {"type": "string", "description": "Boshliqning lavozimi"}},
      ["onboarding_id", "profile", "intro"])
async def t_finish(ctx: Ctx, a: dict):  # noqa: D401
    from app.services import onboarding
    from app.services.people import address, directors
    r = await onboarding.finish(a["onboarding_id"], a["profile"], a.get("relay_rules"), a.get("reports") or [],
                                a.get("employees") or [], a.get("department_name"), a.get("position"))
    from app.models import Onboarding
    async with session() as db:
        ob = await db.get(Onboarding, a["onboarding_id"])
        group = ob.report_chat_id if ob else None
    if group and a.get("intro"):
        who = ctx.sender.full_name if ctx.sender else ""
        await send(group, f"✅ <b>{html.escape(who)} bilan tanishdim</b>\n{html.escape(a['intro'])}", kind="info")
        r["posted_to_group"] = group
    for d in await directors():
        await send_to_employee(
            d, f"{html.escape(address(d))}, ✅ <b>{html.escape(r['department'] or 'Bo`lim')}</b> ishini o'rgandim "
               f"({html.escape(ctx.sender.full_name if ctx.sender else '')} bilan).\n"
               f"Xodimlar: {r['employees_added']}, hisobot jadvallari: {r['reports_created']}.\n\n"
               + html.escape(a["profile"][:1500]), kind="info")
    return r


@tool("list_pending_groups", "Agentni qo'shishgan, lekin hali ruxsat berilmagan guruhlar.", {})
async def t_pending_groups(ctx: Ctx, a: dict):
    async with session() as db:
        rows = (await db.execute(select(Chat).where(Chat.enabled.is_(False), Chat.tg_chat_id < 0))).scalars().all()
    return [{"tg_chat_id": c.tg_chat_id, "title": c.title} for c in rows]


@tool("enable_group",
      "Guruhda agentni ishga tushirish va vazifasini belgilash. Faqat katta boshliq ruxsati bilan.",
      {"tg_chat_id": {"type": "integer"},
       "kind": {"type": "string", "enum": ["management", "department", "client", "reports", "scale", "general"]},
       "department": {"type": "string", "description": "kind=department bo'lsa bo'lim nomi"}},
      ["tg_chat_id", "kind"])
async def t_enable_group(ctx: Ctx, a: dict):
    if not (ctx.sender and ctx.sender.is_director):
        return {"error": "Guruhni faqat katta boshliq yoqa oladi"}
    async with session() as db:
        c = (await db.execute(select(Chat).where(Chat.tg_chat_id == a["tg_chat_id"]))).scalars().first()
        if not c:
            c = Chat(tg_chat_id=a["tg_chat_id"])
            db.add(c)
        c.enabled, c.kind = True, a["kind"]
        if a.get("department"):
            dep = (await db.execute(select(Department).where(Department.name.ilike(a["department"])))).scalars().first()
            if not dep:
                dep = Department(name=a["department"])
                db.add(dep)
                await db.flush()
            c.department_id, dep.group_chat_id = dep.id, a["tg_chat_id"]
    return {"ok": True}


def tools_for(role: str) -> list[dict]:
    from app.brain.roles import COMMON, ROLES
    allowed = set(COMMON) | set(ROLES.get(role, {}).get("tools", []))
    return [t for t in TOOLS if t["name"] in allowed]


async def execute(ctx: Ctx, name: str, args: dict) -> tuple[str, bool]:
    fn = HANDLERS.get(name)
    if not fn:
        return f"Noma'lum asbob: {name}", True
    try:
        res = await fn(ctx, args or {})
        return json.dumps(res, ensure_ascii=False, default=str), False
    except Exception as e:  # noqa: BLE001
        log.exception("tool %s xato", name)
        return f"Xato: {e}", True
