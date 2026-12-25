from datetime import timedelta
from types import SimpleNamespace

from sqlalchemy import select

from app.brain.tools import Ctx, execute
from app.db import now, session
from app.models import AbsenceCase, Escalation, OutboundMessage, Task
from app.services import accounting, excuses, followup, vision_events
from app.telegram.messenger import send
from app.vision.geometry import LineCounter, ZoneTimer, in_time_range, point_in_polygon


# ------------------------------------------------------------------ geometriya
def test_line_counter_counts_once_per_direction():
    lc = LineCounter(((0, 5), (10, 5)), in_sign=1)
    assert lc.update(1, (5, 2)) is None
    assert lc.update(1, (5, 8)) == "in"
    assert lc.update(1, (5, 2)) == "out"
    assert lc.update(1, (5, 8)) is None or lc.ins == 2
    assert lc.update(2, (3, 1)) is None
    assert lc.update(2, (3, 9)) == "in"


def test_zone_timer_absent_then_present():
    z = ZoneTimer(absent_after_sec=60, present_after_sec=5)
    assert z.update(True, 0) is None
    assert z.update(True, 6) == "present"  # ishga keldi
    assert z.update(False, 30) is None
    assert z.update(False, 70) == "absent"
    assert z.update(True, 80) is None
    assert z.update(True, 86) == "present"


def test_polygon_and_time_range():
    sq = [(0, 0), (10, 0), (10, 10), (0, 10)]
    assert point_in_polygon((5, 5), sq) and not point_in_polygon((15, 5), sq)
    assert in_time_range("23:00", "19:00-07:00") and in_time_range("03:00", "19:00-07:00")
    assert not in_time_range("12:00", "19:00-07:00")


# ------------------------------------------------------------------ buxgalteriya
async def test_debt_10m_minus_2m_leaves_8m(org, dry_log):
    cid = org["client"]
    await accounting.add_entry(cid, "sale", 10_000_000)
    ctx = Ctx(chat_id=-100777)  # hisobot guruhidan yuborildi
    out, err = await execute(ctx, "record_payment", {"client_id": cid, "amount": 2_000_000, "notify_client": True})
    assert not err, out
    assert await accounting.balance(cid) == 8_000_000
    # mijoz guruhiga yozildi
    assert any(chat == -100500 and "8 000 000 so'm" in text for chat, text in dry_log)


def test_fmt_sum():
    assert accounting.fmt_sum(12500000) == "12 500 000 so'm"


# ------------------------------------------------------------------ uzrlar
async def test_excuse_policy(org):
    ok = await excuses.register(org["acc"], "illness", "isitmam bor")
    bad = await excuses.register(org["acc"], "personal_business", "ishim chiqib qoldi")
    assert ok["accepted"] is True
    assert bad["accepted"] is False and "QABUL QILINMADI" in bad["instruction"]


# ------------------------------------------------------------------ javob bermaslik -> eskalatsiya
async def test_no_reply_escalates_to_head(org, dry_log):
    om = await send(3, "Kassa hisobotini yuboring", employee_id=org["acc"], requires_reply=True)
    for _ in range(3):
        async with session() as db:
            (await db.get(OutboundMessage, om.id)).next_check_at = now() - timedelta(minutes=1)
        await followup.check_outbound()
    async with session() as db:
        esc = (await db.execute(select(Escalation))).scalars().all()
    assert len(esc) == 1 and esc[0].kind == "no_reply" and esc[0].head_id == org["head"]
    # boshliqqa (tg 2) xabar ketdi
    assert any(chat == 2 and "javob" in text.lower() for chat, text in dry_log)


async def test_reply_closes_followup(org):
    om = await send(3, "Topshiriq nima bo'ldi?", employee_id=org["acc"], requires_reply=True)
    await followup.mark_replied(3, org["acc"], None)
    async with session() as db:
        m = await db.get(OutboundMessage, om.id)
    assert m.resolved and m.replied_at


# ------------------------------------------------------------------ topshiriq
async def test_create_task_and_checkin(org, dry_log):
    ctx = Ctx(chat_id=2, sender=SimpleNamespace(id=org["head"]))
    out, err = await execute(ctx, "create_task", {"assignee_id": org["acc"], "title": "Akt sverka tayyorlash",
                                                  "checkin_minutes": 60})
    assert not err, out
    async with session() as db:
        t = (await db.execute(select(Task))).scalars().one()
        t.next_checkin_at = now() - timedelta(minutes=1)
    await followup.check_tasks()
    assert any("nima bo'ldi" in text for _, text in dry_log)


