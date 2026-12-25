import json

from app.db import session
from app.models import Department, Employee, Onboarding, ReportSchedule
from app.services import onboarding


async def test_full_onboarding_flow_renames_department_and_creates_reports():
    emp_id = await onboarding.register_provisional(777, "Zufarjon Tursunboyev", None)
    async with session() as db:
        e = await db.get(Employee, emp_id)
        assert e.is_head and e.position == "aniqlanmoqda" and e.tg_user_id == 777
    ob = await onboarding.start(emp_id, None)
    assert (await onboarding.start(emp_id, None)).id == ob.id          # ikkinchi marta - o'sha suhbat
    r = await onboarding.save_answer(ob.id, "kim", "So'yish sexi boshlig'i")
    assert r["saved"] and not any(x.startswith("kim:") for x in r["remaining_topics"])
    async with session() as db:
        head = await db.get(Employee, emp_id)
        dep = await db.get(Department, head.department_id)
    ctx = onboarding.context_text(await onboarding.active_for(emp_id), head, dep)
    assert "So'yish sexi boshlig'i" in ctx and "Qolgan mavzular" in ctx

    res = await onboarding.finish(ob.id, "## So'yish sexi\nKuniga 4-5 tonna.", "Kunlik so'yilgan kg - rahbariyatga",
                                  [{"employee": "Zufarjon", "title": "So'yilgan go'sht hisoboti", "due_time": "17:00"}],
                                  [{"full_name": "Anvar Karimov", "position": "so'yuvchi"}],
                                  department_name="So'yish sexi", position="Sex boshlig'i")
    assert res == {"ok": True, "department": "So'yish sexi", "employees_added": 1, "reports_created": 1}
    async with session() as db:
        head = await db.get(Employee, emp_id)
        assert head.position == "Sex boshlig'i"
        assert (await db.get(Onboarding, ob.id)).status == "done"
        sch = (await db.execute(__import__("sqlalchemy").select(ReportSchedule))).scalars().one()
        assert sch.due_time == "17:00" and sch.employee_id == emp_id
    know = await onboarding.knowledge_text()
    assert "So'yish sexi" in know and "rahbariyatga" in know
    assert await onboarding.active_for(emp_id) is None


async def test_onboarding_merges_into_existing_department():
    async with session() as db:
        db.add(Department(name="Buxgalteriya"))
    emp_id = await onboarding.register_provisional(778, "Rashid", None)
    ob = await onboarding.start(emp_id, None)
    await onboarding.finish(ob.id, "profil", None, [], [], department_name="buxgalteriya")
    async with session() as db:
        head = await db.get(Employee, emp_id)
        dep = await db.get(Department, head.department_id)
        names = [d.name for d in (await db.execute(__import__("sqlalchemy").select(Department))).scalars()]
    assert dep.name == "Buxgalteriya" and dep.head_id == emp_id and not any(n.startswith("Aniqlanmoqda") for n in names)


async def test_kickoff_trigger_asks_department_first_for_unknown():
    e = Employee(full_name="Diyorbek", position="aniqlanmoqda")
    t = onboarding.kickoff_trigger("Asadbek aka va Xurshid aka", e, dep_known=False)
    assert "qaysi bo'limda ishlaysiz" in t and "Asadbek aka va Xurshid aka" in t


async def test_silent_head_reminded_twice_then_both_bosses_called(dry_log, monkeypatch):
    from datetime import timedelta
    from types import SimpleNamespace

    from app import config
    from app.calls import voice as voice_mod
    from app.db import now
    from app.models import OutboundMessage
    from app.seed import upsert_employee

    pol = dict(config.policy())
    pol["onboarding"] = {"remind_after_min": [30, 60], "call_bosses_after_min": 90, "call_hours": "00:00-23:59"}
    monkeypatch.setattr(config, "policy", lambda: pol)
    calls = []

    async def fake_tts(text, lang="uz"):
        calls.append(("tts", text))
        return "/tmp/x.mp3"

    async def fake_call(uid, audio, ring_timeout=45):
        calls.append(("call", uid))
        return SimpleNamespace(status="answered")
    monkeypatch.setattr(voice_mod, "tts", fake_tts)
    monkeypatch.setattr(voice_mod.voice, "say_and_wait", fake_call)

    for name, uid, addr in [("Asadbek", 871, "Asadbek aka"), ("Xurshid", 555, "Xurshid aka")]:
        eid = await upsert_employee({"full_name": name, "is_director": True, "tg_user_id": uid})
        async with session() as db:
            (await db.get(Employee, eid)).address_as = addr
    emp_id = await onboarding.register_provisional(999, "Diyorbek", None)
    await onboarding.start(emp_id, None)
    async with session() as db:
        om = OutboundMessage(tg_chat_id=999, tg_message_id=11, via="userbot", employee_id=emp_id,
                             text="Birinchi savol", sent_at=now() - timedelta(minutes=35), resolved=True)
        db.add(om)
        await db.flush()
        om_id = om.id

    async def age(minutes):
        async with session() as db:
            (await db.get(OutboundMessage, om_id)).sent_at = now() - timedelta(minutes=minutes)

    await onboarding.check_silence()                       # 35 daq - 1-eslatma
    assert sum(1 for c, _ in dry_log if c == 999) == 1 and not calls
    await age(65)
    await onboarding.check_silence()                       # 65 daq - 2-eslatma
    assert sum(1 for c, _ in dry_log if c == 999) == 2 and not calls
    await age(95)
    r = await onboarding.check_silence()                   # 95 daq - ikkala boshliqqa qo'ng'iroq
    assert [c for c in calls if c[0] == "call"] == [("call", 871), ("call", 555)]
    assert any("Asadbek aka, Diyorbek Telegramdan javob bermayapti" in t for k, t in calls if k == "tts")
    assert any(c == 555 and "Xurshid aka" in t for c, t in dry_log)
    await onboarding.check_silence()                       # qayta qo'ng'iroq qilinmaydi
    assert len([c for c in calls if c[0] == "call"]) == 2 and r["silent"] == "Diyorbek"


