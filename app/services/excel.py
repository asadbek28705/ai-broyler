"""Excel: hisobotlarni eksport qilish va mijoz/xodim ro'yxatlarini import qilish."""
from __future__ import annotations

import io
from datetime import datetime

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from sqlalchemy import select

from app.config import ROOT
from app.db import now, session
from app.models import (
    CameraEvent, Client, Employee, Expense, LedgerEntry, Order, ProductMovement, ShopSale, Task,
)
from app.services import accounting, presence, warehouse

HEAD = PatternFill("solid", fgColor="1F6F43")


def _sheet(wb: Workbook, title: str, headers: list[str], rows: list[list], money_cols: tuple[int, ...] = ()):
    ws = wb.create_sheet(title)
    ws.append(headers)
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = HEAD
        c.alignment = Alignment(vertical="center")
    for r in rows:
        ws.append(r)
    for idx in money_cols:
        for row in ws.iter_rows(min_row=2, min_col=idx, max_col=idx):
            for c in row:
                c.number_format = '#,##0'
    for i, h in enumerate(headers, 1):
        width = max([len(str(h))] + [len(str(r[i - 1])) for r in rows if i - 1 < len(r) and r[i - 1] is not None])
        ws.column_dimensions[get_column_letter(i)].width = min(50, width + 2)
    ws.freeze_panes = "A2"
    return ws


