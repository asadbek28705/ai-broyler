"""Sozlash sahifasi uchun API: Claude kaliti, Telegram bot, agent akkaunti (SMS kod bilan kirish),
guruhlarni belgilash, xodimlarni Telegram bilan bog'lash, sinov xabari."""
from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, select

from app import runtime
from app.config import settings
from app.db import session
from app.models import Chat, Client, Department, Employee, InboundMessage, Onboarding
from app.telegram.messenger import clients, send

log = logging.getLogger("setup")


router = APIRouter(prefix="/api/setup")
_pending: dict = {}  # telefon orqali kirish jarayoni


def mask(v: str | None) -> str | None:
    return (v[:6] + "…" + v[-4:]) if v and len(v) > 12 else ("***" if v else None)


@router.get("/status")
async def status():
    s = settings()
    async with session() as db:
        n_emp = (await db.execute(select(func.count(Employee.id)))).scalar_one()
        n_emp_tg = (await db.execute(select(func.count(Employee.id)).where(Employee.tg_user_id.is_not(None)))).scalar_one()
        n_chats = (await db.execute(select(func.count(Chat.id)).where(Chat.kind != "private"))).scalar_one()
        kinds = dict((await db.execute(select(Chat.kind, func.count(Chat.id)).group_by(Chat.kind))).all())
        director = (await db.execute(select(func.count(Employee.id)).where(Employee.is_director.is_(True)))).scalar_one()
    ub_name = None
    if clients.userbot is not None:
        try:
            me = await clients.userbot.get_me()
            ub_name = f"{me.first_name or ''} @{me.username}" if me.username else me.first_name
        except Exception:  # noqa: BLE001
            ub_name = "ulangan"
    bot_name = None
    if clients.bot is not None:
        try:
            bot_name = "@" + (await clients.bot.me()).username
        except Exception:  # noqa: BLE001
            bot_name = "ulangan"
    from datetime import timedelta

    from app.db import now
    from app.models import Weighing
    from app.services.presence import LIVE
    async with session() as db:
        last_w = (await db.execute(select(func.max(Weighing.ts)))).scalar_one()
    return {
        "cameras_online": sum(1 for v in LIVE.values() if (now() - v["ts"]).total_seconds() < 30),
        "scale_recent": bool(last_w and now() - last_w < timedelta(hours=12)),
        "anthropic": {"set": bool(s.anthropic_api_key), "masked": mask(s.anthropic_api_key), "model": s.llm_model},
        "bot": {"connected": clients.bot is not None, "name": bot_name, "set": bool(s.tg_bot_token)},
        "userbot": {"connected": bool(clients.userbot is not None and clients.userbot.is_connected()
                                      and ub_name != "ulangan"),
                    "name": ub_name, "api_set": bool(s.tg_api_id),
                    "reconnects": runtime.state["reconnects"], "last_error": runtime.state["last_error"],
                    "pending": bool(_pending)},
        "org": {"employees": n_emp, "employees_with_tg": n_emp_tg, "chats": n_chats, "chat_kinds": kinds,
                "director": bool(director)},
    }


class KeyIn(BaseModel):
    key: str


@router.post("/anthropic")
async def set_anthropic(k: KeyIn):
    import anthropic
    key = k.key.strip()
    try:
        c = anthropic.AsyncAnthropic(api_key=key)
        m = await c.models.retrieve(settings().llm_model)
    except anthropic.AuthenticationError as e:
        raise HTTPException(400, "Kalit noto'g'ri") from e
    except anthropic.APIError as e:
        raise HTTPException(400, f"Sun'iy intellekt xatosi: {e}") from e
    runtime.save_env(anthropic_api_key=key)
    from app.brain import agent
    agent._client = None
    return {"ok": True, "model": m.id}


