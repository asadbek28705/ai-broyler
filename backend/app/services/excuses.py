"""Uzrlarni baholash. Qaror kodda qat'iy belgilanadi - AI faqat toifani aniqlaydi."""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import func, select

from app.config import policy
from app.db import now, session
from app.models import Excuse, MeetingInvite

ACCEPTED = set(policy().get("excuses", {}).get("accepted", {}).keys()) or {
    "illness", "family_emergency", "accident", "official_duty", "approved_leave", "company_business",
}
ALL_CATEGORIES = sorted(ACCEPTED | {"personal_business", "forgot", "no_time", "tired", "other"})


def is_accepted(category: str) -> bool:
    return category in ACCEPTED


async def register(employee_id: int, category: str, text: str, ref_type: str | None = None,
                   ref_id: int | None = None) -> dict:
    accepted = is_accepted(category)
    limit = policy().get("excuses", {}).get("monthly_excuse_limit", 3)
    async with session() as db:
        ex = Excuse(employee_id=employee_id, category=category, text=text, accepted=accepted,
                    ref_type=ref_type, ref_id=ref_id)
        db.add(ex)
        await db.flush()
        if ref_type == "meeting" and ref_id:
            inv = (await db.execute(select(MeetingInvite).where(
                MeetingInvite.meeting_id == ref_id, MeetingInvite.employee_id == employee_id))).scalar_one_or_none()
            if inv:
                inv.status = "excused" if accepted else "pending"
                inv.excuse_id = ex.id
        month_count = (await db.execute(select(func.count(Excuse.id)).where(
            Excuse.employee_id == employee_id, Excuse.accepted.is_(True),
            Excuse.created_at > now() - timedelta(days=30)))).scalar_one()
        ex_id = ex.id

    result = {"excuse_id": ex_id, "accepted": accepted, "category": category,
              "accepted_this_month": month_count}
    if accepted:
        result["instruction"] = ("Uzr QABUL QILINDI. Xodimga muloyim javob bering, ruxsat bering, "
                                 "kerak bo'lsa tezroq tuzalishini tilang.")
        if month_count > limit:
            result["instruction"] += (f" Diqqat: bu oyda {month_count}-uzr - limit {limit}. "
                                      "Bo'lim boshlig'iga 'excuse_limit' bilan escalate qiling.")
    else:
        result["instruction"] = ("Uzr QABUL QILINMADI. Xodimga hurmat bilan, lekin qat'iy ayting: bu sabab "
                                 "uzrli emas, kelishi/bajarishi shart. Qo'rqitmang, jazo haqida gapirmang. "
                                 "Agar yana rad etsa - escalate qilib bo'lim boshlig'idan so'rang.")
    return result
