from datetime import timedelta

from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook
from sqlalchemy import select

from app.brain.roles import pick_role
from app.brain.tools import Ctx, execute, tools_for
from app.db import now, session
from app.models import AgentActivity, CameraEvent, Order, ProductMovement, Weighing
from app.services import accounting, excel, presence, scale, warehouse
from app.vision.scale_logic import StableWeight, parse_weight


# ------------------------------------------------------------------ tarozi mantig'i
def test_parse_weight_formats():
    assert parse_weight("ST,GS,+0012450kg") == 12450
    assert parse_weight("  12.45 t") == 12450
    assert parse_weight("WT: 830,5 kg") == 830.5
    assert parse_weight("garbage") is None


def test_stable_weight_fires_once_per_vehicle():
    s = StableWeight(min_kg=500, stable_sec=3, tolerance_kg=20)
    out = [s.update(t, kg) for t, kg in [(0, 0), (1, 4000), (2, 8100), (3, 8110), (4, 8105), (5, 8100), (6, 8102)]]
    fired = [x for x in out if x]
    assert len(fired) == 1 and 8090 < fired[0] < 8115
    assert s.update(7, 8101) is None          # hali tarozida - qayta yo'q
    assert s.update(8, 0) is None             # tushib ketdi
    for t in range(9, 14):
        r = s.update(t, 15000)
    assert r == 15000 or s.latched             # keyingi mashina


# ------------------------------------------------------------------ tarozi oqimi
import pytest


@pytest.fixture
def avto(monkeypatch):
    """Ixtiyoriy avtotarozi rejimi (two_pass) ham ishlashini tekshirish uchun."""
    orig = scale.scale_cfg
    monkeypatch.setattr(scale, "scale_cfg", lambda sid: {**orig(sid), "mode": "two_pass", "name": "Avtotarozi"}
                        if sid == "tarozi_1" else orig(sid))


async def test_two_pass_weighing_nets_and_posts(org, dry_log, avto):
    r1 = await scale.reading("tarozi_1", 7200, vehicle="01 a 123 bc")
    assert r1["stage"] == "first"
    r2 = await scale.reading("tarozi_1", 19650, vehicle="01A123BC")
    assert r2["stage"] == "second" and r2["net_kg"] == 12450 and r2["direction"] == "out"
    async with session() as db:
        pm = (await db.execute(select(ProductMovement))).scalars().one()
    assert pm.kind == "out" and pm.weight_kg == 12450 and pm.source == "scale"
    assert any("NETTO: 12.450 t" in text for _, text in dry_log)  # rahbariyat guruhiga
    assert any("📦" in text or "Omborchi" in text for _, text in dry_log)


async def test_scale_ships_matching_order(org, dry_log, avto):
    o = await warehouse.create_order(org["client"], 12000, price_per_kg=30000)
    async with session() as db:
        oo = await db.get(Order, o.id)
        oo.status, oo.vehicle = "loading", "01A123BC"
    await scale.reading("tarozi_1", 7000, vehicle="01A123BC")
    r = await scale.reading("tarozi_1", 19000, vehicle="01A123BC")
    assert r.get("order_shipped")
    assert await accounting.balance(org["client"]) == 12000 * 30000
    async with session() as db:
        assert (await db.get(Order, o.id)).status == "shipped"
    assert any(chat == -100500 and "jo'natildi" in text for chat, text in dry_log)  # mijoz guruhiga


async def test_cart_weighing_subtracts_cart_and_totals(org, dry_log):
    r1 = await scale.reading("tarozi_sex", 492.0)
    r2 = await scale.reading("tarozi_sex", 450.5)
    assert r1["net_kg"] == 450.0 and r1["tare_kg"] == 42 and r1["cart"] == "1"
    assert r2["carts_today"] == 2 and r2["total_today_kg"] == 450.0 + 408.5
    s = await accounting.stats("today")
    assert s["meat_produced_kg"] == 858.5
    assert any("Sof: 408.5 kg" in text and "2 arava" in text for _, text in dry_log)


async def test_manual_weighing_from_telegram_photo(org):
    out, err = await execute(Ctx(chat_id=-100900, media_path=None), "record_weighing", {"weight_kg": 512})
    assert not err, out
    async with session() as db:
        w = (await db.execute(select(Weighing))).scalars().one()
    assert w.source == "telegram" and w.scale_id == "tarozi_sex" and w.net_kg == 470


# ------------------------------------------------------------------ ombor
async def test_stock_and_reservation(org):
    await execute(Ctx(), "record_production", {"kind": "produced", "weight_kg": 5000})
    await execute(Ctx(), "create_order", {"client_id": org["client"], "qty_kg": 4000})
    st = {s["product"]: s for s in await warehouse.stock_levels()}["tovuq go'shti"]
    assert st["stock_kg"] == 5000 and st["reserved_kg"] == 4000 and st["low"]  # min 2000


# ------------------------------------------------------------------ rollar
def test_pick_role():
    assert pick_role("2 mln o'tkazdim, chek", "client", has_media=True) == "buxgalter"
    assert pick_role("ertaga 3 tonna buyurtma", "client") == "omborchi"
    assert pick_role("bugun qancha go'sht chiqdi, statistika") in ("tahlilchi", "omborchi")
    assert pick_role("salom") == "nazoratchi"
    assert pick_role("ok", previous_agent="buxgalter") == "buxgalter"


