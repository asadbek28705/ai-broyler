"""Agentni o'rgatish: bo'lim boshlig'i bilan suhbat orqali bo'lim ishini o'rganish va qoidalarni tizimga yozish."""
from __future__ import annotations

import difflib
import json

from sqlalchemy import select

from app.db import now, session
from app.models import Chat, Department, Employee, Onboarding, ReportSchedule
from app.telegram.messenger import clients

# Boshliqdan so'raladigan mavzular (tartib bilan, lekin suhbat tabiiy bo'lsin)
TOPICS = [
    ("kim", "Qaysi bo'limda ishlaydi, lavozimi nima, bo'lim boshlig'imi (agar bo'lim hali noma'lum bo'lsa - birinchi shu)"),
    ("vazifa", "Bo'limning asosiy vazifasi va ish jarayoni (smena, ish vaqti)"),
    ("xodimlar", "Bo'lim xodimlari: ismi, lavozimi, kim nima qiladi, Telegrami bormi"),
    ("hisobotlar", "Kundalik/haftalik hisobotlar: qaysi hisobot, kim tashlaydi, soat nechagacha, qaysi guruhga"),
    ("korsatkichlar", "Asosiy ko'rsatkichlar va raqamlar (kg, bosh, o'lim, kassa, ...), normal qiymatlari"),
    ("muammolar", "Ko'p uchraydigan muammolar va ularda nima qilish kerak"),
    ("ogohlantirish", "Qaysi holatda bo'lim boshlig'iga, qaysi holatda katta boshliqlarga darhol xabar berish kerak"),
    ("yetkazish", "Bu bo'lim guruhidagi qaysi ma'lumot qaysi guruhga yoki kimga yetkazilsin (darhol yoki kunlik xulosada)"),
    ("qoidalar", "Bo'lim qoidalari va intizom talablari (kechikish, uzrlar, ruxsat)"),
    ("boshqa", "Agent yana nimani bilishi kerak, boshliqning qo'shimcha istaklari"),
]


async def find_member(name: str) -> list[dict]:
    """Yoqilgan guruhlar a'zolari ichidan ism bo'yicha qidiradi (username yo'q odamlar uchun)."""
    if clients.userbot is None:
        return []
    async with session() as db:
        chats = [c.tg_chat_id for c in (await db.execute(select(Chat).where(
            Chat.enabled.is_(True), Chat.tg_chat_id < 0))).scalars()]
    q = name.lower().strip()
    found: dict[int, dict] = {}
    for cid in chats:
        try:
            async for u in clients.userbot.iter_participants(cid):
                if u.bot or u.is_self:
                    continue
                full = " ".join(filter(None, [u.first_name, u.last_name])).strip()
                cands = [full.lower(), (u.username or "").lower()] + full.lower().split()
                score = max(difflib.SequenceMatcher(None, q, c).ratio() for c in cands if c) if full else 0
                if q in full.lower() or score >= 0.72:
                    found[u.id] = {"tg_user_id": u.id, "name": full, "username": u.username, "score": round(score, 2)}
        except Exception:  # noqa: BLE001
            continue
    return sorted(found.values(), key=lambda x: -x["score"])[:5]


async def register_provisional(tg_user_id: int, full_name: str, username: str | None) -> int:
    """Bo'limi hali noma'lum odamni vaqtincha ro'yxatga oladi (suhbatda aniqlanadi)."""
    r = await register_head(full_name, f"Aniqlanmoqda: {full_name}", tg_user_id=tg_user_id, tg_username=username,
                            position="aniqlanmoqda")
    return r["employee_id"]


