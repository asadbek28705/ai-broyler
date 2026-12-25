from fastapi.testclient import TestClient

from app.auth import service


async def test_password_hash_and_login():
    await service.create_user("Boshliq", "kuchli-parol-1", "Rustam", role="boss")
    assert await service.login("boshliq", "noto'g'ri-parol") is None
    token, u = await service.login("BOSHLIQ", "kuchli-parol-1")
    assert u.role == "boss"
    assert (await service.user_by_token(token)).id == u.id
    await service.logout(token)
    assert await service.user_by_token(token) is None


async def test_short_password_rejected():
    import pytest
    with pytest.raises(ValueError):
        await service.create_user("x", "123", "X")


def test_api_requires_login_and_roles():
    from app.api import app
    c = TestClient(app)
    assert c.get("/api/dashboard").status_code == 401                         # kirmagan
    assert c.post("/api/auth/login", json={"username": "a", "password": "b"}).status_code == 401


async def test_cookie_session_flow():
    from app.api import app
    await service.create_user("kuzat", "kuzatuv-parol", "Ko'ruvchi", role="viewer")
    await service.create_user("boss2", "boshliq-parol", "Boshliq", role="boss", lang="ru")
    c = TestClient(app)
    r = c.post("/api/auth/login", json={"username": "kuzat", "password": "kuzatuv-parol"})
    assert r.status_code == 200 and "sid" in r.cookies
    assert c.get("/api/auth/me").json()["role"] == "viewer"
    assert c.get("/api/dashboard").status_code == 200                          # o'qish mumkin
    assert c.post("/api/import/clients", files={"file": ("a.xlsx", b"x")}).status_code == 403  # o'zgartirish - yo'q
    assert c.get("/api/setup/status").status_code == 403
    c.post("/api/auth/logout")
    assert c.get("/api/auth/me").status_code == 401
    c2 = TestClient(app)
    c2.post("/api/auth/login", json={"username": "boss2", "password": "boshliq-parol"})
    assert c2.get("/api/auth/me").json()["lang"] == "ru"
    assert c2.get("/api/setup/status").status_code == 200
    assert c2.post("/api/vision/event", json={"camera_id": "x", "kind": "visitor_in"}).status_code == 401  # faqat mashina


async def test_stream_new_events_since_connect():
    from app.brain.roles import activity
    from app.stream import _max_ids, _new_events
    last = await _max_ids()
    await activity("tool", "to'lovni yozdi: 2 000 000 so'm", agent="buxgalter")
    await activity("idle", None, agent="buxgalter")
    ev = await _new_events(last)
    assert [k for k, _ in ev] == ["activity"] and ev[0][1]["agent"] == "buxgalter"
    assert await _new_events(last) == []   # qayta yuborilmaydi


async def test_allowlist_ignores_personal_chats(org, monkeypatch):
    """Shaxsiy akkaunt: oila/do'stlar chati va yoqilmagan guruhlar o'qilmaydi va saqlanmaydi."""
    from sqlalchemy import func, select

    from app import router
    from app.db import session
    from app.models import Chat, InboundMessage

    ran = []

    async def fake_run(trigger, ctx, role=None):
        ran.append(ctx.chat_id)
        return []
    monkeypatch.setattr(router.agent, "run", fake_run)

    async def count():
        async with session() as db:
            return (await db.execute(select(func.count(InboundMessage.id)))).scalar_one()

    # 1) do'stdan shaxsiy xabar (xodim emas) - tegilmaydi
    await router.handle(router.Incoming(tg_chat_id=777, tg_message_id=1, tg_user_id=777, sender_name="Do'st",
                                        text="salom, qalaysan?", is_private=True))
    # 2) yoqilmagan guruh - tegilmaydi
    await router.handle(router.Incoming(tg_chat_id=-100555, tg_message_id=2, tg_user_id=3, sender_name="X",
                                        text="topshiriq qachon?", chat_title="Oila guruhi"))
    assert await count() == 0 and ran == []
    assert not await router.is_allowed(-100555, 3, False)

    # 3) xodim shaxsiy yozsa - ishlaydi
    await router.handle(router.Incoming(tg_chat_id=3, tg_message_id=3, tg_user_id=3, sender_name="Aziza",
                                        text="kasal bo'lib qoldim", is_private=True))
    # 4) yoqilgan ish guruhi - ishlaydi
    async with session() as db:
        db.add(Chat(tg_chat_id=-100600, kind="department", title="Buxgalteriya", enabled=True))
    await router.handle(router.Incoming(tg_chat_id=-100600, tg_message_id=4, tg_user_id=3, sender_name="Aziza",
                                        text="hisobot tashladim"))
    assert await count() == 2 and ran == [3, -100600]


async def test_watchdog_reconnects_dropped_telegram():
    from app import runtime

    class FakeClient:
        def __init__(self):
            self.connected, self.connects = False, 0

        def is_connected(self):
            return self.connected

        async def connect(self):
            self.connects += 1
            self.connected = True

        async def is_user_authorized(self):
            return True

        async def get_me(self):
            return object()

    c = FakeClient()
    assert await runtime.ensure_userbot_connected(c) is True     # uzilgan -> qayta ulandi
    assert c.connects == 1 and runtime.state["userbot_online"]
    assert await runtime.ensure_userbot_connected(c) is True     # ulangan -> tegilmaydi
    assert c.connects == 1

    class Broken(FakeClient):
        async def connect(self):
            raise OSError("Can't assign requested address")
    assert await runtime.ensure_userbot_connected(Broken()) is False
    assert "assign" in runtime.state["last_error"]


async def test_two_bosses_both_get_escalation_with_address(dry_log):
    from app.seed import upsert_employee
    from app.services import escalation
    from app.db import session
    from app.models import Employee
    a = await upsert_employee({"full_name": "Asadbek", "is_director": True, "tg_user_id": 871})
    x = await upsert_employee({"full_name": "Xurshid Ergashev", "is_director": True, "tg_user_id": 555})
    async with session() as db:
        (await db.get(Employee, a)).address_as = "Asadbek aka"
        (await db.get(Employee, x)).address_as = "Xurshid aka"
    await escalation.escalate("suspicious", "Sovutgichda kechasi odam", ref_type="camera_event", ref_id=1)
    to = {chat: text for chat, text in dry_log}
    assert to[871].startswith("🧭 <b>Nazoratchi</b>\nAsadbek aka,") and "Xurshid aka," in to[555]