@router.post("/bot")
async def set_bot(k: KeyIn):
    from aiogram import Bot
    token = k.key.strip()
    try:
        b = Bot(token)
        me = await b.me()
        await b.session.close()
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"Bot token noto'g'ri: {e}") from e
    runtime.save_env(tg_bot_token=token)
    name = await runtime.start_bot()
    return {"ok": True, "username": name or me.username}


class TgStart(BaseModel):
    api_id: int
    api_hash: str
    phone: str


@router.post("/telegram/start")
async def tg_start(p: TgStart):
    from telethon import TelegramClient
    runtime.save_env(tg_api_id=p.api_id, tg_api_hash=p.api_hash.strip())
    if clients.userbot is not None:
        await clients.userbot.disconnect()
        clients.userbot = None
    c = TelegramClient(settings().tg_session, p.api_id, p.api_hash.strip())
    await c.connect()
    if await c.is_user_authorized():
        name = await runtime.start_userbot(c)
        return {"ok": True, "authorized": True, "name": name}
    try:
        sent = await c.send_code_request(p.phone.strip())
    except Exception as e:  # noqa: BLE001
        await c.disconnect()
        raise HTTPException(400, f"Kod yuborilmadi: {e}") from e
    _pending.update(client=c, phone=p.phone.strip(), hash=sent.phone_code_hash)
    return {"ok": True, "authorized": False, "message": "Telegramga kod yuborildi"}


class TgCode(BaseModel):
    code: str | None = None
    password: str | None = None


@router.post("/telegram/code")
async def tg_code(p: TgCode):
    from telethon.errors import SessionPasswordNeededError
    c = _pending.get("client")
    if not c:
        raise HTTPException(400, "Avval telefon raqamni yuboring")
    try:
        if p.password and not p.code:
            await c.sign_in(password=p.password)
        else:
            await c.sign_in(phone=_pending["phone"], code=p.code.strip(), phone_code_hash=_pending["hash"])
    except SessionPasswordNeededError:
        if not p.password:
            return {"ok": False, "need_password": True}
        await c.sign_in(password=p.password)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"Kirib bo'lmadi: {e}") from e
    _pending.clear()
    name = await runtime.start_userbot(c)
    return {"ok": True, "name": name}


@router.get("/dialogs")
async def dialogs():
    """Agent a'zo bo'lgan guruhlar (userbot) + bazadagi barcha chatlar."""
    out: dict[int, dict] = {}
    if clients.userbot is not None:
        async for d in clients.userbot.iter_dialogs(limit=300):
            if d.is_group or d.is_channel:
                out[d.id] = {"tg_chat_id": d.id, "title": d.name, "kind": "off",
                             "members": getattr(d.entity, "participants_count", None)}
    async with session() as db:
        for c in (await db.execute(select(Chat).where(Chat.kind != "private"))).scalars():
            out.setdefault(c.tg_chat_id, {"tg_chat_id": c.tg_chat_id, "title": c.title})
            out[c.tg_chat_id].update(kind=c.kind if c.enabled else "off", department_id=c.department_id,
                                     client_id=c.client_id)
        deps = [{"id": d.id, "name": d.name} for d in (await db.execute(select(Department))).scalars()]
        cls = [{"id": c.id, "name": c.name} for c in (await db.execute(select(Client))).scalars()]
    return {"chats": sorted(out.values(), key=lambda x: x.get("title") or ""), "departments": deps, "clients": cls}


@router.get("/unknown-users")
async def unknown_users():
    """Agentga/botga yozgan, lekin xodimlar ro'yxatida yo'q odamlar - bir bosishda bog'lash uchun."""
    async with session() as db:
        known = {e.tg_user_id for e in (await db.execute(select(Employee))).scalars() if e.tg_user_id}
        rows = (await db.execute(select(InboundMessage.tg_user_id, InboundMessage.sender_name,
                                        func.max(InboundMessage.created_at)).where(
            InboundMessage.tg_user_id.is_not(None)).group_by(InboundMessage.tg_user_id, InboundMessage.sender_name))).all()
    ignore = {clients.agent_user_id, clients.bot_user_id}
    return [{"tg_user_id": u, "name": n, "last": t} for u, n, t in rows if u not in known and u not in ignore]


