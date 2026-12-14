"""Buxgalteriya: mijozlar qarzi, to'lovlar, xarajatlar, ishlab chiqarish va do'kon savdosi."""
from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import func, select

from app.db import now, session
from app.models import (
    CameraEvent, Client, Expense, FlockRecord, LedgerEntry, ProductMovement, ShopSale,
)


def fmt_sum(x: float) -> str:
    """12500000 -> '12 500 000 so'm'"""
    return f"{x:,.0f}".replace(",", " ") + " so'm"


async def balance(client_id: int) -> float:
    """Musbat = mijoz bizdan qarz."""
    async with session() as db:
        rows = (await db.execute(select(LedgerEntry.kind, func.sum(LedgerEntry.amount)).where(
            LedgerEntry.client_id == client_id).group_by(LedgerEntry.kind))).all()
    total = 0.0
    for kind, amount in rows:
        if kind == "sale":
            total += amount or 0
        elif kind == "payment":
            total -= amount or 0
        elif kind == "adjustment":
            total += amount or 0
    return round(total, 2)


async def find_client(query: str) -> list[Client]:
    async with session() as db:
        q = f"%{query.strip()}%"
        return list((await db.execute(select(Client).where(
            (Client.name.ilike(q)) | (Client.phone.ilike(q))).limit(10))).scalars().all())


async def add_entry(client_id: int, kind: str, amount: float, *, product: str | None = None,
                    weight_kg: float | None = None, note: str | None = None, receipt_path: str | None = None,
                    receipt_data: str | None = None, created_by_id: int | None = None) -> dict:
    if amount <= 0 and kind != "adjustment":
        raise ValueError("Summa musbat bo'lishi kerak")
    before = await balance(client_id)
    async with session() as db:
        e = LedgerEntry(client_id=client_id, kind=kind, amount=amount, product=product, weight_kg=weight_kg,
                        note=note, receipt_path=receipt_path, receipt_data=receipt_data,
                        created_by_id=created_by_id)
        db.add(e)
        await db.flush()
        entry_id = e.id
    after = await balance(client_id)
    return {"entry_id": entry_id, "balance_before": before, "balance_after": after,
            "balance_before_text": fmt_sum(before), "balance_after_text": fmt_sum(after)}


async def debtors(min_amount: float = 1) -> list[dict]:
    async with session() as db:
        clients = (await db.execute(select(Client))).scalars().all()
    out = []
    for c in clients:
        b = await balance(c.id)
        if b >= min_amount:
            out.append({"client_id": c.id, "name": c.name, "debt": b, "debt_text": fmt_sum(b),
                        "tg_chat_id": c.tg_chat_id, "over_limit": c.credit_limit > 0 and b > c.credit_limit})
    return sorted(out, key=lambda x: -x["debt"])


def debt_message(client_name: str, paid: float, after: float) -> str:
    if after > 0:
        return (f"✅ {client_name}: {fmt_sum(paid)} to'lov qabul qilindi.\n"
                f"💰 Qolgan qarz: <b>{fmt_sum(after)}</b>")
    if after == 0:
        return f"✅ {client_name}: {fmt_sum(paid)} to'lov qabul qilindi. Qarz to'liq yopildi. Rahmat!"
    return (f"✅ {client_name}: {fmt_sum(paid)} to'lov qabul qilindi.\n"
            f"Sizning haqingiz (avans): {fmt_sum(-after)}")


# ------------------------------------------------------------------ statistikalar
def period_bounds(period: str, ref: datetime | None = None) -> tuple[datetime, datetime]:
    ref = ref or now()
    day0 = ref.replace(hour=0, minute=0, second=0, microsecond=0)
    if period == "yesterday":
        return day0 - timedelta(days=1), day0
    if period == "week":
        return day0 - timedelta(days=6), day0 + timedelta(days=1)
    if period == "month":
        return day0.replace(day=1), day0 + timedelta(days=1)
    return day0, day0 + timedelta(days=1)


