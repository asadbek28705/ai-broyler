"""Agentlar jamoasi. Har bir agent - o'z vazifasi, asboblari va virtual ofisdagi joyi bilan."""
from __future__ import annotations

import contextvars
import logging

from app.db import session

log = logging.getLogger("roles")

COMMON = ["reply", "send_message", "save_report_data", "get_report_data", "find_employee", "update_employee", "list_departments", "escalate", "record_head_decision",
          "remember", "recall", "delegate",
          # agentni o'rgatish va guruhlarni yoqish (katta boshliq buyrug'i bilan)
          "find_group_member", "register_department_head", "start_onboarding", "save_onboarding_answer",
          "set_onboarding_review", "finish_onboarding", "list_pending_groups", "enable_group", "call_employee", "call_with_message", "register_employee"]

ROLES: dict[str, dict] = {
    "nazoratchi": {
        "name": "Nazoratchi", "emoji": "🧭", "color": "#4f8cff", "room": "workspace",
        "about": "Topshiriqlar, yig'ilishlar, hisobot muddatlari, intizom, uzrlar, javob bermaganlarni nazorat qiladi.",
        "tools": ["create_task", "update_task", "list_tasks", "register_excuse", "schedule_meeting",
                  "meeting_response", "list_meetings", "submit_report", "list_report_schedules", "explain_absence"],
    },
    "buxgalter": {
        "name": "Buxgalter", "emoji": "🧮", "color": "#22c55e", "room": "accounting",
        "about": "Mijozlar qarzi, cheklar va to'lovlar, qarzga sotuv, xarajatlar. Cheklarni o'qiydi, "
                 "mijoz guruhiga qolgan qarzni yozadi.",
        "tools": ["find_client", "create_client", "record_credit_sale", "record_payment", "client_balance",
                  "list_debtors", "record_expense", "send_excel_report", "submit_report", "list_report_schedules"],
    },
    "kuzatuvchi": {
        "name": "Kuzatuvchi", "emoji": "📹", "color": "#f97316", "room": "cameras",
        "about": "Kameralarni kuzatadi: ish joyida yo'qlik, kech qolish, shubhali harakat, darvozadan chiqqan "
                 "mashinalar. Xodimdan sababini so'raydi.",
        "tools": ["camera_events", "presence_report", "explain_absence", "register_excuse"],
    },
    "omborchi": {
        "name": "Omborchi", "emoji": "📦", "color": "#eab308", "room": "warehouse",
        "about": "Ombor qoldig'i, buyurtmalar, jo'natmalar, so'yilgan go'sht hisobi, tarozi (rasm + tonna, "
                 "netto hisob).",
        "tools": ["create_order", "update_order", "list_orders", "ship_order", "stock_levels", "record_production",
                  "record_flock", "find_client", "create_client", "record_weighing", "update_weighing",
                  "list_weighings"],
    },
    "tahlilchi": {
        "name": "Tahlilchi", "emoji": "📊", "color": "#a855f7", "room": "manager",
        "about": "Direktor uchun statistika, kunlik/haftalik hisobotlar, Excel hisobotlar, do'kon savdosi.",
        "tools": ["get_stats", "list_debtors", "list_tasks", "camera_events", "presence_report", "stock_levels",
                  "list_orders", "send_excel_report", "record_shop_sale", "list_weighings"],
    },
}

current_role: contextvars.ContextVar[str] = contextvars.ContextVar("current_role", default="nazoratchi")

KEYWORDS = {
    "buxgalter": ("chek", "to'lov", "tolov", "to'ladim", "oplata", "qarz", "pul", "o'tkazdim", "perevod",
                  "kassa", "xarajat", "rasxod", "dolg", "akt sverka", "so'm", "sum"),
    "omborchi": ("buyurtma", "zakaz", "ombor", "sklad", "qoldiq", "ostatok", "yuk", "jo'nat", "otgruz",
                 "tonna", "kg", "tarozi", "vesy", "brutto", "netto", "so'yildi", "tovuq", "go'sht", "mashina", "tarozi", "yem", "o'lim", "padej"),
    "tahlilchi": ("statistika", "hisobot ber", "qancha", "nechta", "excel", "otchet ber", "tahlil", "grafik",
                  "bugun nima bo'ldi", "kunlik natija"),
    "kuzatuvchi": ("kamera", "kech qoldim", "joyimda", "chiqib ketdim", "ketyapman", "qaytaman",
                   "bankka", "tushlik"),
}


def pick_role(text: str | None, chat_kind: str | None = None, has_media: bool = False,
              ref_type: str | None = None, previous_agent: str | None = None) -> str:
    """Kiruvchi xabarni qaysi agent ko'rib chiqishini aniqlaydi."""
    if previous_agent in ROLES:
        return previous_agent
    if ref_type in ("absence",):
        return "kuzatuvchi"
    if ref_type in ("order",):
        return "omborchi"
    t = (text or "").lower()
    scores = {r: sum(1 for w in words if w in t) for r, words in KEYWORDS.items()}
    best = max(scores, key=scores.get)
    if chat_kind == "client":
        return "omborchi" if scores["omborchi"] > scores["buxgalter"] else "buxgalter"
    if has_media and chat_kind != "reports" and scores["omborchi"] <= scores["buxgalter"]:
        return "buxgalter"  # chek rasmi
    if scores[best] > 0:
        return best
    return "nazoratchi"


async def activity(state: str, text: str | None = None, *, agent: str | None = None, to: str | None = None):
    """Virtual ofis uchun agent faoliyatini yozadi."""
    from app.models import AgentActivity
    try:
        async with session() as db:
            db.add(AgentActivity(agent=agent or current_role.get(), state=state,
                                 text=(text or "")[:500], to_agent=to))
    except Exception:  # noqa: BLE001
        log.debug("activity yozilmadi", exc_info=True)


def signature(role: str) -> str:
    r = ROLES.get(role)
    return f"{r['emoji']} <b>{r['name']}</b>" if r else ""