# ------------------------------------------------------------------ kamera
async def test_desk_absent_asks_employee(org, dry_log):
    await vision_events.handle({"camera_id": "buxgalteriya", "zone": "buxgalteriya.stol_1",
                                "kind": "desk_absent", "duration_sec": 1500,
                                "ts": now().replace(hour=11).isoformat()})
    async with session() as db:
        case = (await db.execute(select(AbsenceCase))).scalars().one()
    assert case.asked and case.employee_id == org["acc"]
    assert any(chat == 3 and "Qayerdasiz" in text for chat, text in dry_log)


async def test_declared_absence_not_asked(org, dry_log):
    await execute(Ctx(), "explain_absence", {"employee_id": org["acc"], "reason": "bankka ketdim",
                                             "category": "company_business"})
    await vision_events.handle({"camera_id": "buxgalteriya", "zone": "buxgalteriya.stol_1",
                                "kind": "desk_absent", "duration_sec": 1500,
                                "ts": now().replace(hour=11).isoformat()})
    assert not any("Qayerdasiz" in text for _, text in dry_log)


async def test_vehicle_without_document_is_suspicious(org, dry_log):
    await vision_events.handle({"camera_id": "ombor_darvoza", "zone": "darvoza", "kind": "vehicle_out",
                                "severity": "warn"})
    async with session() as db:
        esc = (await db.execute(select(Escalation))).scalars().all()
    assert esc and esc[0].kind == "suspicious"
    assert any(chat == -100900 for chat, _ in dry_log)  # rahbariyat guruhiga


async def test_vehicle_with_document_ok(org):
    await execute(Ctx(), "record_production", {"kind": "out", "weight_kg": 3200, "vehicle": "01A123BC"})
    await vision_events.handle({"camera_id": "ombor_darvoza", "zone": "darvoza", "kind": "vehicle_out"})
    async with session() as db:
        assert not (await db.execute(select(Escalation))).scalars().all()


async def test_stats(org):
    await execute(Ctx(), "record_production", {"kind": "produced", "weight_kg": 5400})
    await execute(Ctx(), "record_production", {"kind": "out", "weight_kg": 3200})
    await vision_events.handle({"camera_id": "dokon", "kind": "visitor_in", "count": 40})
    await execute(Ctx(), "record_shop_sale", {"product": "tovuq", "amount": 500000, "weight_kg": 10})
    s = await accounting.stats("today")
    assert s["meat_produced_t"] == 5.4 and s["meat_out_t"] == 3.2
    assert s["shop_visitors"] == 40 and s["shop_conversion_pct"] == 2.5


# ------------------------------------------------------------------ agent sikli (soxta Claude bilan)
class _FakeMessages:
    def __init__(self, script):
        self.script = script
        self.calls = []

    async def create(self, **kw):
        self.calls.append(kw)
        return self.script.pop(0)


def _block(**kw):
    return SimpleNamespace(**kw)


async def test_agent_loop_records_payment_from_cheque(org, dry_log, monkeypatch):
    from app.brain import agent
    from app.config import settings
    monkeypatch.setattr(settings(), "anthropic_api_key", "sk-ant-test")

    cid = org["client"]
    await accounting.add_entry(cid, "sale", 10_000_000)
    script = [
        SimpleNamespace(stop_reason="tool_use", content=[
            _block(type="tool_use", id="t1", name="record_payment",
                   input={"client_id": cid, "amount": 2_000_000, "notify_client": False})]),
        SimpleNamespace(stop_reason="tool_use", content=[
            _block(type="tool_use", id="t2", name="reply",
                   input={"text": "✅ 2 000 000 so'm qabul qilindi. Qolgan qarz: 8 000 000 so'm"})]),
        SimpleNamespace(stop_reason="end_turn", content=[_block(type="text", text="done")]),
    ]
    fake = _FakeMessages(script)
    monkeypatch.setattr(agent, "client", lambda: SimpleNamespace(beta=SimpleNamespace(messages=fake)))
    sent = await agent.run("Mijoz chek tashladi", Ctx(chat_id=-100500, reply_to=10))
    assert await accounting.balance(cid) == 8_000_000
    assert sent and "8 000 000" in sent[0]
    first = fake.calls[0]
    assert first["model"] == settings().llm_model and first["fallbacks"] == "default"
    assert first["tools"][-1]["cache_control"]["type"] == "ephemeral"



