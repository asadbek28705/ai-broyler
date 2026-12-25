"""Lokal ishlab chiqish uchun PostgreSQL (Docker'siz). Serverda ishlatilmaydi.

    python -m app.devdb          # ishga tushiradi va DATABASE_URL ni chiqaradi
"""
from pathlib import Path

from app.config import ROOT


def start() -> str:
    import pgserver

    d = ROOT / "data" / "pg"
    d.mkdir(parents=True, exist_ok=True)
    srv = pgserver.get_server(str(d), cleanup_mode=None)
    srv.psql("SELECT 1 FROM pg_database WHERE datname='chorkesar'")
    exists = "1 row" in srv.psql("SELECT 1 FROM pg_database WHERE datname='chorkesar';")
    if not exists:
        srv.psql("CREATE DATABASE chorkesar;")
    return f"postgresql+asyncpg://postgres@/chorkesar?host={Path(d)}"


if __name__ == "__main__":
    print(start())