class LinkIn(BaseModel):
    employee_id: int
    tg_user_id: int
    tg_username: str | None = None


@router.post("/link")
async def link(p: LinkIn):
    async with session() as db:
        e = await db.get(Employee, p.employee_id)
        if not e:
            raise HTTPException(404)
        e.tg_user_id = p.tg_user_id
        if p.tg_username:
            e.tg_username = p.tg_username.lstrip("@")
    return {"ok": True}


class TestMsg(BaseModel):
    tg_chat_id: int | None = None
    employee_id: int | None = None
    text: str = "Sinov xabari: AI agent ulandi ✅"


@router.post("/test-message")
async def test_message(p: TestMsg):
    if clients.userbot is None and clients.bot is None:
        raise HTTPException(400, "Telegram ulanmagan")
    chat = p.tg_chat_id
    if p.employee_id:
        async with session() as db:
            e = await db.get(Employee, p.employee_id)
        chat = e.tg_user_id if e else None
    if not chat:
        raise HTTPException(400, "Chat tanlanmagan")
    om = await send(chat, p.text, agent="nazoratchi")
    if om.via == "failed":
        raise HTTPException(400, "Yuborilmadi - loglarni tekshiring (agent shu chatga a'zomi?)")
    return {"ok": True, "via": om.via}


@router.post("/agent-test")
async def agent_test():
    """Claude ishlayotganini tekshirish: agentga savol beramiz, javobini qaytaramiz (Telegramga yubormaydi)."""
    import anthropic
    s = settings()
    if not s.anthropic_api_key:
        raise HTTPException(400, "Sun'iy intellekt kaliti kiritilmagan")
    c = anthropic.AsyncAnthropic(api_key=s.anthropic_api_key)
    r = await c.messages.create(model=s.llm_model, max_tokens=400, output_config={"effort": "low"},
                                messages=[{"role": "user", "content":
                                           "Siz broyler fermaning AI nazoratchisiz. O'zbek tilida bir gap bilan "
                                           "o'zingizni tanishtiring."}])
    return {"ok": True, "reply": "".join(b.text for b in r.content if b.type == "text")}


class LeaveIn(BaseModel):
    confirm: bool = False          # False - faqat ro'yxat (hech narsa qilinmaydi)
    keep_ids: list[int] = []       # qoldiriladigan guruhlar
    include_owned_ids: list[int] = []  # o'zi ochgan bo'lsa ham chiqiladiganlar (aniq tasdiq bilan)


@router.post("/telegram/leave-groups")
async def leave_groups(p: LeaveIn):
    """Agent akkauntini guruh va kanallardan chiqaradi. Ish uchun yoqilgan guruhlar avtomatik qoldiriladi."""
    if clients.userbot is None:
        raise HTTPException(400, "Telegram akkaunt ulanmagan")
    async with session() as db:
        enabled = {c.tg_chat_id for c in (await db.execute(select(Chat).where(Chat.enabled.is_(True)))).scalars()}
    keep = enabled | set(p.keep_ids)
    targets, owned = [], []
    async for d in clients.userbot.iter_dialogs(limit=500):
        if (d.is_group or d.is_channel) and d.id not in keep:
            # o'zi ochgan guruh/kanal - avtomatik chiqilmaydi (egasiz qolmasin), alohida so'raladi
            if getattr(d.entity, "creator", False) and d.id not in p.include_owned_ids:
                owned.append({"id": d.id, "title": d.name})
            else:
                targets.append(d)
    done, failed = [], []
    if p.confirm:
        import asyncio
        for d in targets:
            try:
                await clients.userbot.delete_dialog(d.entity)   # guruh/kanaldan chiqish
                done.append(d.name)
                log.info("Guruhdan chiqildi: %s", d.name)
            except Exception as e:  # noqa: BLE001
                failed.append({"title": d.name, "error": str(e)})
            await asyncio.sleep(1.5)   # Telegram cheklovlariga tushmaslik uchun
    return {"confirm": p.confirm, "targets": [d.name for d in targets], "owned": owned, "left": done,
            "failed": failed, "kept": len(keep)}