async def register_head(full_name: str, department: str, tg_user_id: int | None = None,
                        tg_username: str | None = None, address_as: str | None = None,
                        position: str | None = None) -> dict:
    if tg_username and not tg_user_id and clients.userbot is not None:
        ent = await clients.userbot.get_entity(tg_username.lstrip("@"))
        tg_user_id = ent.id
    async with session() as db:
        dep = (await db.execute(select(Department).where(Department.name.ilike(department.strip())))).scalars().first()
        if not dep:
            dep = Department(name=department.strip())
            db.add(dep)
            await db.flush()
        emp = None
        if tg_user_id:
            emp = (await db.execute(select(Employee).where(Employee.tg_user_id == tg_user_id))).scalars().first()
        if not emp:
            emp = (await db.execute(select(Employee).where(Employee.full_name.ilike(full_name.strip())))).scalars().first()
        if not emp:
            from app.services.people import find_similar
            emp = await find_similar(db, full_name)
        if not emp:
            emp = Employee(full_name=full_name.strip())
            db.add(emp)
        emp.department_id, emp.is_head, emp.active = dep.id, True, True
        emp.position = position or emp.position or f"{dep.name} boshlig'i"
        if tg_user_id:
            emp.tg_user_id = tg_user_id
        if tg_username:
            emp.tg_username = tg_username.lstrip("@")
        if address_as:
            emp.address_as = address_as
        await db.flush()
        dep.head_id = emp.id
        return {"employee_id": emp.id, "department_id": dep.id, "department": dep.name,
                "has_telegram": bool(emp.tg_user_id)}


async def active_for(employee_id: int) -> Onboarding | None:
    async with session() as db:
        return (await db.execute(select(Onboarding).where(
            Onboarding.employee_id == employee_id, Onboarding.status.in_(["in_progress", "review"])).order_by(
            Onboarding.id.desc()))).scalars().first()


async def start(employee_id: int, started_by_id: int | None) -> Onboarding:
    old = await active_for(employee_id)
    if old:
        return old
    async with session() as db:
        emp = await db.get(Employee, employee_id)
        ob = Onboarding(employee_id=employee_id, department_id=emp.department_id if emp else None,
                        started_by_id=started_by_id, notes="[]")
        db.add(ob)
        await db.flush()
        return ob


async def save_answer(onboarding_id: int, topic: str, answer: str) -> dict:
    async with session() as db:
        ob = await db.get(Onboarding, onboarding_id)
        notes = json.loads(ob.notes or "[]")
        notes.append({"topic": topic, "answer": answer})
        ob.notes = json.dumps(notes, ensure_ascii=False)
        done = {n["topic"] for n in notes}
    left = [f"{k}: {v}" for k, v in TOPICS if k not in done]
    return {"saved": True, "remaining_topics": left}


def context_text(ob: Onboarding, emp: Employee, dep: Department | None) -> str:
    notes = json.loads(ob.notes or "[]")
    done = {n["topic"] for n in notes}
    lines = [f"=== O'RGANISH SUHBATI #{ob.id} (holat: {ob.status}) ===",
             f"Siz {emp.full_name} ({dep.name if dep else 'bo`lim'} boshlig'i) bilan uning bo'limi ishini o'rganyapsiz.",
             "Yig'ilgan javoblar:" if notes else "Hali javob yo'q - o'zingizni tanishtiring va birinchi savolni bering."]
    lines += [f"- [{n['topic']}] {n['answer']}" for n in notes]
    lines.append("Qolgan mavzular: " + ("; ".join(f"{k} ({v})" for k, v in TOPICS if k not in done) or "yo'q"))
    lines.append(
        "Qoidalar: bir xabarda 1-2 savol bering, tabiiy suhbat qiling. Har bir javobni save_onboarding_answer bilan "
        "saqlang. Javob noaniq bo'lsa aniqlashtiring. Hamma mavzu yopilgach: qisqa xulosa yozing (hisobotlar - kim, "
        "nima, soat nechagacha; yetkazish qoidalari; ogohlantirish holatlari) va boshliqdan 'to'g'rimi?' deb "
        "tasdiqlating (set_onboarding_review). Boshliq tasdiqlasa - finish_onboarding chaqiring (intro - ish guruhiga "
        "tashlanadigan qisqa tanishtiruv).")
    return "\n".join(lines)