async def test_finish_posts_intro_to_group(dry_log):
    from types import SimpleNamespace

    from app.brain.tools import Ctx, execute
    emp_id = await onboarding.register_provisional(321, "Zair", None)
    ob = await onboarding.start(emp_id, None)
    async with session() as db:
        (await db.get(Onboarding, ob.id)).report_chat_id = -5483347876
        sender = await db.get(Employee, emp_id)
    out, err = await execute(Ctx(chat_id=321, sender=sender), "finish_onboarding",
                             {"onboarding_id": ob.id, "profile": "profil", "department_name": "Ombor",
                              "intro": "Zair - ombor mudiri, go'sht kirim-chiqimini yuritadi."})
    assert not err, out
    assert any(c == -5483347876 and "Zair bilan tanishdim" in t and "ombor mudiri" in t for c, t in dry_log)
    _ = SimpleNamespace



async def test_test_mode_calls_silent_person_then_bosses(dry_log, monkeypatch):
    """Test rejimi: 5 daqiqa - odamning o'ziga qo'ng'iroq; 15 daqiqa - boshliqlarga."""
    from datetime import timedelta
    from types import SimpleNamespace

    from app import config
    from app.calls import voice as voice_mod
    from app.db import now
    from app.models import OutboundMessage
    from app.seed import upsert_employee

    pol = dict(config.policy())
    pol["onboarding"] = {"remind_after_min": [], "call_person_after_min": 5, "call_bosses_after_min": 15,
                         "call_hours": "00:00-23:59"}
    monkeypatch.setattr(config, "policy", lambda: pol)
    person_calls, boss_calls = [], []

    async def fake_person(head):
        person_calls.append(head.full_name)
        return {"status": "missed"}

    async def fake_tts(text, lang="uz"):
        return "/tmp/x.mp3"

    async def fake_say(uid, audio, ring_timeout=45):
        boss_calls.append(uid)
        return SimpleNamespace(status="answered")
    monkeypatch.setattr(onboarding, "_call_person", fake_person)
    monkeypatch.setattr(voice_mod, "tts", fake_tts)
    monkeypatch.setattr(voice_mod.voice, "say_and_wait", fake_say)
    await upsert_employee({"full_name": "Asadbek", "is_director": True, "tg_user_id": 871})
    emp_id = await onboarding.register_provisional(444, "Rashid", None)
    await onboarding.start(emp_id, None)
    async with session() as db:
        om = OutboundMessage(tg_chat_id=444, tg_message_id=9, via="userbot", employee_id=emp_id, text="savol",
                             sent_at=now() - timedelta(minutes=6), resolved=True)
        db.add(om)
        await db.flush()
        om_id = om.id
    await onboarding.check_silence()
    import asyncio
    await asyncio.sleep(0.05)                       # fondagi qo'ng'iroq vazifasi
    assert person_calls == ["Rashid"] and boss_calls == []
    await onboarding.check_silence()                # 6 daqiqa - qayta qo'ng'iroq yo'q
    await asyncio.sleep(0.05)
    assert person_calls == ["Rashid"]
    async with session() as db:
        (await db.get(OutboundMessage, om_id)).sent_at = now() - timedelta(minutes=16)
    await onboarding.check_silence()
    assert boss_calls == [871]


async def test_director_silence_does_not_call_bosses_about_himself(monkeypatch):
    from datetime import timedelta

    from app import config
    from app.db import now
    from app.models import OutboundMessage
    from app.seed import upsert_employee
    pol = dict(config.policy())
    pol["onboarding"] = {"remind_after_min": [], "call_person_after_min": None, "call_bosses_after_min": 15,
                         "call_hours": "00:00-23:59"}
    monkeypatch.setattr(config, "policy", lambda: pol)
    x = await upsert_employee({"full_name": "Xurshid", "is_director": True, "tg_user_id": 555})
    await onboarding.start(x, None)
    async with session() as db:
        db.add(OutboundMessage(tg_chat_id=555, tg_message_id=3, via="userbot", employee_id=x, text="savol",
                               sent_at=now() - timedelta(minutes=30), resolved=True))
    r = await onboarding.check_silence()
    assert r == {"called": []}


async def test_voice_ctx_reply_is_spoken_not_sent(dry_log):
    from app.brain.tools import Ctx, execute
    ctx = Ctx(chat_id=777, voice=True)
    out, err = await execute(ctx, "reply", {"text": "Assalomu alaykum, <b>Xurshid aka</b>!"})
    assert not err and ctx.sent == ["Assalomu alaykum, Xurshid aka!"] and dry_log == []