async def stats(period: str = "today") -> dict:
    start, end = period_bounds(period)
    async with session() as db:
        def mv(kind):
            return select(func.coalesce(func.sum(ProductMovement.weight_kg), 0), func.count(ProductMovement.id)).where(
                ProductMovement.kind == kind, ProductMovement.ts >= start, ProductMovement.ts < end)

        produced_kg, _ = (await db.execute(mv("produced"))).one()
        out_kg, out_n = (await db.execute(mv("out"))).one()
        waste_kg, _ = (await db.execute(mv("waste"))).one()

        visitors = (await db.execute(select(func.coalesce(func.sum(CameraEvent.count), 0)).where(
            CameraEvent.kind == "visitor_in", CameraEvent.ts >= start, CameraEvent.ts < end))).scalar_one()
        sales_n, sales_sum, sales_kg = (await db.execute(select(
            func.count(ShopSale.id), func.coalesce(func.sum(ShopSale.amount), 0),
            func.coalesce(func.sum(ShopSale.weight_kg), 0)).where(ShopSale.ts >= start, ShopSale.ts < end))).one()

        alerts = (await db.execute(select(func.count(CameraEvent.id)).where(
            CameraEvent.severity == "alert", CameraEvent.ts >= start, CameraEvent.ts < end))).scalar_one()

        pay_sum = (await db.execute(select(func.coalesce(func.sum(LedgerEntry.amount), 0)).where(
            LedgerEntry.kind == "payment", LedgerEntry.created_at >= start, LedgerEntry.created_at < end))).scalar_one()
        credit_sum = (await db.execute(select(func.coalesce(func.sum(LedgerEntry.amount), 0)).where(
            LedgerEntry.kind == "sale", LedgerEntry.created_at >= start, LedgerEntry.created_at < end))).scalar_one()
        exp_sum = (await db.execute(select(func.coalesce(func.sum(Expense.amount), 0)).where(
            Expense.created_at >= start, Expense.created_at < end))).scalar_one()

        mortality, feed = (await db.execute(select(
            func.coalesce(func.sum(FlockRecord.mortality), 0), func.coalesce(func.sum(FlockRecord.feed_kg), 0)).where(
            FlockRecord.day >= start.date(), FlockRecord.day < end.date()))).one()

    conv = round(100 * sales_n / visitors, 1) if visitors else None
    debts = await debtors()
    return {
        "period": period, "from": start.isoformat(), "to": end.isoformat(),
        "meat_produced_kg": produced_kg, "meat_produced_t": round(produced_kg / 1000, 3),
        "meat_out_kg": out_kg, "meat_out_t": round(out_kg / 1000, 3), "shipments": out_n,
        "waste_kg": waste_kg,
        "shop_visitors": int(visitors), "shop_sales_count": sales_n, "shop_sales_sum": sales_sum,
        "shop_sales_kg": sales_kg, "shop_conversion_pct": conv,
        "client_payments_sum": pay_sum, "credit_sales_sum": credit_sum, "expenses_sum": exp_sum,
        "total_receivables": sum(d["debt"] for d in debts), "debtors_count": len(debts),
        "camera_alerts": alerts, "mortality": mortality, "feed_kg": feed,
    }


def stats_text(s: dict) -> str:
    conv = f" (konversiya {s['shop_conversion_pct']}%)" if s["shop_conversion_pct"] is not None else ""
    return "\n".join([
        f"🏭 Go'sht hosil bo'ldi: <b>{s['meat_produced_t']} t</b>",
        f"🚚 Chiqib ketdi: <b>{s['meat_out_t']} t</b> ({s['shipments']} ta jo'natma)",
        f"🗑 Chiqindi/brak: {s['waste_kg']:.0f} kg",
        f"🛒 Do'kon: {s['shop_visitors']} mijoz kirdi, {s['shop_sales_count']} ta xarid{conv}, "
        f"{fmt_sum(s['shop_sales_sum'])}, {s['shop_sales_kg']:.0f} kg",
        f"💵 Mijozlardan to'lov: {fmt_sum(s['client_payments_sum'])}; qarzga berildi: {fmt_sum(s['credit_sales_sum'])}",
        f"📉 Xarajatlar: {fmt_sum(s['expenses_sum'])}",
        f"📒 Jami debitor qarz: <b>{fmt_sum(s['total_receivables'])}</b> ({s['debtors_count']} mijoz)",
        f"🐔 O'lim: {s['mortality']} bosh, yem: {s['feed_kg']:.0f} kg",
        f"🚨 Kamera ogohlantirishlari: {s['camera_alerts']}",
    ])