class BossIn(BaseModel):
    username: str
    full_name: str = "Asadbek"
    address_as: str | None = None      # "Asadbek aka"
    replace: bool = False              # True - boshqa boshliqlarni olib tashlash


@router.post("/telegram/set-boss")
async def set_boss(p: BossIn):
    """Telegram username bo'yicha boshliqni (direktor) belgilaydi."""
    if clients.userbot is None:
        raise HTTPException(400, "Telegram akkaunt ulanmagan")
    try:
        ent = await clients.userbot.get_entity(p.username.lstrip("@"))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"Akkaunt topilmadi: {e}") from e
    async with session() as db:
        if p.replace:
            for e in (await db.execute(select(Employee).where(Employee.is_director.is_(True)))).scalars():
                e.is_director = False
        emp = (await db.execute(select(Employee).where(Employee.tg_user_id == ent.id))).scalars().first()
        if not emp:
            emp = Employee(full_name=p.full_name, tg_user_id=ent.id)
            db.add(emp)
        emp.full_name, emp.tg_username, emp.position = p.full_name, getattr(ent, "username", None), "Rahbar"
        emp.is_director, emp.active = True, True
        if p.address_as:
            emp.address_as = p.address_as
        await db.flush()
        return {"ok": True, "employee_id": emp.id, "tg_user_id": ent.id, "username": emp.tg_username}


class CallIn(BaseModel):
    username: str
    text: str
    lang: str = "ru"


@router.post("/telegram/test-call")
async def test_call(p: CallIn):
    """Sinov qo'ng'irog'i: agent akkaunti foydalanuvchiga qo'ng'iroq qilib, matnni ovoz bilan aytadi."""
    from app.calls.voice import tts, voice
    if clients.userbot is None:
        raise HTTPException(400, "Telegram akkaunt ulanmagan")
    ent = await clients.userbot.get_entity(p.username.lstrip("@"))
    audio = await tts(p.text, p.lang)
    r = await voice.call(ent.id, audio)
    return {"status": r.status, "detail": r.detail, "events": r.events}


class ReportCallIn(BaseModel):
    username: str | None = None   # bo'sh bo'lsa - direktor
    voice: str = "uz"             # uz (Sardor), uz_f (Madina)


@router.post("/telegram/report-call")
async def report_call(p: ReportCallIn):
    """Boshliqqa (bo'sh bo'lsa - barcha katta boshliqlarga) qo'ng'iroq qilib, bugungi hisobotni aytadi."""

    from app.calls.report import daily_report_uz
    from app.calls.voice import tts, voice
    if clients.userbot is None:
        raise HTTPException(400, "Telegram akkaunt ulanmagan")
    targets = await _call_targets(p.username)

    async def one(name: str, uid: int):
        text = await daily_report_uz(name)
        audio = await tts(text, p.voice)
        r = await voice.say_and_wait(uid, audio, ring_timeout=45)
        return {"to": name, "status": r.status, "detail": r.detail}
    return {"calls": [await one(n, u) for n, u in targets]}      # navbat bilan


async def _call_targets(username: str | None) -> list[tuple[str, int]]:
    """Qo'ng'iroq kimga: username berilsa - o'sha, aks holda barcha katta boshliqlar (murojaat nomi bilan)."""
    from app.services.people import address, directors
    if username:
        ent = await clients.userbot.get_entity(username.lstrip("@"))
        async with session() as db:
            emp = (await db.execute(select(Employee).where(Employee.tg_user_id == ent.id))).scalars().first()
        return [(address(emp) if emp else (ent.first_name or ""), ent.id)]
    dirs = await directors()
    if not dirs:
        raise HTTPException(400, "Boshliq belgilanmagan")
    return [(address(d), d.tg_user_id) for d in dirs if d.tg_user_id]