async def set_review(onboarding_id: int, summary: str) -> None:
    async with session() as db:
        ob = await db.get(Onboarding, onboarding_id)
        ob.status, ob.summary = "review", summary


async def _name_department(db, ob: Onboarding, dep: Department | None, department_name: str | None,
                           position: str | None) -> Department | None:
    """Vaqtinchalik "Aniqlanmoqda: ..." bo'limga haqiqiy nom beradi (bunday bo'lim bo'lsa - qo'shib yuboradi)."""
    department_name = (department_name or "").strip()
    if dep and department_name and dep.name.startswith("Aniqlanmoqda"):
        same = (await db.execute(select(Department).where(Department.name.ilike(department_name)))).scalars().first()
        if same and same.id != dep.id:          # bunday bo'lim bor - xodimni o'shanga o'tkazamiz
            head = await db.get(Employee, ob.employee_id)
            head.department_id, same.head_id = same.id, head.id
            await db.flush()
            await db.delete(dep)
            dep = same
            ob.department_id = same.id
        else:
            dep.name = department_name
    if position:
        (await db.get(Employee, ob.employee_id)).position = position.strip()
    return dep


async def set_identity(onboarding_id: int, department_name: str | None, position: str | None) -> dict:
    """Suhbat boshida bo'lim nomi va lavozim aniqlanganda - darhol yozib qo'yamiz (ofis xaritasida ko'rinadi)."""
    async with session() as db:
        ob = await db.get(Onboarding, onboarding_id)
        dep = await db.get(Department, ob.department_id) if ob.department_id else None
        dep = await _name_department(db, ob, dep, department_name, position)
        return {"department": dep.name if dep else None}


async def finish(onboarding_id: int, profile: str, relay_rules: str | None, reports: list[dict],
                 employees: list[dict], department_name: str | None = None, position: str | None = None) -> dict:
    """Tasdiqlangan bilimni tizimga yozadi: bo'lim profili, yetkazish qoidalari, xodimlar, hisobot jadvallari."""
    from app.seed import upsert_employee
    async with session() as db:
        ob = await db.get(Onboarding, onboarding_id)
        person = await db.get(Employee, ob.employee_id)
        # odamning HOZIRGI bo'limi (suhbat davomida boshqa bo'limga o'tgan bo'lishi mumkin)
        dep_id = person.department_id or ob.department_id
        dep = await db.get(Department, dep_id) if dep_id else None
        dep = await _name_department(db, ob, dep, department_name, position)
        dep_name = dep.name if dep else None
        if dep:
            if dep.head_id in (None, person.id) or not dep.profile:
                dep.profile = profile            # bo'lim boshlig'i (yoki birinchi ma'lumot) - asosiy tavsif
                dep.relay_rules = relay_rules or dep.relay_rules
            else:                                # oddiy xodim - boshliq tavsifini buzmay, qo'shimcha qilamiz
                dep.profile = f"{dep.profile}\n\n### {person.full_name} ({person.position or 'xodim'})\n{profile}"
        ob.summary = profile
        dep_chat = dep.group_chat_id if dep else None
    added = 0
    for e in employees or []:
        if e.get("full_name"):
            await upsert_employee({"full_name": e["full_name"], "position": e.get("position"),
                                   "department": dep_name, "tg_username": e.get("tg_username")})
            added += 1
    created = 0
    for r in reports or []:
        async with session() as db:
            emp = (await db.execute(select(Employee).where(
                Employee.full_name.ilike(f"%{(r.get('employee') or '').strip()}%")))).scalars().first()
            if not emp:
                continue
            db.add(ReportSchedule(employee_id=emp.id, title=r["title"], due_time=r.get("due_time", "18:00"),
                                  weekdays=str(r.get("weekdays", "123456")), tg_chat_id=dep_chat, active=True))
            created += 1
    async with session() as db:
        ob = await db.get(Onboarding, onboarding_id)
        ob.status, ob.finished_at = "done", now()
    return {"ok": True, "department": dep_name, "employees_added": added, "reports_created": created}