def test_role_tools_are_scoped():
    names = {t["name"] for t in tools_for("buxgalter")}
    assert "record_payment" in names and "ship_order" not in names and "delegate" in names
    assert "record_weighing" in {t["name"] for t in tools_for("omborchi")}


async def test_delegate_runs_colleague(org, monkeypatch):
    from app.brain import agent
    calls = []

    async def fake_run(trigger, ctx, role=None):
        calls.append((role, ctx.depth))
        return ["ok"]
    monkeypatch.setattr(agent, "run", fake_run)
    out, err = await execute(Ctx(chat_id=1), "delegate", {"to": "omborchi", "message": "nakladnoy bormi?"})
    assert not err and calls == [("omborchi", 1)]
    async with session() as db:
        act = (await db.execute(select(AgentActivity))).scalars().one()
    assert act.state == "message" and act.to_agent == "omborchi"


# ------------------------------------------------------------------ ish joyida bo'lish
async def test_presence_report(org):
    from app.services import vision_events
    # kechagi kun: natija soatga bog'liq bo'lmasin (bugun bo'lsa, kelajakdagi voqealar kesiladi)
    base = (now() - timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0)
    await vision_events.handle({"camera_id": "b", "zone": "buxgalteriya.stol_1", "kind": "desk_present",
                                "ts": base.isoformat()})
    await vision_events.handle({"camera_id": "b", "zone": "buxgalteriya.stol_1", "kind": "desk_absent",
                                "duration_sec": 1200, "ts": (base + timedelta(hours=1, minutes=20)).isoformat()})
    await vision_events.handle({"camera_id": "b", "zone": "buxgalteriya.stol_1", "kind": "desk_present",
                                "ts": (base + timedelta(hours=1, minutes=40)).isoformat()})
    rows = await presence.day_report(base.date())
    me = next(r for r in rows if r["employee_id"] == org["acc"])
    assert me["arrived"] == "09:00" and me["late_min"] == 60 and me["absent_min"] == 40
    assert me["absences"] == 1


# ------------------------------------------------------------------ Excel
async def test_excel_export_has_sheets(org):
    await accounting.add_entry(org["client"], "sale", 10_000_000)
    data = await excel.build("today")
    import io
    wb = load_workbook(io.BytesIO(data))
    assert {"Umumiy", "Qarzdorlar", "Hisob-kitob", "Buyurtmalar", "Ombor qoldig'i", "Ish joyida"} <= set(wb.sheetnames)
    assert wb["Qarzdorlar"]["B2"].value == 10_000_000


async def test_excel_import_clients(org):
    import io
    wb = Workbook()
    ws = wb.active
    ws.append(["Mijoz", "Telefon", "Qarz", "Limit"])
    ws.append(["Vali aka", "+998901112233", 5_000_000, 20_000_000])
    ws.append(["Ali aka", None, 3_000_000, None])
    buf = io.BytesIO()
    wb.save(buf)
    r = await excel.import_clients(buf.getvalue())
    assert r == {"added": 1, "updated": 1}
    found = await accounting.find_client("Vali")
    assert await accounting.balance(found[0].id) == 5_000_000
    assert await accounting.balance(org["client"]) == 3_000_000


# ------------------------------------------------------------------ API
def test_api_pages_and_live():
    from app.api import app
    c = TestClient(app)
    for page in ("/eski/", "/eski/office", "/eski/kameralar", "/eski/tarozi", "/eski/markaz", "/eski/sozlash"):
        assert c.get(page).status_code == 200
    h = {"Authorization": "Bearer test"}
    r = c.post("/api/vision/live/bux", headers=h, files={"frame": ("f.jpg", b"\xff\xd8jpeg", "image/jpeg")},
               data={"state": '{"desks": [{"zone": "z1", "occupied": false, "away_min": 12}]}'})
    assert r.status_code == 200
    assert c.get("/api/vision/live/bux.jpg?token=test").content == b"\xff\xd8jpeg"
    cams = c.get("/api/cameras", headers=h).json()
    assert cams["cameras"][0]["desks"][0]["away_min"] == 12
    office = c.get("/api/office", headers=h).json()
    assert len(office["agents"]) == 5
    r = c.post("/api/scale/reading", headers=h, data={"scale_id": "tarozi_sex", "weight_kg": "420"},
               files={"photo": ("s.jpg", b"\xff\xd8x", "image/jpeg")})
    assert r.status_code == 200 and r.json()["net_kg"] == 378
    w = c.get("/api/weighings", headers=h).json()
    assert w["today"]["produced_kg"] == 378 and w["weighings"][0]["photo"]
    assert c.get("/api/export.xlsx", headers=h).status_code == 200


async def test_camera_event_activity_logged(org):
    from app.services import vision_events
    await vision_events.handle({"camera_id": "dokon", "kind": "visitor_in", "count": 7})
    async with session() as db:
        acts = (await db.execute(select(AgentActivity))).scalars().all()
        evs = (await db.execute(select(CameraEvent))).scalars().all()
    assert acts and acts[0].agent == "kuzatuvchi" and evs
