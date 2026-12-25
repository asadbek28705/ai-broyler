"""Boshqaruv buyruqlari.

    python -m app.cli create-user boshliq --role boss --name "Rustam Xolmatov" [--lang ru]
    python -m app.cli set-password boshliq
    python -m app.cli migrate
"""
from __future__ import annotations

import argparse
import asyncio
import getpass

from sqlalchemy import select

from app.auth import service
from app.auth.models import ROLES, User
from app.db import init_db, session


def _ask_password() -> str:
    while True:
        p1 = getpass.getpass("Parol (kamida 8 belgi): ")
        if p1 == getpass.getpass("Parolni takrorlang: ") and len(p1) >= 8:
            return p1
        print("Parollar mos emas yoki juda qisqa, qayta kiriting.")


async def _main(a) -> None:
    await init_db()
    if a.cmd == "create-user":
        u = await service.create_user(a.username, a.password or _ask_password(), a.name, a.role, a.lang)
        print(f"Foydalanuvchi yaratildi: {u.username} ({u.role})")
    elif a.cmd == "set-password":
        async with session() as db:
            u = (await db.execute(select(User).where(User.username == a.username.lower()))).scalar_one_or_none()
        if not u:
            raise SystemExit("Bunday foydalanuvchi yo'q")
        await service.set_password(u.id, a.password or _ask_password())
        print("Parol yangilandi, eski sessiyalar yopildi")
    elif a.cmd == "migrate":
        print("Baza tuzilmasi yangilandi")


def main() -> None:
    p = argparse.ArgumentParser(prog="app.cli")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create-user")
    c.add_argument("username")
    c.add_argument("--name", required=True)
    c.add_argument("--role", choices=ROLES, default="viewer")
    c.add_argument("--lang", choices=("uz", "ru"), default="uz")
    c.add_argument("--password", help="Faqat avtomatlashtirish uchun; aks holda so'raladi")
    s = sub.add_parser("set-password")
    s.add_argument("username")
    s.add_argument("--password")
    sub.add_parser("migrate")
    asyncio.run(_main(p.parse_args()))


if __name__ == "__main__":
    main()
