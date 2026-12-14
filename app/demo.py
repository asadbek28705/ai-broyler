"""Namoyish rejimi: bazani namunaviy ma'lumot bilan to'ldiradi va jonli kamera kadrlarini taqlid qiladi.

    python -m app.demo            # server ishlab turgan bo'lishi kerak (python -m app.main)
Haqiqiy ishga tushirishda ISHLATILMAYDI.
"""
from __future__ import annotations

import asyncio
import json
import random
import sys
import time
from datetime import timedelta

import httpx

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
            db.add(Chat(tg_chat_id=chat, kind="client", title=name, client_id=c.id))
        db.add(Chat(tg_chat_id=-1004001, kind="management", title="Rahbariyat"))
        db.add(Chat(tg_chat_id=-1004002, kind="scale", title="Tarozi"))

    for k, debt, paid in [("Ali", 10e6, 2e6), ("Vali", 18.5e6, 6e6), ("Oqtepa", 42e6, 20e6), ("Safia", 16.2e6, 0),
                          ("Korzinka", 64e6, 64e6)]:
        await accounting.add_entry(C[k], "sale", debt, product="tovuq go'shti", note="Boshlang'ich qoldiq")
        if paid:
            await accounting.add_entry(C[k], "payment", paid, note="Chek (Telegram)")

    today = now().replace(hour=0, minute=0, second=0, microsecond=0)
    async with session() as db:
        from app.models import ProductMovement
        for h, kg in [(7, 5400), (9, 4800), (11, 6100), (13, 5300), (15, 4950)]:
            db.add(ProductMovement(ts=today + timedelta(hours=h), kind="produced", weight_kg=kg, source="scale"))
        for h, kg, v in [(8, 3200, "01A123BC"), (10, 12450, "01B777AA"), (14, 2850, "10C456DA")]:
            db.add(ProductMovement(ts=today + timedelta(hours=h, minutes=20), kind="out", weight_kg=kg, vehicle=v,
                                   source="scale"))
        db.add(ProductMovement(ts=today + timedelta(hours=12), kind="waste", weight_kg=86))
        for i in range(37):
            db.add(ShopSale(ts=today + timedelta(hours=8, minutes=17 * i), product="tovuq go'shti",
                            weight_kg=round(random.uniform(1, 6), 1), amount=random.choice([65, 98, 130, 195, 260]) * 1000))
        for h in range(8, 20):
            db.add(CameraEvent(ts=today + timedelta(hours=h, minutes=30), camera_id="dokon_eshik", zone="dokon",
                               kind="visitor_in", count=random.randint(5, 13)))
        # ish joyida: Aziza 08:02 keldi, Dilshod 08:41 (kechikdi), Sardor hozir 12 daqiqa yo'q
        for name, arr in [("Aziza", 2), ("Dilshod", 41), ("Sardor", 5)]:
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
        db.add(CameraEvent(ts=today + timedelta(hours=16, minutes=48), camera_id="ombor_darvoza", zone="darvoza",
                           kind="vehicle_out", severity="warn", details="30 daqiqa ichida nakladnoy yo'q"))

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
        db.add(Order(client_id=C["Oqtepa"], qty_kg=1500, price_per_kg=31000, status="loading", vehicle="01A555XX",
                     deliver_at=now() + timedelta(minutes=50)))

        acts = [
            ("kuzatuvchi", "tool", "Sardor Yusupov 12 daqiqadan beri joyida yo'q - so'radi", None, 1),
            ("buxgalter", "tool", "to'lovni yozdi: 2 000 000 so'm - Ali aka, 8 000 000 so'm qarz qoldi", None, 4),
            ("omborchi", "tool", "tarozi: NETTO 12.450 t chiqdi (01B777AA)", None, 9),
            ("kuzatuvchi", "message", "16:48 da darvozadan mashina chiqdi, nakladnoy bormi?", "omborchi", 14),
            ("nazoratchi", "escalating", "rahbarga yetkazdi: Sardor 3 marta javob bermadi", None, 20),
            ("tahlilchi", "tool", "kunlik statistikani hisobladi", None, 26),
            ("buxgalter", "tool", "qarzga sotuvni yozdi: 16 200 000 so'm - Safia restoran", None, 33),
            ("nazoratchi", "tool", "topshiriq nima bo'ldi: Oqtepa bilan akt sverka", None, 41),
        ]
        for agent, st, text, to, ago in acts:
            db.add(AgentActivity(ts=now() - timedelta(minutes=ago), agent=agent, state=st, text=text, to_agent=to))
    return E


