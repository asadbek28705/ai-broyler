"""Tarozi: avtomatik tortish, rasm, netto hisob, omborga yozish, Telegramga yuborish.

Oqim (avtotarozi, two_pass):
  1) Bo'sh mashina tarozida to'xtaydi -> og'irlik barqarorlashadi -> kamera rasm oladi -> "1-tortish" ochiladi.
  2) Yuklangan mashina qayta tortiladi -> netto = |2-tortish - 1-tortish| -> ombordan chiqim (yoki kirim)
     yoziladi, mos buyurtma bo'lsa "jo'natildi" qilinadi va mijozga xabar ketadi.
Har tortish rasm + tonna bilan "Tarozi" guruhiga yuboriladi.
"""
from __future__ import annotations

import html
import logging
from datetime import timedelta

from sqlalchemy import func, select

from app.brain.roles import activity, current_role
from app.config import policy
from app.db import now, session
from app.models import Chat, Order, ProductMovement, Weighing
from app.services import warehouse
from app.telegram.messenger import send

log = logging.getLogger("scale")


def scale_cfg(scale_id: str) -> dict:
    return {"mode": "cart", "product": "tovuq go'shti", "pair_window_hours": 6, "name": scale_id,
            **(policy().get("scales", {}).get(scale_id) or {})}


def t(kg: float) -> str:
    """12450 -> '12.450 t'"""
    return f"{kg / 1000:.3f} t"


def kg_txt(kg: float) -> str:
    """4250.5 -> '4 250.5 kg'"""
    return f"{kg:,.1f}".replace(",", " ") + " kg"


def norm_plate(p: str | None) -> str | None:
    return "".join(ch for ch in p.upper() if ch.isalnum()) if p else None


async def _scale_chats() -> list[int]:
    async with session() as db:
        rows = (await db.execute(select(Chat).where(Chat.kind.in_(["scale"])))).scalars().all()
        if not rows:
            rows = (await db.execute(select(Chat).where(Chat.kind == "management", Chat.enabled.is_(True)))).scalars().all()
    return [c.tg_chat_id for c in rows]


async def reading(scale_id: str, weight_kg: float, *, photo_path: str | None = None, vehicle: str | None = None,
                  source: str = "auto", note: str | None = None) -> dict:
    """Tarozidan barqaror og'irlik keldi."""
    token = current_role.set("omborchi")
    try:
        return await _reading(scale_id, weight_kg, photo_path, norm_plate(vehicle), source, note)
    finally:
        current_role.reset(token)


