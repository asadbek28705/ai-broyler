import os
import tempfile

_tmp = tempfile.mkdtemp()
# TEST_DATABASE_URL berilsa (CI'da PostgreSQL) - o'sha, aks holda vaqtinchalik SQLite
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL") or f"sqlite+aiosqlite:///{_tmp}/test.db"
os.environ["API_TOKEN"] = "test"
os.environ["DB_POOL"] = "false"
os.environ["TG_API_ID"] = ""
os.environ["TG_BOT_TOKEN"] = ""

import pytest  # noqa: E402

import app.all_models  # noqa: E402,F401
from app.db import Base, _engine  # noqa: E402


@pytest.fixture(autouse=True)
async def fresh_db():
    async with _engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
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
        db.add(Chat(tg_chat_id=-100900, kind="management", title="Rahbariyat", enabled=True))
        await db.flush()
        client_id = c.id
    return {"director": director, "head": head, "acc": acc, "client": client_id}


@pytest.fixture(autouse=True)
def dry_log():
    from app.telegram.messenger import clients
    clients.dry_run_log.clear()
    return clients.dry_run_log


@pytest.fixture(autouse=True)
def _isolated_call_log(tmp_path, monkeypatch):
    """Testlar haqiqiy data/last_calls.json ga yozmasin."""
    from app.services import onboarding
    monkeypatch.setattr(onboarding, "_calls_file", lambda: tmp_path / "last_calls.json")
    from app.services import usage
    monkeypatch.setattr(usage, "FILE", tmp_path / "usage.json")
    from app.services import quiet
    monkeypatch.setattr(quiet, "FILE", tmp_path / "quiet_queue.json")
    monkeypatch.setattr(quiet, "is_quiet", lambda t=None: False)