async def knowledge_text(department_id: int | None = None) -> str:
    """Agent kontekstiga qo'shiladigan bo'limlar bilimi."""
    async with session() as db:
        q = select(Department).where(Department.profile.is_not(None))
        if department_id:
            q = q.where(Department.id == department_id)
        deps = (await db.execute(q)).scalars().all()
    return "\n\n".join(f"### {d.name}\n{d.profile}" + (f"\nYetkazish qoidalari: {d.relay_rules}" if d.relay_rules else "")
                       for d in deps)


def kickoff_trigger(boss_names: str, head: Employee, dep_known: bool) -> str:
    if head.is_director:
        return (f"{boss_names} topshirig'i bilan katta boshliq {head.full_name} ({head.address_as or ''}) bilan korxona "
                f"ishini o'rganish suhbatini boshlang. Unga shaxsan, hurmat bilan, \"{head.address_as or head.full_name}\" "
                f"deb murojaat qilib yozing: o'zingizni tanishtiring (Chorkesar Broyler AI yordamchisi), maqsadni ayting "
                f"(korxona ishini, bo'limlarni va uning talablarini o'rganib, nazorat va hisobotlarni shunga moslash), "
                f"ovozli xabar bilan javob berish mumkinligini ayting va birinchi savol bering: korxonada qanday "
                f"bo'limlar bor va har birini kim boshqaradi. Bitta xabar yozing.")
    first = ("birinchi savol: qaysi bo'limda ishlaysiz, lavozimingiz nima" if not dep_known
             else "birinchi savolni bering")
    return (f"Katta boshliqlar ({boss_names}) topshirig'i bilan {head.full_name} bilan uning ishini o'rganish suhbatini "
            f"boshlang. Unga shaxsan, hurmat bilan, qisqa yozing: o'zingizni tanishtiring (Chorkesar Broyler AI "
            f"yordamchisi), maqsadni ayting (bo'lim ishini o'rganib, keyin hisobotlar va nazoratda yordam berish), "
            f"ovozli xabar bilan javob berish ham mumkinligini ayting, {first}. Bitta xabar yozing, ortiqcha emas.")


async def kickoff(head: Employee, boss_names: str) -> None:
    """Boshliqqa birinchi xabarni agent yozadi (o'rganish suhbati boshlanadi)."""
    from app.brain import agent as agent_mod
    from app.brain.tools import Ctx
    dep_known = not (head.position or "").startswith("aniqlanmoqda")
    await agent_mod.run(kickoff_trigger(boss_names, head, dep_known), Ctx(chat_id=head.tg_user_id, sender=head),
                        role="nazoratchi")


# ------------------------------------------------------------------ javob bermaslik nazorati
async def _last_exchange(head: Employee):
    """(javobsiz qolgan BIRINCHI xabarimiz, javob berganmi).

    Jimlik vaqti oxirgi javobidan keyingi birinchi xabarimizdan hisoblanadi - keyingi eslatmalar va boshqa
    xabarlar hisobni qaytadan boshlamaydi.
    """
    from app.models import InboundMessage, OutboundMessage
    async with session() as db:
        inc = (await db.execute(select(InboundMessage).where(InboundMessage.employee_id == head.id).order_by(
            InboundMessage.created_at.desc()).limit(1))).scalars().first()
        q = select(OutboundMessage).where(OutboundMessage.tg_chat_id == head.tg_user_id,
                                          OutboundMessage.tg_message_id.is_not(None))
        if inc:
            q = q.where(OutboundMessage.sent_at > inc.created_at)
        out = (await db.execute(q.order_by(OutboundMessage.sent_at.asc()).limit(1))).scalars().first()
    return out, out is None


def _calls_file():
    from app.config import ROOT
    return ROOT / "data" / "last_calls.json"