def frames():
    import cv2
    import numpy as np

    from app.vision import worker
    from app.vision.geometry import LineCounter

    class Up:
        def __init__(self):
            self.c = httpx.Client(timeout=5)

        def live(self, client, cam_id, jpeg, state):
            self.c.post(f"{BASE}/api/vision/live/{cam_id}", headers=H, files={"frame": ("f.jpg", jpeg, "image/jpeg")},
                        data={"state": json.dumps(state)})

    up = Up()

    def office_frame():
        img = np.full((720, 1280, 3), 168, np.uint8)
        cv2.rectangle(img, (0, 0), (1280, 250), (212, 212, 210), -1)
        for x in range(0, 1280, 160):
            cv2.rectangle(img, (x + 20, 30), (x + 140, 60), (240, 240, 240), -1)
        for x in (120, 520, 920):
            cv2.rectangle(img, (x, 380), (x + 260, 470), (232, 232, 230), -1)
            cv2.rectangle(img, (x + 50, 290), (x + 130, 370), (35, 35, 40), -1)
            cv2.rectangle(img, (x + 140, 290), (x + 220, 370), (35, 35, 40), -1)
            cv2.rectangle(img, (x + 80, 400), (x + 190, 420), (50, 50, 55), -1)
        return img

    def gate_frame(t):
        img = np.full((720, 1280, 3), (95, 105, 110), np.uint8)
        cv2.rectangle(img, (0, 0), (1280, 220), (150, 160, 165), -1)
        cv2.rectangle(img, (230, 470), (1080, 640), (120, 125, 130), -1)
        cv2.rectangle(img, (230, 470), (1080, 640), (0, 210, 250), 3)
        cv2.rectangle(img, (300, 250), (860, 560), (40, 95, 175), -1)
        cv2.rectangle(img, (860, 330), (1030, 560), (30, 65, 125), -1)
        cv2.rectangle(img, (900, 350), (1000, 420), (200, 210, 220), -1)
        for x in (380, 780, 950):
            cv2.circle(img, (x, 575), 45, (20, 20, 20), -1)
        return img

    lc = LineCounter(((0, 650), (1280, 650)))
    lc.ins, lc.outs = 14, 11
    bux = worker.CameraWorker.__new__(worker.CameraWorker)
    bux.cfg, bux.up, bux.live_client, bux.counters = {"id": "buxgalteriya"}, up, None, {"eshik": lc}
    gate = worker.CameraWorker.__new__(worker.CameraWorker)
    gate.cfg, gate.up, gate.live_client, gate.counters = {"id": "ombor_darvoza", "show_scales": ["tarozi_1"]}, up, None, {}
    shop = worker.CameraWorker.__new__(worker.CameraWorker)
    shop_lc = LineCounter(((60, 560), (1220, 560)))
    shop.cfg, shop.up, shop.live_client, shop.counters = {"id": "dokon_eshik"}, up, None, {"dokon_kirish": shop_lc}
    shop_lc.ins, shop_lc.outs = 108, 101

    start = time.time()
    p1 = {"id": 1, "box": (205, 250, 300, 470)}
    p2 = {"id": 2, "box": (605, 250, 700, 470)}
    while True:
        away = 12 + int((time.time() - start) // 60)
        img = office_frame()
        for (x, y, c) in ((250, 340, (70, 60, 95)), (650, 340, (95, 75, 60))):
            cv2.ellipse(img, (x, y + 20), (48, 75), 0, 0, 360, c, -1)
            cv2.circle(img, (x, y - 70), 30, (120, 150, 190), -1)
        desks = [
            {"zone": "buxgalteriya.stol_1", "label": "Aziza", "occupied": True, "away_min": 0,
             "poly": [(100, 230), (400, 230), (400, 560), (100, 560)], "persons": [p1]},
            {"zone": "buxgalteriya.stol_2", "label": "Dilshod", "occupied": True, "away_min": 0,
             "poly": [(500, 230), (800, 230), (800, 560), (500, 560)], "persons": [p2]},
            {"zone": "buxgalteriya.stol_3", "label": "Sardor", "occupied": False, "away_min": away,
             "poly": [(900, 230), (1200, 230), (1200, 560), (900, 560)], "persons": []},
        ]
        bux.send_live(img, [p1, p2], [], desks, [])
        worker.SCALE_NOW["tarozi_1"] = 19690 + random.randint(-6, 6)
        gate.send_live(gate_frame(time.time()), [], [{"id": 9, "box": (300, 250, 1030, 620)}], [], [])
        if random.random() < 0.05:
            shop_lc.ins += 1
        simg = np.full((720, 1280, 3), (150, 140, 130), np.uint8)
        cv2.rectangle(simg, (400, 120), (880, 560), (70, 60, 50), -1)
        shop.send_live(simg, [], [], [], [])
        time.sleep(1)


async def weighings():
    """Tarozi tortishlari - rasmga tonna muhrlangan holda (haqiqiy oqim orqali)."""
    import cv2
    import numpy as np

    from app.vision import worker

    got = {}

    class Q:
        def put(self, item):
            got["item"] = item

    class Up:
        q = Q()

    cl = httpx.AsyncClient(timeout=20)
    trucks = [("01A123BC", 6900, 10100, (40, 95, 175)), ("01B777AA", 7240, 19690, (60, 140, 60)),
              ("10C456DA", 5100, 7950, (150, 70, 40)), ("01A555XX", 6800, None, (40, 40, 150))]
    r = worker.ScaleReader({"id": "tarozi_1", "name": "Avtotarozi", "camera": "ombor_darvoza", "photo_delay_sec": 0,
                            "source": "tcp://x:1"}, Up())
    for plate, tara, brutto, col in trucks:
        for kg in (tara, brutto):
            if kg is None:
                continue
            img = np.full((720, 1280, 3), (95, 105, 110), np.uint8)
            cv2.rectangle(img, (0, 0), (1280, 220), (150, 160, 165), -1)
            cv2.rectangle(img, (300, 250), (860, 560), col, -1)
            cv2.rectangle(img, (860, 330), (1030, 560), tuple(int(c * 0.7) for c in col), -1)
            if kg == brutto:
                for i in range(5):
                    cv2.rectangle(img, (330 + i * 100, 200), (410 + i * 100, 250), (60, 150, 200), -1)
            for x in (380, 780, 950):
                cv2.circle(img, (x, 575), 45, (20, 20, 20), -1)
            cv2.rectangle(img, (905, 500), (1015, 530), (240, 240, 240), -1)
            cv2.putText(img, plate, (910, 523), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 0), 2)
            worker.FRAMES["ombor_darvoza"] = img
            r.on_stable(kg)
            data, jpeg = got["item"][1]
            await cl.post(f"{BASE}/api/scale/reading", headers=H, data={**data, "vehicle": plate},
                          files={"photo": ("s.jpg", jpeg, "image/jpeg")})
    await cl.post(f"{BASE}/api/scale/reading", headers=H, data={"scale_id": "tarozi_sex", "weight_kg": "842"})


def main():
    asyncio.run(seed())
    asyncio.run(weighings())
    print("✅ Namoyish ma'lumotlari kiritildi. Jonli kadrlar yuborilmoqda... (to'xtatish: Ctrl+C)")
    sys.stdout.flush()
    frames()


if __name__ == "__main__":
    main()