async def test_agent_says_ai_unavailable_instead_of_silence(org, dry_log, monkeypatch):
    """Claude kaliti yo'q - rahbarga sababini aytadi; oddiy xodimga texnik xato ko'rsatilmaydi."""
    from app.brain import agent
    from app.config import settings
    from app.models import Employee
    monkeypatch.setattr(settings(), "anthropic_api_key", None)
    boss = Employee(id=901, full_name="Boshliq", is_director=True)
    await agent.run("bugun yig'ilish bor hammaga xabar ber", Ctx(chat_id=1, reply_to=5, sender=boss))
    assert any(chat == 1 and "kaliti hali kiritilmagan" in text for chat, text in dry_log)
    worker = Employee(id=902, full_name="Xodim")
    await agent.run("salom", Ctx(chat_id=2, reply_to=6, sender=worker))
    assert not any(chat == 2 for chat, _ in dry_log)


def test_report_digest_text_flags_issues():
    from app.services.report_notify import build_text, has_issue
    items = [
        {"title": "Chakana savdo", "totals": {"Jami kg": 2310.3, "Jami summa": 52870650}, "check": "Tekshirildi: to'g'ri"},
        {"title": "Kirim pullar", "totals": {"Jami": 362055650}, "check": "Diqqat: sarlavhada sana 24.12, yangilanmagan"},
    ]
    t = build_text(None, "Go'sht ombori", items)
    assert "52 870 650" in t and "2 310,3" in t
    assert "Kamchilik" in t and "Kirim pullar" in t
    assert not has_issue("Tekshirildi: to'g'ri")


def test_report_issue_negations():
    from app.services.report_notify import has_issue
    assert not has_issue("Tekshirildi, farq yo'q, xato topilmadi")
    assert has_issue("Ravshan Chust: farq 400 so'm")


async def test_quiet_hours_queue(monkeypatch):
    from datetime import datetime

    from app.services import quiet
    from app.telegram import messenger
    monkeypatch.setattr(quiet, "is_quiet", lambda t=None: True)
    om = await messenger.send(-100123, "eslatma", kind="followup")
    assert om.via == "queued"
    assert len(quiet._load()) == 1
    # shaxsiy chatda yozgan odamga javob darhol ketadi (navbatga tushmaydi)
    om2 = await messenger.send(555, "javob", kind="chat")
    assert om2.via != "queued"
    assert len(quiet._load()) == 1


def test_quiet_window_logic():
    from datetime import datetime

    from app.services.quiet import in_window
    a, b = 0, 8 * 60
    assert in_window(datetime(2026, 12, 25, 1, 30), a, b)
    assert in_window(datetime(2026, 12, 25, 0, 0), a, b)
    assert not in_window(datetime(2026, 12, 25, 8, 0), a, b)
    assert not in_window(datetime(2026, 12, 25, 23, 59), a, b)
    assert in_window(datetime(2026, 12, 25, 23, 30), 22 * 60, 7 * 60)   # yarim tundan o'tadigan oraliq


def test_name_norm_cyrillic_variants():
    from app.services.people import _norm_words
    assert _norm_words("Яндашев Қахрамон") & _norm_words("Qahramon")
    assert _norm_words("Қаҳрамон") == _norm_words("Qaxramon")


def test_report_digest_array_totals():
    from app.services.report_notify import build_text
    items = [{"title": "Go'sht ombori harakati", "check": "to'g'ri",
              "columns": ["Mahsulot", "Kun boshiga kg", "Kirim kg", "Chiqim kg", "Kun oxiriga kg"],
              "totals": {"JAMI": [92559.5, 21637.4, 21137.2, 93059.7]}}]
    t = build_text(None, None, items)
    assert "Kun boshiga kg: 92 559,5" in t and "Kun oxiriga kg: 93 059,7" in t


def test_ack_detection():
    from app.router import is_ack
    for t in ["Xo'p", "ХОП", "rahmat!", "ok 👍", "Тушундим", "хоп рахмат"]:
        assert is_ack(t), t
    for t in ["Xo'p, lekin ertaga 3 tonna kam keladi", "nechta?", "", "hisobotni yubordim"]:
        assert not is_ack(t), t


def test_phone_from_knowledge_and_signature_strip():
    from app.services.people import phone_from_texts
    txt = ["- Katyol ishchisi: Abduraxmonov Abduraxmon, +998933402866\n- Boshqa: Alisher Valiyev 90 123 45 67"]
    assert phone_from_texts("Abduraxmonov Abduraxmon", txt) == "+998933402866"
    assert phone_from_texts("Valiyev Alisher", txt) == "+998901234567"
    from app.telegram.messenger import _strip_signatures
    from app.brain.roles import signature
    assert _strip_signatures(f"{signature('nazoratchi')}\n{signature('nazoratchi')}\nSalom") == "Salom"


def test_phone_single_word_name_not_guessed():
    from app.services.people import phone_from_texts
    assert phone_from_texts("Asadbek", ["Asadbek aka so'radi: Abduraxmonov Abduraxmon, +998933402866"]) is None