class SayCallIn(BaseModel):
    username: str
    text: str
    voice: str = "uz"


@router.post("/telegram/say-call")
async def say_call(p: SayCallIn):
    """Berilgan matnni ovozga aylantirib, odamga qo'ng'iroq qilib aytadi (rahbar so'ragan hisobot)."""
    from app.calls.voice import tts, voice
    if clients.userbot is None:
        raise HTTPException(400, "Telegram akkaunt ulanmagan")
    targets = await _call_targets(p.username)
    out = []
    for name, uid in targets:
        audio = await tts(p.text, p.voice)
        r = await voice.say_and_wait(uid, audio, ring_timeout=45)
        out.append({"to": name, "status": r.status, "detail": r.detail})
    return {"calls": out}


class LiveCallIn(BaseModel):
    username: str | None = None   # bo'sh bo'lsa - direktor
    voice: str = "uz"


@router.post("/telegram/live-call")
async def live_call(p: LiveCallIn):
    """Jonli suhbat qo'ng'irog'i: bo'sh bo'lsa - barcha katta boshliqlarga bir vaqtda."""
    import asyncio

    from app.calls.live import live
    if clients.userbot is None:
        raise HTTPException(400, "Telegram akkaunt ulanmagan")
    targets = await _call_targets(p.username)

    async def one(name: str, uid: int):
        greeting = (f"Assalomu alaykum, {name}! Men Chorkesar Broyler yordamchisiman. Savolingizni ayting. "
                    "Masalan: bugungi hisobot qanday?")
        return {"to": name, **(await live.talk(uid, greeting, p.voice))}

    async def all_in_turn():
        for n, u in targets:
            await one(n, u)
    asyncio.create_task(all_in_turn())          # navbat bilan, fonda (har bir suhbat tugagach keyingisi)
    return {"queued": [n for n, _ in targets]}


@router.get("/telegram/members/{tg_chat_id}")
async def chat_members(tg_chat_id: int):
    """Yoqilgan guruh a'zolari (xodimlarni bog'lash uchun). Faqat agent ishlaydigan guruhlar."""
    if clients.userbot is None:
        raise HTTPException(400, "Telegram akkaunt ulanmagan")
    async with session() as db:
        chat = (await db.execute(select(Chat).where(Chat.tg_chat_id == tg_chat_id))).scalars().first()
        if not chat or not chat.enabled:
            raise HTTPException(403, "Bu guruh agent uchun yoqilmagan")
        emps = {e.tg_user_id: e for e in (await db.execute(select(Employee))).scalars() if e.tg_user_id}
    out = []
    async for u in clients.userbot.iter_participants(tg_chat_id):
        e = emps.get(u.id)
        out.append({"tg_user_id": u.id, "name": " ".join(filter(None, [u.first_name, u.last_name])),
                    "username": u.username, "bot": u.bot, "is_self": u.is_self,
                    "employee": e.full_name if e else None, "director": bool(e and e.is_director)})
    return out


class OnboardGroupIn(BaseModel):
    tg_chat_id: int
    announce: bool = True
    dry_run: bool = True       # True - kimga yozilishini faqat ko'rsatadi, hech narsa yubormaydi


