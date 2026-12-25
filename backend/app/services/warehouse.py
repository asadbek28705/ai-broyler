"""Ombor qoldig'i va buyurtmalar."""
from __future__ import annotations

import html
from datetime import timedelta

from sqlalchemy import func, select

from app.config import policy
from app.db import now, session
from app.models import Chat, Client, Department, Order, ProductMovement
from app.services import accounting

SIGN = {"produced": 1, "in": 1, "out": -1, "waste": -1}


async def stock_levels() -> list[dict]:
    """Mahsulotlar bo'yicha qoldiq (kg) = hosil bo'lgan + kirim - chiqim - brak."""
    async with session() as db:
        rows = (await db.execute(select(ProductMovement.product, ProductMovement.kind,
                                        func.sum(ProductMovement.weight_kg)).group_by(
            ProductMovement.product, ProductMovement.kind))).all()
        reserved_rows = (await db.execute(select(Order.product, func.sum(Order.qty_kg)).where(
            Order.status.in_(["new", "confirmed", "loading"])).group_by(Order.product))).all()
    stock: dict[str, float] = {}
    for product, kind, kg in rows:
        stock[product] = stock.get(product, 0) + SIGN.get(kind, 0) * (kg or 0)
    reserved = {p: kg or 0 for p, kg in reserved_rows}
    mins = policy().get("warehouse", {}).get("min_stock_kg", {})
    out = []
    for product in sorted(set(stock) | set(reserved)):
        kg = round(stock.get(product, 0), 1)
        res = round(reserved.get(product, 0), 1)
        minimum = mins.get(product, 0)
        out.append({"product": product, "stock_kg": kg, "reserved_kg": res, "free_kg": round(kg - res, 1),
                    "min_kg": minimum, "low": kg - res < minimum})
    return out


async def create_order(client_id: int, qty_kg: float, *, product: str = "tovuq go'shti", price_per_kg: float = 0,
                       deliver_at=None, note: str | None = None, created_by_id: int | None = None) -> Order:
    async with session() as db:
        o = Order(client_id=client_id, qty_kg=qty_kg, product=product, price_per_kg=price_per_kg,
                  deliver_at=deliver_at, note=note, created_by_id=created_by_id)
        db.add(o)
        await db.flush()
        return o


async def ship_order(order_id: int, shipped_kg: float | None = None, *, vehicle: str | None = None,
                     document_no: str | None = None, created_by_id: int | None = None) -> dict:
    """Jo'natish: ombordan chiqim + mijozga qarz (narx bo'lsa) + mijoz guruhiga xabar matni."""
    async with session() as db:
        o = await db.get(Order, order_id)
        if not o:
            raise ValueError("Buyurtma topilmadi")
        if o.status in ("shipped", "delivered"):
            raise ValueError("Buyurtma allaqachon jo'natilgan")
        if o.status == "cancelled":
            raise ValueError("Buyurtma bekor qilingan")
        kg = shipped_kg or o.qty_kg
        o.status, o.shipped_kg, o.vehicle, o.document_no, o.shipped_at = "shipped", kg, vehicle, document_no, now()
        db.add(ProductMovement(kind="out", product=o.product, weight_kg=kg, vehicle=vehicle,
                               document_no=document_no or f"B-{o.id}", client_id=o.client_id, source="manual",
                               created_by_id=created_by_id))
        client = await db.get(Client, o.client_id)
        price = o.price_per_kg
    result = {"order_id": order_id, "shipped_kg": kg, "client": client.name, "client_chat": client.tg_chat_id}
    kg_txt = f"{kg:,.1f}".replace(",", " ")
    msg = (f"🚚 {html.escape(client.name)}, buyurtmangiz #{order_id} jo'natildi: <b>{kg_txt} kg</b> {o.product}"
           + (f", mashina {html.escape(vehicle)}" if vehicle else ""))
    if price:
        r = await accounting.add_entry(o.client_id, "sale", round(kg * price), product=o.product, weight_kg=kg,
                                       note=f"Buyurtma #{order_id}", created_by_id=created_by_id)
        result.update(amount=round(kg * price), balance_after=r["balance_after"])
        msg += f"\n💵 Summa: {accounting.fmt_sum(kg * price)}\n💰 Umumiy qarz: <b>{r['balance_after_text']}</b>"
    result["client_message"] = msg
    return result


async def due_orders_reminder() -> list[tuple[int, str]]:
    """1 soat ichida yetkazilishi kerak, lekin hali jo'natilmagan buyurtmalar -> ombor guruhiga."""
    out = []
    async with session() as db:
        orders = (await db.execute(select(Order).where(
            Order.status.in_(["new", "confirmed", "loading"]), Order.reminded.is_(False),
            Order.deliver_at.is_not(None), Order.deliver_at <= now() + timedelta(hours=1)))).scalars().all()
        dep = (await db.execute(select(Department).where(Department.name.ilike("%ombor%")))).scalars().first()
        mgmt = (await db.execute(select(Chat).where(Chat.kind == "management", Chat.enabled.is_(True)))).scalars().first()
        target = (dep.group_chat_id if dep and dep.group_chat_id else None) or (mgmt.tg_chat_id if mgmt else None)
        for o in orders:
            o.reminded = True
            c = await db.get(Client, o.client_id)
            late = o.deliver_at < now()
            out.append((target, f"{'⏰ KECHIKDI' if late else '⏳ 1 soat qoldi'}: buyurtma #{o.id} - "
                                f"{html.escape(c.name)}, {o.qty_kg:.0f} kg {o.product}, "
                                f"yetkazish {o.deliver_at:%H:%M}. Holati: {o.status}."))
    return [x for x in out if x[0]]
