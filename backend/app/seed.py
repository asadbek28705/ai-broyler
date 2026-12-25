"""Tashkilot tuzilmasini config/org.yaml dan bazaga yuklash.

    python -m app.seed config/org.yaml
"""
from __future__ import annotations

import asyncio
import sys

from sqlalchemy import select

from app.config import load_yaml
from app.db import init_db, session
from app.models import Chat, Client, Department, Employee, ReportSchedule


async def _dep(name: str | None) -> int | None:
    if not name:
        return None
    async with session() as db:
        d = (await db.execute(select(Department).where(Department.name == name))).scalars().first()
        if not d:
            d = Department(name=name)
            db.add(d)
            await db.flush()
        return d.id


async def upsert_employee(e: dict) -> int:
    dep_id = await _dep(e.get("department"))
    async with session() as db:
        emp = None
        if e.get("tg_user_id"):
            emp = (await db.execute(select(Employee).where(Employee.tg_user_id == e["tg_user_id"]))).scalars().first()
        if not emp:
            emp = (await db.execute(select(Employee).where(Employee.full_name == e["full_name"]))).scalars().first()
        if not emp:
            emp = Employee(full_name=e["full_name"])
            db.add(emp)
        for k in ("position", "phone", "tg_user_id", "tg_username", "desk_zone"):
            if e.get(k) is not None:
                setattr(emp, k, e[k])
        emp.is_head = bool(e.get("is_head"))
        emp.is_director = bool(e.get("is_director"))
        emp.department_id = dep_id
        await db.flush()
        if emp.is_head and dep_id:
            (await db.get(Department, dep_id)).head_id = emp.id
        return emp.id


async def load(path: str) -> None:
    await init_db()
    org = load_yaml(path)
    for d in org.get("departments", []):
        dep_id = await _dep(d["name"])
        if d.get("group_chat_id"):
            async with session() as db:
                (await db.get(Department, dep_id)).group_chat_id = d["group_chat_id"]
                await _upsert_chat(db, d["group_chat_id"], "department", d["name"], department_id=dep_id)
    for e in org.get("employees", []):
        await upsert_employee(e)
    for c in org.get("clients", []):
        async with session() as db:
            cl = (await db.execute(select(Client).where(Client.name == c["name"]))).scalars().first()
            if not cl:
                cl = Client(name=c["name"])
                db.add(cl)
            cl.phone, cl.tg_chat_id, cl.credit_limit = c.get("phone"), c.get("tg_chat_id"), c.get("credit_limit", 0)
            await db.flush()
            if c.get("tg_chat_id"):
                await _upsert_chat(db, c["tg_chat_id"], "client", c["name"], client_id=cl.id)
            if c.get("opening_debt"):
                from app.models import LedgerEntry
                exists = (await db.execute(select(LedgerEntry).where(
                    LedgerEntry.client_id == cl.id, LedgerEntry.note == "Boshlang'ich qoldiq"))).scalars().first()
                if not exists:
                    db.add(LedgerEntry(client_id=cl.id, kind="sale", amount=c["opening_debt"],
                                       note="Boshlang'ich qoldiq", verified=True))
    for ch in org.get("chats", []):
        async with session() as db:
            await _upsert_chat(db, ch["tg_chat_id"], ch.get("kind", "general"), ch.get("title"))
    for r in org.get("reports", []):
        async with session() as db:
            emp = (await db.execute(select(Employee).where(Employee.full_name == r["employee"]))).scalars().first()
            if not emp:
                print(f"! Hisobot uchun xodim topilmadi: {r['employee']}")
                continue
            sch = (await db.execute(select(ReportSchedule).where(
                ReportSchedule.employee_id == emp.id, ReportSchedule.title == r["title"]))).scalars().first()
            if not sch:
                sch = ReportSchedule(employee_id=emp.id, title=r["title"], due_time=r["due_time"])
                db.add(sch)
            sch.due_time = r["due_time"]
            sch.weekdays = str(r.get("weekdays", "123456"))
            sch.tg_chat_id = r.get("tg_chat_id")
            sch.keywords = r.get("keywords")
    print("✅ Tashkilot ma'lumotlari yuklandi")


async def _upsert_chat(db, tg_chat_id: int, kind: str, title: str | None, **kw):
    c = (await db.execute(select(Chat).where(Chat.tg_chat_id == tg_chat_id))).scalars().first()
    if not c:
        c = Chat(tg_chat_id=tg_chat_id)
        db.add(c)
    c.kind, c.title, c.enabled = kind, title or c.title, True
    for k, v in kw.items():
        setattr(c, k, v)


if __name__ == "__main__":
    asyncio.run(load(sys.argv[1] if len(sys.argv) > 1 else "config/org.yaml"))
