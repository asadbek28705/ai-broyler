"""Namoyish rejimi: bazani namunaviy ma'lumot bilan to'ldiradi va jonli kamera kadrlarini taqlid qiladi.

    python -m app.demo            # server ishlab turgan bo'lishi kerak (python -m app.main)
Haqiqiy ishga tushirishda ISHLATILMAYDI.
"""
from __future__ import annotations

import asyncio
import random
from datetime import timedelta


from app.config import settings
from app.db import init_db, now, session
from app.models import (
    AbsenceCase, AgentActivity, CameraEvent, Chat, Client, Escalation, Order, ShopSale, Task,
)
from app.seed import upsert_employee
from app.services import accounting

BASE = f"http://127.0.0.1:{settings().api_port}"
H = {"Authorization": f"Bearer {settings().api_token}"}


async def seed() -> dict:
    await init_db()
    E = {}
    for e in [
        dict(full_name="Rustam Xolmatov", position="Direktor", department="Rahbariyat", is_director=True, tg_user_id=1001),
        dict(full_name="Gulnora Saidova", position="Bosh buxgalter", department="Buxgalteriya", is_head=True, tg_user_id=1002),
        dict(full_name="Aziza Karimova", position="Buxgalter", department="Buxgalteriya", tg_user_id=1003, desk_zone="buxgalteriya.stol_1"),
        dict(full_name="Dilshod Rahimov", position="Kassir", department="Buxgalteriya", tg_user_id=1004, desk_zone="buxgalteriya.stol_2"),
        dict(full_name="Sardor Yusupov", position="Hisobchi", department="Buxgalteriya", tg_user_id=1005, desk_zone="buxgalteriya.stol_3"),
        dict(full_name="Bekzod Toshev", position="Sex boshlig'i", department="So'yish sexi", is_head=True, tg_user_id=1006),
        dict(full_name="Jasur Olimov", position="Omborchi", department="Ombor va logistika", is_head=True, tg_user_id=1007),
        dict(full_name="Malika Ergasheva", position="Sotuvchi", department="Do'kon", tg_user_id=1008),
    ]:
        E[e["full_name"].split()[0]] = await upsert_employee(e)

    C = {}
    async with session() as db:
        for name, chat, limit in [("Ali aka (Chilonzor bozori)", -1003001, 20e6), ("Vali Market", -1003002, 30e6),
                                  ("Oqtepa Lavash", -1003003, 50e6), ("Safia restoran", -1003004, 15e6),
                                  ("Korzinka Yunusobod", -1003005, 80e6)]:
            c = Client(name=name, tg_chat_id=chat, credit_limit=limit)
            db.add(c)
            await db.flush()
            C[name.split()[0]] = c.id
            db.add(Chat(tg_chat_id=chat, kind="client", title=name, client_id=c.id, enabled=True))
        db.add(Chat(tg_chat_id=-1004001, kind="management", title="Rahbariyat", enabled=True))
        db.add(Chat(tg_chat_id=-1004002, kind="scale", title="Tarozi", enabled=True))

    for k, debt, paid in [("Ali", 10e6, 2e6), ("Vali", 18.5e6, 6e6), ("Oqtepa", 42e6, 20e6), ("Safia", 16.2e6, 0),
                          ("Korzinka", 64e6, 64e6)]:
        await accounting.add_entry(C[k], "sale", debt, product="tovuq go'shti", note="Boshlang'ich qoldiq")
        if paid:
            await accounting.add_entry(C[k], "payment", paid, note="Chek (Telegram)")

    today = now().replace(hour=0, minute=0, second=0, microsecond=0)
    async with session() as db:
        from app.models import ProductMovement
        for h, kg in [(10, 3200), (13, 2450), (16, 2850)]:
            db.add(ProductMovement(ts=today + timedelta(hours=h, minutes=20), kind="out", weight_kg=kg, source="manual",
                                   document_no=f"N-{h}"))
        db.add(ProductMovement(ts=today + timedelta(hours=12), kind="waste", weight_kg=86))
        for i in range(37):
            db.add(ShopSale(ts=today + timedelta(hours=8, minutes=17 * i), product="tovuq go'shti",
                            weight_kg=round(random.uniform(1, 6), 1), amount=random.choice([65, 98, 130, 195, 260]) * 1000))
        for h in range(8, min(20, now().hour + 1)):
            db.add(CameraEvent(ts=today + timedelta(hours=h, minutes=30), camera_id="dokon_eshik", zone="dokon",
                               kind="visitor_in", count=random.randint(5, 13)))
        # ish joyida: Aziza 08:02 keldi, Dilshod 08:41 (kechikdi), Sardor hozir 12 daqiqa yo'q
        for name, arr in [("Dilshod", 41), ("Sardor", 5)]:
            db.add(CameraEvent(ts=today + timedelta(hours=8, minutes=arr), camera_id="buxgalteriya",
                               zone=f"buxgalteriya.stol_{['Aziza','Dilshod','Sardor'].index(name)+1}",
                               kind="desk_present", employee_id=E[name]))
        db.add(AbsenceCase(employee_id=E["Aziza"], started_at=today + timedelta(hours=11), ended_at=today + timedelta(hours=11, minutes=35),
                           declared_reason="Bankka hujjat topshirishga ketdim", accepted=True, asked=True))
        db.add(AbsenceCase(employee_id=E["Dilshod"], started_at=today + timedelta(hours=14, minutes=10),
                           ended_at=today + timedelta(hours=14, minutes=58), asked=True))
        db.add(AbsenceCase(employee_id=E["Sardor"], started_at=now() - timedelta(minutes=12), asked=True))
        db.add(CameraEvent(ts=today + timedelta(hours=2, minutes=14), camera_id="ombor_darvoza", zone="sovutgich",
                           kind="restricted_zone", severity="alert", details="1 kishi ruxsatsiz vaqtda zonada"))

        db.add(Task(title="Oqtepa Lavash bilan akt sverka", assignee_id=E["Aziza"], created_by_id=E["Gulnora"],
                    status="in_progress", due_at=today + timedelta(hours=17), last_update="70% tayyor, ertaga tugataman"))
        db.add(Task(title="Noyabr oyi soliq hisobotini tayyorlash", assignee_id=E["Sardor"], created_by_id=E["Gulnora"],
                    status="open", due_at=today - timedelta(hours=6), nag_level=2))
        db.add(Task(title="Sovutgich haroratini kuniga 3 marta yozish", assignee_id=E["Jasur"], status="open",
                    due_at=today + timedelta(days=1, hours=18)))
        db.add(Escalation(kind="no_reply", subject_employee_id=E["Sardor"], head_id=E["Gulnora"], status="waiting_head",
                          summary="3 marta eslatildi, javob yo'q: \"Soliq hisoboti nima bo'ldi?\" (o'qigan 15:12)"))
        db.add(Escalation(kind="suspicious", head_id=E["Rustam"], status="resolved", head_decision="Qo'riqchi bilan gaplashaman",
                          summary="Ish vaqtidan tashqari sovutgichda odam (02:14)", resolved_at=today + timedelta(hours=8)))
        db.add(Order(client_id=C["Korzinka"], qty_kg=3000, price_per_kg=32000, status="confirmed",
                     deliver_at=today + timedelta(days=1, hours=8)))
        db.add(Order(client_id=C["Oqtepa"], qty_kg=1500, price_per_kg=31000, status="loading",
                     deliver_at=now() + timedelta(minutes=50)))

        acts = [
            ("kuzatuvchi", "tool", "Sardor Yusupov 12 daqiqadan beri joyida yo'q - so'radi", None, 1),
            ("buxgalter", "tool", "to'lovni yozdi: 2 000 000 so'm - Ali aka, 8 000 000 so'm qarz qoldi", None, 4),
            ("omborchi", "tool", "tarozi Sex tarozisi: 842 kg hosil bo'ldi", None, 9),
            ("kuzatuvchi", "message", "Sovutgichga ish vaqtidan keyin kirilgan, kim kirdi?", "omborchi", 14),
            ("nazoratchi", "escalating", "rahbarga yetkazdi: Sardor 3 marta javob bermadi", None, 20),
            ("tahlilchi", "tool", "kunlik statistikani hisobladi", None, 26),
            ("buxgalter", "tool", "qarzga sotuvni yozdi: 16 200 000 so'm - Safia restoran", None, 33),
            ("nazoratchi", "tool", "topshiriq nima bo'ldi: Oqtepa bilan akt sverka", None, 41),
        ]
        for agent, st, text, to, ago in acts:
            db.add(AgentActivity(ts=now() - timedelta(minutes=ago), agent=agent, state=st, text=text, to_agent=to))
    return E


async def history():
    """Bugungi sex tarozisi tortishlari (rasmsiz tarix). Yangi tortishlar - kamera serveridan rasm bilan keladi."""
    from app.models import Weighing
    from app.models import ProductMovement
    today = now().replace(hour=0, minute=0, second=0, microsecond=0)
    async with session() as db:
        for i in range(14):
            kg = round(random.uniform(640, 980), 1)
            ts = today + timedelta(hours=7, minutes=35 * i)
            if ts > now():
                break
            pm = ProductMovement(ts=ts, kind="produced", weight_kg=kg, source="scale", document_no="T-tarozi_sex")
            db.add(pm)
            await db.flush()
            db.add(Weighing(ts=ts, scale_id="tarozi_sex", weight_kg=kg, stage="single", net_kg=kg, direction="produced",
                            product="tovuq go'shti", movement_id=pm.id, status="closed"))


async def _all():
    await seed()
    await history()


def main():
    asyncio.run(_all())
    print("Namoyish ma'lumotlari kiritildi. Endi kamera serverini ishga tushiring:")
    print("  CAMERAS_CONFIG=config/cameras.local.yaml python -m app.vision.worker")


if __name__ == "__main__":
    main()
