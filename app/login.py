"""Agent Telegram akkauntiga bir marta kirish (sessiya faylini yaratadi).

    python -m app.login
"""
import asyncio

from app.telegram.userbot import make_client


async def main():
    c = make_client()
    await c.start()  # telefon raqam, SMS kod va (bo'lsa) 2FA parolni so'raydi
    me = await c.get_me()
    print(f"✅ Kirildi: {me.first_name} @{me.username} id={me.id}")
    await c.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
