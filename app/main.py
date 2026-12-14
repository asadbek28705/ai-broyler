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
from app.telegram import bot as tg_bot
from app.telegram import userbot


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    s = settings()
    await init_db()

    tasks = []
    ub = await userbot.start()
    if ub:
        tasks.append(ub.run_until_disconnected())
    bot = await tg_bot.start()
    if bot:
        tasks.append(tg_bot.poll(bot))
    if not ub and not bot:
        logging.warning("Telegram ulanmagan - agent faqat [DRY] rejimda ishlaydi")

    sch = scheduler.build()
    sch.start()

    server = uvicorn.Server(uvicorn.Config(api_app, host=s.api_host, port=s.api_port, log_level="info"))
    tasks.append(server.serve())
    await asyncio.gather(*tasks)


if __name__ == "__main__":
    asyncio.run(main())
