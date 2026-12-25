"""Barcha sozlamalar .env faylidan o'qiladi."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]  # loyiha ildizi (config/, data/, .env shu yerda)
APP_DIR = Path(__file__).resolve().parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    # --- Umumiy ---
    company_name: str = "Chorkesar Broyler"
    timezone: str = "Asia/Tashkent"
    database_url: str = f"sqlite+aiosqlite:///{ROOT / 'data' / 'agent.db'}"
    api_token: str = "change-me"
    cookie_secure: bool = False  # HTTPS serverda True
    db_pool: bool = True  # testlarda False (har test o'z event loop'ida)  # kamera serveri va admin panel uchun maxfiy kalit
    api_host: str = "0.0.0.0"
    api_port: int = 8080

    # --- Claude (agentning "miyasi") ---
    anthropic_api_key: str | None = None
    llm_model: str = "claude-opus-5-5"
    llm_effort: str = "medium"  # low | medium | high
    llm_fallbacks: bool = True  # server tomonidagi zaxira model

    # --- Telegram: userbot (agent guruhda oddiy a'zo sifatida) ---
    tg_api_id: int | None = None
    tg_api_hash: str | None = None
    tg_session: str = str(ROOT / "data" / "agent_userbot")
    tg_agent_name: str = "Nazoratchi"
    # True: agent faqat Sozlash'da yoqilgan guruhlar va xodimlar bilan ishlaydi (shaxsiy akkaunt uchun majburiy)
    tg_allowlist: bool = True
    sign_messages: bool = True  # xabar boshida qaysi agent yozgani ("🧮 Buxgalter")

    # --- Telegram: rasmiy bot (tugmalar, buyruqlar) ---
    tg_bot_token: str | None = None

    # --- Rahbariyat ---
    director_tg_id: int | None = None  # direktor (kunlik hisobot, eng yuqori eskalatsiya)

    # --- Nazorat qoidalari (daqiqalarda) ---
    reply_wait_min: int = 30          # xabar o'qilgandan keyin javob kutish
    unread_wait_min: int = 60         # o'qilmagan xabarni qayta yuborish
    max_nags_before_escalation: int = 3
    task_checkin_default_min: int = 240
    desk_absence_alert_min: int = 20  # ish joyida yo'qlik chegarasi
    work_start: str = "08:00"
    work_end: str = "18:00"
    daily_summary_time: str = "20:00"

    # --- Kamera ---
    cameras_config: str = str(ROOT / "config" / "cameras.yaml")
    snapshots_dir: str = str(ROOT / "data" / "snapshots")
    vision_api_url: str = "http://127.0.0.1:8080"
    yolo_model: str = "yolo11n.pt"
    live_preview_sec: float = 1.0  # jonli ko'rinish kadrini yuborish oralig'i

    @field_validator("tg_api_id", "director_tg_id", "tg_api_hash", "tg_bot_token", "anthropic_api_key",
                     mode="before")
    @classmethod
    def _empty_to_none(cls, v):
        return None if v == "" else v


@lru_cache
def settings() -> Settings:
    return Settings()


def load_yaml(path: str | Path) -> dict:
    p = Path(path)
    if not p.exists():
        return {}
    return yaml.safe_load(p.read_text(encoding="utf-8")) or {}


@lru_cache
def policy() -> dict:
    return load_yaml(ROOT / "config" / "policy.yaml")
