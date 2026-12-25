"""Hammasini bitta jarayonda ishga tushiradi: API + userbot + bot + scheduler.

    python -m app.main
Kamera tahlili alohida (fermadagi GPU kompyuterda):  python -m app.vision.worker
"""
from __future__ import annotations

import asyncio
import logging

import uvicorn

from app import scheduler
from app.api import app as api_app
from app.config import settings
from app.db import init_db
from app import runtime


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    s = settings()
    await init_db()

    await runtime.start_all()

    sch = scheduler.build()
    sch.start()

    server = uvicorn.Server(uvicorn.Config(api_app, host=s.api_host, port=s.api_port, log_level="info"))
    await server.serve()


if __name__ == "__main__":
    asyncio.run(main())
