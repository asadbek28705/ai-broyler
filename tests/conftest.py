import os
import tempfile

_tmp = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_tmp}/test.db"
os.environ["API_TOKEN"] = "test"
os.environ["TG_API_ID"] = ""
os.environ["TG_BOT_TOKEN"] = ""

import pytest  # noqa: E402

from app.db import Base, _engine, init_db  # noqa: E402


@pytest.fixture(autouse=True)
async def fresh_db():
    await init_db()
    yield
    async with _engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)


@pytest.fixture
async def org():
    from app.seed import upsert_employee
    from app.db import session
    from app.models import Client, Chat

    director = await upsert_employee({"full_name": "Direktor", "department": "Rahbariyat", "is_director": True,
                                      "tg_user_id": 1})
    head = await upsert_employee({"full_name": "Bosh Buxgalter", "department": "Buxgalteriya", "is_head": True,
                                  "tg_user_id": 2})
    acc = await upsert_employee({"full_name": "Buxgalter Aziza", "department": "Buxgalteriya", "tg_user_id": 3,
                                 "desk_zone": "buxgalteriya.stol_1"})
    async with session() as db:
        c = Client(name="Ali aka", tg_chat_id=-100500)
        db.add(c)
        db.add(Chat(tg_chat_id=-100900, kind="management", title="Rahbariyat"))
        await db.flush()
        client_id = c.id
    return {"director": director, "head": head, "acc": acc, "client": client_id}


@pytest.fixture(autouse=True)
def dry_log():
    from app.telegram.messenger import clients
    clients.dry_run_log.clear()
    return clients.dry_run_log