def _load_calls() -> dict:
    """employee_id -> oxirgi qo'ng'iroq vaqti (server qayta yonsa ham saqlanadi)."""
    try:
        return json.loads(_calls_file().read_text())
    except Exception:  # noqa: BLE001
        return {}


def _save_calls(d: dict) -> None:
    _calls_file().write_text(json.dumps(d))


CALL_COOLDOWN_MIN = 120             # bir odamga 2 soatda bir martadan ko'p qo'ng'iroq qilinmaydi


async def check_silence() -> dict:
    """Javob bermagan bo'lim boshliqlariga eslatadi; uzoq jim qolsa - katta boshliqlarga qo'ng'iroq qiladi."""
    import html as _html


    from app.config import policy
    from app.services.people import address, directors
    from app.telegram.messenger import send, send_to_employee
    from app.vision.geometry import in_time_range

    cfg = policy().get("onboarding", {})
    remind = cfg.get("remind_after_min", [30, 60])
    call_person = cfg.get("call_person_after_min")          # o'sha odamning o'ziga jonli qo'ng'iroq
    call_after = cfg.get("call_bosses_after_min", 90)
    calls_on = cfg.get("calls_enabled", True)
    hours = cfg.get("call_hours", "08:00-20:00")
    t = now()
    in_hours = in_time_range(t.strftime("%H:%M"), hours)
    R = len(remind)
    silent: list[tuple[Employee, int]] = []
    async with session() as db:
        obs = (await db.execute(select(Onboarding).where(Onboarding.status.in_(["in_progress", "review"])))).scalars().all()
    for ob in obs:
        async with session() as db:
            head = await db.get(Employee, ob.employee_id)
        if not head or not head.tg_user_id:
            continue
        out, answered = await _last_exchange(head)
        if not out or answered:
            continue
        if ob.nag_for_msg_id != out.id:          # yangi savol - hisob qaytadan
            async with session() as db:
                o = await db.get(Onboarding, ob.id)
                o.nag_for_msg_id, o.nag_level = out.id, 0
            ob.nag_level = 0
        mins = (t - out.sent_at).total_seconds() / 60
        level = ob.nag_level
        if level < R and mins >= remind[level]:
            text = ("Assalomu alaykum, savolimga javobingizni kutyapman. Yozib yoki ovozli xabar bilan javob "
                    "berishingiz mumkin." if level == 0 else
                    f"{address(head)}, javobingiz hali yo'q. Asadbek aka va Xurshid aka bu ishni kutyapti - iltimos, "
                    f"hozir javob bering, aks holda ularga xabar berishga majbur bo'laman.")
            await send(head.tg_user_id, text, employee_id=head.id, kind="followup", agent="nazoratchi",
                       reply_to=out.tg_message_id)
            await _set_level(ob.id, level + 1)
        elif level == R and call_person is not None and mins >= call_person and in_hours:
            await _set_level(ob.id, R + 1)
            import asyncio
            import time
            calls = _load_calls()
            if calls_on and time.time() - calls.get(str(head.id), 0) >= CALL_COOLDOWN_MIN * 60:
                calls[str(head.id)] = time.time()
                _save_calls(calls)
                asyncio.create_task(_call_person(head))   # jonli suhbat - fonda
        elif level >= R + (1 if call_person is not None else 0) and level < R + 2 and mins >= call_after and in_hours:
            await _set_level(ob.id, R + 2)
            if not head.is_director:               # boshliqning o'zi haqida boshliqlarga qo'ng'iroq qilinmaydi
                silent.append((head, int(mins)))
    if not silent:
        return {"called": []}
    names = ", ".join(h.full_name for h, _ in silent)
    longest = max(m for _, m in silent)
    dur = f"{longest // 60} soat {longest % 60} daqiqa" if longest >= 60 else f"{longest} daqiqa"
    called = []
    for boss in await directors():
        if not boss.tg_user_id:
            continue
        msg = (f"{address(boss)}, {names} Telegramdan javob bermayapti. Ularga ishlari haqida savol berdim, "
               f"ikki marta eslatdim, lekin {dur}dan beri javob yo'q. Ular bilan o'zingiz gaplashib qo'ysangiz.")
        await send_to_employee(boss, ("📞 " if calls_on else "⚠️ ") + _html.escape(msg), kind="escalation")
        if not calls_on:
            called.append({"to": address(boss), "status": "yozildi (qo'ng'iroqlar o'chirilgan)"})
            continue
        try:
            from app.calls.voice import tts, voice
            audio = await tts(msg, "uz")
            r = await voice.say_and_wait(boss.tg_user_id, audio, ring_timeout=45)
            called.append({"to": address(boss), "status": r.status})
        except Exception as e:  # noqa: BLE001
            called.append({"to": address(boss), "status": f"xato: {e}"})

    return {"called": called, "silent": names}


