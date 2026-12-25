"""Barcha modellarni bir joyda import qiladi (create_all va Alembic uchun)."""
from app import models  # noqa: F401
from app.auth import models as auth_models  # noqa: F401