async def _reading(scale_id, weight_kg, photo_path, vehicle, source, note) -> dict:
    cfg = scale_cfg(scale_id)
    product = cfg.get("product")
    result: dict = {"scale_id": scale_id, "weight_kg": weight_kg}

    if cfg["mode"] in ("single", "cart"):
        # Arava bilan tortish: sof = brutto - bo'sh arava og'irligi (tara)
        kind = cfg.get("kind", "produced")
        tare = float(cfg.get("tare_kg", 0) or 0)
        net = round(max(0.0, weight_kg - tare), 1)
        day0 = now().replace(hour=0, minute=0, second=0, microsecond=0)
        async with session() as db:
            n_today = (await db.execute(select(func.count(Weighing.id)).where(
                Weighing.scale_id == scale_id, Weighing.ts >= day0))).scalar_one()
            cart_no = vehicle or str(n_today + 1)
            pm = ProductMovement(kind=kind, weight_kg=net, product=product, source="scale",
                                 vehicle=None, document_no=f"T-{scale_id}-{cart_no}")
            db.add(pm)
            await db.flush()
            w = Weighing(scale_id=scale_id, weight_kg=weight_kg, stage="single", vehicle=cart_no,
                         photo_path=photo_path, net_kg=net, direction=kind, product=product,
                         movement_id=pm.id, source=source, status="closed", note=note)
            db.add(w)
            await db.flush()
            total = (await db.execute(select(func.coalesce(func.sum(Weighing.net_kg), 0)).where(
                Weighing.scale_id == scale_id, Weighing.ts >= day0))).scalar_one()
            result.update(weighing_id=w.id, net_kg=net, tare_kg=tare, stage="single", cart=cart_no,
                          carts_today=n_today + 1, total_today_kg=total)
        label = {"produced": "so'yilgan tovuq", "out": "chiqim", "in": "kirim", "waste": "brak"}.get(kind, kind)
        text = (f"⚖️ <b>{html.escape(cfg['name'])}</b> - {n_today + 1}-arava\n"
                f"Brutto: {weight_kg:.1f} kg" + (f" · arava: {tare:.0f} kg" if tare else "") +
                f"\n<b>Sof: {net:.1f} kg</b> {label}\n"
                f"Bugun jami: <b>{kg_txt(total)}</b> ({n_today + 1} arava) · {now():%H:%M}")
        await _post(text, photo_path)
        await activity("tool", f"tarozi: {n_today + 1}-arava, sof {net:.1f} kg (bugun {kg_txt(total)})")
        return result

    # --- ikki bosqichli: juftini topamiz
    window = now() - timedelta(hours=cfg.get("pair_window_hours", 6))
    async with session() as db:
        q = select(Weighing).where(Weighing.scale_id == scale_id, Weighing.stage == "first",
                                   Weighing.status == "open", Weighing.ts >= window)
        first = None
        if vehicle:
            first = (await db.execute(q.where(Weighing.vehicle == vehicle).order_by(Weighing.ts.desc()))).scalars().first()
        if first is None:
            opens = (await db.execute(q.order_by(Weighing.ts.desc()))).scalars().all()
            # raqamsiz: faqat bitta ochiq tortish bo'lsa juftlaymiz (adashmaslik uchun)
            if len(opens) == 1 and (not vehicle or not opens[0].vehicle):
                first = opens[0]

        if first is None:
            w = Weighing(scale_id=scale_id, weight_kg=weight_kg, stage="first", vehicle=vehicle,
                         photo_path=photo_path, product=product, source=source, note=note)
            db.add(w)
            await db.flush()
            result.update(weighing_id=w.id, stage="first")
        else:
            net = round(abs(weight_kg - first.weight_kg), 1)
            direction = "out" if weight_kg > first.weight_kg else "in"
            veh = vehicle or first.vehicle
            # mos buyurtma: shu mashina yoki yaqin vaqtdagi 'loading' buyurtma
            order = None
            oq = select(Order).where(Order.status.in_(["confirmed", "loading"]))
            if veh:
                order = (await db.execute(oq.where(Order.vehicle == veh))).scalars().first()
            if order is None and direction == "out":
                loading = (await db.execute(oq.where(Order.status == "loading"))).scalars().all()
                if len(loading) == 1:
                    order = loading[0]
            w = Weighing(scale_id=scale_id, weight_kg=weight_kg, stage="second", vehicle=veh, photo_path=photo_path,
                         pair_id=first.id, net_kg=net, direction=direction, product=product, source=source,
                         status="closed", order_id=order.id if order else None, note=note)
            db.add(w)
            first.status, first.pair_id = "closed", None
            await db.flush()
            first.pair_id = w.id
            result.update(weighing_id=w.id, stage="second", net_kg=net, direction=direction,
                          first_kg=first.weight_kg, first_ts=first.ts, order_id=w.order_id, vehicle=veh)

    if result["stage"] == "first":
        text = (f"⚖️ <b>{html.escape(cfg['name'])}</b> - 1-tortish #{result['weighing_id']}\n"
                f"Og'irlik: <b>{t(weight_kg)}</b>" + (f"\n🚚 {vehicle}" if vehicle else "")
                + f"\n🕐 {now():%H:%M}\nIkkinchi tortishdan keyin netto hisoblanadi.")
        await _post(text, photo_path)
        await activity("tool", f"tarozi: 1-tortish {t(weight_kg)} {vehicle or ''}")
        if not vehicle and cfg.get("ai_read_plate") and photo_path:
            await _ai_read_plate(result["weighing_id"], photo_path)
        return result

    # --- ikkinchi tortish: omborga yozish
    net, direction = result["net_kg"], result["direction"]
    if result.get("order_id") and direction == "out":
        try:
            ship = await warehouse.ship_order(result["order_id"], net, vehicle=result.get("vehicle"),
                                              document_no=f"T-{result['weighing_id']}")
            if ship.get("client_chat"):
                await send(ship["client_chat"], ship["client_message"], file=photo_path)
            result["order_shipped"] = True
        except ValueError as e:
            log.warning("buyurtma jo'natilmadi: %s", e)
    if not result.get("order_shipped"):
        async with session() as db:
            pm = ProductMovement(kind=direction, weight_kg=net, product=product, vehicle=result.get("vehicle"),
                                 document_no=f"T-{result['weighing_id']}", source="scale")
            db.add(pm)
            await db.flush()
            (await db.get(Weighing, result["weighing_id"])).movement_id = pm.id

    mins = int((now() - result["first_ts"]).total_seconds() // 60)
    text = (f"⚖️ <b>{html.escape(cfg['name'])}</b> - 2-tortish #{result['weighing_id']}\n"
            + (f"🚚 {result['vehicle']}\n" if result.get("vehicle") else "")
            + f"1-tortish: {t(result['first_kg'])} ({result['first_ts']:%H:%M})\n"
            f"2-tortish: {t(weight_kg)} ({now():%H:%M}, {mins} daq keyin)\n"
            f"<b>NETTO: {t(net)}</b> - {'🔼 olib chiqildi' if direction == 'out' else '🔽 olib kelindi'}"
            + (f"\n📦 Buyurtma #{result['order_id']} jo'natildi deb belgilandi" if result.get("order_shipped") else
               "\n⚠️ Buyurtmaga bog'lanmadi - omborchi tekshirsin" if direction == "out" else ""))
    await _post(text, photo_path)
    await activity("tool", f"tarozi: NETTO {t(net)} {'chiqdi' if direction == 'out' else 'keldi'}")
    return result


async def _post(text: str, photo_path: str | None) -> None:
    for chat in await _scale_chats():
        await send(chat, text, file=photo_path, kind="scale")


async def _ai_read_plate(weighing_id: int, photo_path: str) -> None:
    """Rasmdan mashina raqamini o'qish (omborchi agent, Claude vision)."""
    from app.brain import agent
    from app.brain.tools import Ctx
    try:
        await agent.run(
            f"Tarozi kamerasidan rasm (tortish #{weighing_id}). Rasmdagi mashinaning davlat raqamini o'qing va "
            f"update_weighing bilan yozing. Raqam ko'rinmasa hech narsa qilmang. Hech kimga xabar yozmang.",
            Ctx(media_path=photo_path), role="omborchi")
    except Exception:  # noqa: BLE001
        log.exception("raqam o'qilmadi")


async def recent(limit: int = 50) -> list[dict]:
    async with session() as db:
        rows = (await db.execute(select(Weighing).order_by(Weighing.ts.desc()).limit(limit))).scalars().all()
    return [{"id": w.id, "ts": w.ts, "scale": w.scale_id, "stage": w.stage, "weight_kg": w.weight_kg,
             "net_kg": w.net_kg, "direction": w.direction, "vehicle": w.vehicle, "order_id": w.order_id,
             "status": w.status, "photo": bool(w.photo_path), "source": w.source} for w in rows]