@router.post("/onboard-group")
async def onboard_group(p: OnboardGroupIn):
    """Guruh a'zolari bilan o'rganish suhbatini boshlash: guruhda e'lon + har biriga shaxsan birinchi xabar."""
    import asyncio

    from app.services import onboarding
    from app.services.people import address, directors
    if clients.userbot is None:
        raise HTTPException(400, "Telegram akkaunt ulanmagan")
    async with session() as db:
        chat = (await db.execute(select(Chat).where(Chat.tg_chat_id == p.tg_chat_id))).scalars().first()
        if not chat or not chat.enabled:
            raise HTTPException(403, "Bu guruh agent uchun yoqilmagan")
    dirs = await directors()
    boss_names = " va ".join(address(d) for d in dirs) or "rahbariyat"
    known = {d.tg_user_id for d in dirs}
    people = []
    async for u in clients.userbot.iter_participants(p.tg_chat_id):
        if u.bot or u.is_self or u.id in known:
            continue
        people.append({"tg_user_id": u.id, "name": " ".join(filter(None, [u.first_name, u.last_name])).strip()
                       or (u.username or str(u.id)), "username": u.username})
    if p.dry_run:
        return {"dry_run": True, "will_message": people, "bosses": boss_names}
    if p.announce:
        await send(p.tg_chat_id,
                   f"Assalomu alaykum! Men Chorkesar Broyler AI yordamchisiman. {boss_names} topshirig'i bilan har "
                   f"biringizga shaxsan yozib, ishingiz va bo'limingiz haqida bir necha savol beraman. Iltimos, "
                   f"javob bering - yozib yoki ovozli xabar bilan. Rahmat!", agent="nazoratchi")
    started = []
    for person in people:
        emp_id = await onboarding.register_provisional(person["tg_user_id"], person["name"], person["username"])
        ob = await onboarding.start(emp_id, dirs[0].id if dirs else None)
        async with session() as db:
            (await db.get(Onboarding, ob.id)).report_chat_id = p.tg_chat_id   # natija shu guruhga
            head = await db.get(Employee, emp_id)
        await onboarding.kickoff(head, boss_names)
        started.append(person["name"])
        await asyncio.sleep(3)      # Telegram cheklovlariga tushmaslik uchun
    return {"started": started}


class OnboardPersonIn(BaseModel):
    employee_id: int
    report_chat_id: int | None = None
    boss_names: str = "Asadbek aka"


@router.post("/onboard-person")
async def onboard_person(p: OnboardPersonIn):
    """Bitta odam (masalan, katta boshliq) bilan o'rganish suhbatini boshlash."""
    from app.services import onboarding
    if clients.userbot is None:
        raise HTTPException(400, "Telegram akkaunt ulanmagan")
    return {"onboarding_id": await onboarding.start_for(p.employee_id, p.report_chat_id, p.boss_names)}


class CallEmployeesIn(BaseModel):
    employee_ids: list[int]
    purpose: str
    report_chat_id: int | None = None


@router.post("/telegram/call-employees")
async def call_employees(p: CallEmployeesIn):
    """Xodimlarga navbat bilan jonli qo'ng'iroq (agentning call_employee asbobi bilan bir xil)."""
    from app.brain.tools import Ctx, t_call_employee
    if clients.userbot is None:
        raise HTTPException(400, "Telegram akkaunt ulanmagan")
    ctx = Ctx(chat_id=p.report_chat_id)
    return [await t_call_employee(ctx, {"employee_id": i, "purpose": p.purpose}) for i in p.employee_ids]