async def build(period: str = "today") -> bytes:
    start, end = accounting.period_bounds(period)
    st = await accounting.stats(period)
    wb = Workbook()
    wb.remove(wb.active)

    _sheet(wb, "Umumiy", ["Ko'rsatkich", "Qiymat"], [
        ["Davr", f"{start:%d.%m.%Y} - {end:%d.%m.%Y}"],
        ["Go'sht hosil bo'ldi (t)", st["meat_produced_t"]], ["Chiqib ketdi (t)", st["meat_out_t"]],
        ["Jo'natmalar soni", st["shipments"]], ["Brak (kg)", st["waste_kg"]],
        ["Do'konga kirgan mijozlar", st["shop_visitors"]], ["Do'kon xaridlari", st["shop_sales_count"]],
        ["Do'kon savdosi (so'm)", st["shop_sales_sum"]], ["Konversiya %", st["shop_conversion_pct"]],
        ["Mijozlardan to'lov (so'm)", st["client_payments_sum"]], ["Qarzga berildi (so'm)", st["credit_sales_sum"]],
        ["Xarajatlar (so'm)", st["expenses_sum"]], ["Jami debitor qarz (so'm)", st["total_receivables"]],
        ["Kamera ogohlantirishlari", st["camera_alerts"]], ["O'lim (bosh)", st["mortality"]],
    ])
    _sheet(wb, "Qarzdorlar", ["Mijoz", "Qarz (so'm)", "Limitdan oshgan"],
           [[d["name"], d["debt"], "HA" if d["over_limit"] else ""] for d in await accounting.debtors()], (2,))

    async with session() as db:
        led = (await db.execute(select(LedgerEntry, Client).join(Client, LedgerEntry.client_id == Client.id).where(
            LedgerEntry.created_at >= start, LedgerEntry.created_at < end).order_by(LedgerEntry.created_at))).all()
        orders = (await db.execute(select(Order, Client).join(Client, Order.client_id == Client.id).where(
            Order.created_at >= start, Order.created_at < end))).all()
        moves = (await db.execute(select(ProductMovement).where(
            ProductMovement.ts >= start, ProductMovement.ts < end).order_by(ProductMovement.ts))).scalars().all()
        exps = (await db.execute(select(Expense).where(Expense.created_at >= start, Expense.created_at < end))).scalars().all()
        sales = (await db.execute(select(ShopSale).where(ShopSale.ts >= start, ShopSale.ts < end))).scalars().all()
        tasks = (await db.execute(select(Task, Employee).join(Employee, Task.assignee_id == Employee.id).where(
            (Task.created_at >= start) | Task.status.in_(["open", "in_progress", "blocked"])))).all()
        cams = (await db.execute(select(CameraEvent).where(
            CameraEvent.ts >= start, CameraEvent.ts < end, CameraEvent.severity.in_(["warn", "alert"])))).scalars().all()

    kinds = {"sale": "Qarzga sotuv", "payment": "To'lov", "adjustment": "Tuzatish"}
    _sheet(wb, "Hisob-kitob", ["Sana", "Mijoz", "Turi", "Summa", "Mahsulot", "Kg", "Izoh"],
           [[e.created_at.strftime("%d.%m.%Y %H:%M"), c.name, kinds.get(e.kind, e.kind), e.amount, e.product,
             e.weight_kg, e.note] for e, c in led], (4,))
    _sheet(wb, "Buyurtmalar", ["#", "Mijoz", "Mahsulot", "Kg", "Narx/kg", "Yetkazish", "Holat", "Jo'natildi kg"],
           [[o.id, c.name, o.product, o.qty_kg, o.price_per_kg,
             o.deliver_at.strftime("%d.%m %H:%M") if o.deliver_at else "", o.status, o.shipped_kg] for o, c in orders],
           (5,))
    _sheet(wb, "Ombor qoldig'i", ["Mahsulot", "Qoldiq kg", "Band kg", "Bo'sh kg", "Minimum kg"],
           [[s["product"], s["stock_kg"], s["reserved_kg"], s["free_kg"], s["min_kg"]]
            for s in await warehouse.stock_levels()])
    _sheet(wb, "Go'sht harakati", ["Vaqt", "Turi", "Mahsulot", "Kg", "Mashina", "Hujjat", "Manba"],
           [[m.ts.strftime("%d.%m %H:%M"), m.kind, m.product, m.weight_kg, m.vehicle, m.document_no, m.source]
            for m in moves])
    _sheet(wb, "Do'kon savdosi", ["Vaqt", "Mahsulot", "Kg", "Summa", "To'lov"],
           [[s.ts.strftime("%d.%m %H:%M"), s.product, s.weight_kg, s.amount, s.payment] for s in sales], (4,))
    _sheet(wb, "Xarajatlar", ["Sana", "Toifa", "Summa", "Izoh"],
           [[e.created_at.strftime("%d.%m %H:%M"), e.category, e.amount, e.note] for e in exps], (3,))
    _sheet(wb, "Topshiriqlar", ["#", "Topshiriq", "Kimga", "Holat", "Muddat", "Oxirgi holat"],
           [[t.id, t.title, e.full_name, t.status, t.due_at.strftime("%d.%m %H:%M") if t.due_at else "",
             t.last_update] for t, e in tasks])
    _sheet(wb, "Ish joyida", ["Xodim", "Lavozim", "Keldi", "Kechikdi (daq)", "Joyida (daq)", "Yo'q (daq)",
                              "Joyida %", "Chiqishlar", "Izohsiz", "Eng uzun (daq)"],
           [[p["name"], p["position"], p["arrived"], p["late_min"], p["present_min"], p["absent_min"],
             p["present_pct"], p["absences"], p["unexplained"], p["longest_absence_min"]]
            for p in await presence.day_report(start.date())])
    _sheet(wb, "Kamera hodisalari", ["Vaqt", "Kamera", "Zona", "Hodisa", "Daraja", "Tafsilot"],
           [[c.ts.strftime("%d.%m %H:%M"), c.camera_id, c.zone, c.kind, c.severity, c.details] for c in cams])

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


async def export_file(period: str = "today") -> str:
    d = ROOT / "data" / "exports"
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"hisobot_{period}_{now():%Y%m%d_%H%M}.xlsx"
    p.write_bytes(await build(period))
    return str(p)