async def _set_level(onboarding_id: int, level: int) -> None:
    async with session() as db:
        (await db.get(Onboarding, onboarding_id)).nag_level = level


async def _call_person(head: Employee) -> dict:
    """Telegramda javob bermagan odamga qo'ng'iroq qilib, savollarni ovozda so'raydi (erkin suhbat)."""
    import logging
    log = logging.getLogger("onboarding")
    try:
        from app.calls.live import live
        opening = await live.opening_line(head.tg_user_id, head.id,
                                          "Telegramda yozgan savollaringizga javob bo'lmadi, shuning uchun "
                                          "qo'ng'iroq qildim - ishingiz haqida qisqa suhbatlashmoqchiman")
        r = await live.talk(head.tg_user_id, opening, "uz", employee_id=head.id, role="nazoratchi")
        log.info("Qo'ng'iroq %s: %s", head.full_name, r)
        if (r or {}).get("no_audio"):
            from app.services.people import address
            from app.telegram.messenger import send_to_employee
            await send_to_employee(head, f"{address(head)}, hozir qo'ng'iroq qildim, lekin ovozingiz kelmadi "
                                         f"(mikrofon o'chiq bo'lishi mumkin). Savolimga shu yerda yozib yoki ovozli "
                                         f"xabar bilan javob bering, iltimos.", kind="followup", agent="nazoratchi")
        if "Privacy" in str((r or {}).get("detail", "")):
            import time
            calls = _load_calls()           # sozlamasi qo'ng'iroqni to'sadi - bir kun qayta urinmaymiz
            calls[str(head.id)] = time.time() + 22 * 3600
            _save_calls(calls)
            if calls.get(f"privacy_told_{head.id}"):
                return r
            calls[f"privacy_told_{head.id}"] = 1
            _save_calls(calls)
            from app.services.people import address
            from app.telegram.messenger import send
            await send(head.tg_user_id,
                       f"{address(head)}, sizga Telegram orqali qo'ng'iroq qilmoqchi edim, lekin sozlamalaringiz "
                       f"qo'ng'iroqqa ruxsat bermayapti. Iltimos, savolimga shu yerda yozib yoki ovozli xabar bilan "
                       f"javob bering. (Ruxsat berish: Sozlamalar → Maxfiylik → Qo'ng'iroqlar.)",
                       employee_id=head.id, kind="followup", agent="nazoratchi")
        return r
    except Exception:  # noqa: BLE001
        log.exception("qo'ng'iroq xatosi")
        return {"status": "failed"}


async def start_for(employee_id: int, report_chat_id: int | None, boss_names: str) -> int:
    """Bitta odam bilan o'rganish suhbatini boshlash (masalan, katta boshliq bilan)."""
    ob = await start(employee_id, None)
    async with session() as db:
        (await db.get(Onboarding, ob.id)).report_chat_id = report_chat_id
        head = await db.get(Employee, employee_id)
    await kickoff(head, boss_names)
    return ob.id