@router.get("/telegram/history/{tg_chat_id}")
async def chat_history(tg_chat_id: int, limit: int = 300, days: int = 30, download: bool = False):
    """Ruxsat berilgan guruh tarixini O'QISH uchun (agent hech narsa yozmaydi). Ish tartibini o'rganishga."""
    from datetime import datetime, timedelta, timezone

    from app.models import Chat
    async with session() as db:
        c = (await db.execute(select(Chat).where(Chat.tg_chat_id == tg_chat_id))).scalars().first()
    if not c or not c.enabled:
        raise HTTPException(403, "Bu chat ruxsat ro'yxatida emas")
    if clients.userbot is None:
        raise HTTPException(503, "Agent akkaunti ulanmagan")
    since = datetime.now(timezone.utc) - timedelta(days=days)
    out = []
    async for m in clients.userbot.iter_messages(tg_chat_id, limit=min(limit, 1000)):
        if m.date < since:
            break
        snd = await m.get_sender()
        nm = " ".join(filter(None, [getattr(snd, "first_name", None), getattr(snd, "last_name", None)])) or getattr(snd, "title", "")
        kind = "photo" if m.photo else "voice" if m.voice else "file" if m.document else "text"
        path = None
        if download and m.photo:
            from app.telegram.userbot import MEDIA_DIR
            MEDIA_DIR.mkdir(parents=True, exist_ok=True)
            path = str(await m.download_media(file=str(MEDIA_DIR / f"{tg_chat_id}_{m.id}")))
        out.append({"path": path, "id": m.id, "date": m.date.astimezone().strftime("%Y-%m-%d %H:%M"), "from": nm, "kind": kind,
                    "file": (m.file.name if m.file and m.document else None), "text": m.raw_text or ""})
    return list(reversed(out))


@router.post("/report-digest/{employee_id}")
async def report_digest(employee_id: int, day: str | None = None):
    """Xodimning shu kungi hisobotlari xulosasini rahbarlarga (shaxsiy chat) qayta yuborish."""
    import json
    from datetime import date as _date

    from app.db import now
    from app.models import ReportData
    from app.services import report_notify
    d = _date.fromisoformat(day) if day else now().date()
    async with session() as db:
        rows = (await db.execute(select(ReportData).where(
            ReportData.employee_id == employee_id, ReportData.for_date == d).order_by(ReportData.id))).scalars().all()
    if not rows:
        raise HTTPException(404, "Bu kunda hisobot yo'q")
    items = [{"title": r.title, "totals": json.loads(r.totals or "{}"), "check": r.check_note, "kind": r.kind} for r in rows]
    return {"sent": await report_notify.send_digest(employee_id, items), "reports": len(items)}


@router.post("/groups/{tg_chat_id}/greet-learn")
async def group_greet_learn(tg_chat_id: int, greet: bool = True):
    """Guruhga "qo'shildim" deb yozish (ixtiyoriy) va guruhni hozir o'rganish."""
    from app.services import groups
    async with session() as db:
        c = (await db.execute(select(Chat).where(Chat.tg_chat_id == tg_chat_id))).scalars().first()
    if not c or not c.enabled:
        raise HTTPException(404, "Guruh yoqilmagan")
    if greet:
        await groups.greet_and_learn(tg_chat_id)
        text = "ok"
    else:
        text = await groups.learn_group(c, min_msgs=0)
    return {"ok": True, "learned": text}


@router.post("/backfill")
async def backfill_missed(hours: float = 48, dry: bool = False):
    """Agent o'chiq paytda kelgan javobsiz xabarlarni Telegramdan olib, agentga beradi."""
    from app.telegram.userbot import backfill
    return {"items": await backfill(hours=hours, dry=dry)}


@router.post("/replay/{inbound_id}")
async def replay_inbound(inbound_id: int):
    """Javobsiz qolgan kiruvchi xabarni (masalan, internet uzilganda) agentga qayta berish."""
    import asyncio

    from app.models import InboundMessage
    from app.router import Incoming, handle
    async with session() as db:
        m = await db.get(InboundMessage, inbound_id)
        if not m:
            raise HTTPException(404, "Xabar topilmadi")
        inc = Incoming(tg_chat_id=m.tg_chat_id, tg_message_id=m.tg_message_id, tg_user_id=m.tg_user_id,
                       sender_name=m.sender_name, text=m.text, media_path=m.media_path,
                       reply_to_msg_id=m.reply_to_msg_id, is_private=m.tg_chat_id > 0)
        await db.delete(m)
    asyncio.create_task(handle(inc))
    return {"ok": True}