def preview(path: str, max_rows: int = 150) -> str:
    """Telegramdan kelgan Excel faylni AI o'qishi uchun matnga aylantiradi."""
    wb = load_workbook(path, read_only=True, data_only=True)
    parts = []
    for ws in wb.worksheets[:5]:
        lines = []
        for i, row in enumerate(ws.iter_rows(values_only=True)):
            if i >= max_rows:
                lines.append(f"... (jami {ws.max_row} qator)")
                break
            if any(v is not None for v in row):
                lines.append(" | ".join("" if v is None else str(v) for v in row))
        parts.append(f"## Varaq: {ws.title}\n" + "\n".join(lines))
    return "\n\n".join(parts)


def _norm(h) -> str:
    return str(h or "").strip().lower().replace("'", "").replace("‘", "").replace("’", "")


async def import_clients(data: bytes) -> dict:
    """Ustunlar: Mijoz/Nomi, Telefon, Qarz (boshlang'ich), Limit, Guruh ID."""
    ws = load_workbook(io.BytesIO(data), data_only=True).active
    rows = list(ws.iter_rows(values_only=True))
    hdr = [_norm(h) for h in rows[0]]

    def col(*names):
        for n in names:
            for i, h in enumerate(hdr):
                if n in h:
                    return i
        return None

    ci = {"name": col("mijoz", "nomi", "name", "клиент"), "phone": col("telefon", "phone", "тел"),
          "debt": col("qarz", "debt", "долг"), "limit": col("limit", "лимит"), "chat": col("guruh", "chat", "group")}
    if ci["name"] is None:
        raise ValueError("'Mijoz' ustuni topilmadi")
    added = updated = 0
    for r in rows[1:]:
        name = r[ci["name"]]
        if not name:
            continue
        async with session() as db:
            c = (await db.execute(select(Client).where(Client.name == str(name).strip()))).scalars().first()
            if not c:
                c = Client(name=str(name).strip())
                db.add(c)
                added += 1
            else:
                updated += 1
            if ci["phone"] is not None and r[ci["phone"]]:
                c.phone = str(r[ci["phone"]])
            if ci["limit"] is not None and r[ci["limit"]]:
                c.credit_limit = float(r[ci["limit"]])
            if ci["chat"] is not None and r[ci["chat"]]:
                c.tg_chat_id = int(r[ci["chat"]])
            await db.flush()
            cid = c.id
        if ci["debt"] is not None and r[ci["debt"]]:
            cur = await accounting.balance(cid)
            diff = float(r[ci["debt"]]) - cur
            if abs(diff) >= 1:
                await accounting.add_entry(cid, "adjustment", diff, note=f"Excel import {datetime.now():%d.%m.%Y}")
    return {"added": added, "updated": updated}


async def import_employees(data: bytes) -> dict:
    """Ustunlar: F.I.SH, Lavozim, Bo'lim, Telefon, Telegram ID, Username, Boshliq (ha), Stol zonasi."""
    from app.seed import upsert_employee
    ws = load_workbook(io.BytesIO(data), data_only=True).active
    rows = list(ws.iter_rows(values_only=True))
    hdr = [_norm(h) for h in rows[0]]
    idx = {h: i for i, h in enumerate(hdr)}

    def g(r, *names):
        for n in names:
            for h, i in idx.items():
                if n in h and r[i] not in (None, ""):
                    return r[i]
        return None

    n = 0
    for r in rows[1:]:
        name = g(r, "fish", "f.i.sh", "ism", "xodim", "фио")
        if not name:
            continue
        tg = g(r, "telegram id", "tg id", "telegram")
        await upsert_employee({
            "full_name": str(name).strip(), "position": g(r, "lavozim", "должн"), "department": g(r, "bolim", "отдел"),
            "phone": str(g(r, "telefon", "тел") or "") or None, "tg_user_id": int(tg) if tg else None,
            "tg_username": (str(g(r, "username")).lstrip("@") if g(r, "username") else None),
            "is_head": str(g(r, "boshliq") or "").lower() in ("ha", "1", "true", "yes", "да"),
            "desk_zone": g(r, "stol", "zona"),
        })
        n += 1
    return {"imported": n}
