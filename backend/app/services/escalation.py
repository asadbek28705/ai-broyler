"""Muammoni bo'lim boshlig'iga (u bo'lmasa direktorga) yetkazish va qarorini kutish."""
from __future__ import annotations

import html
from datetime import timedelta

from sqlalchemy import select

from app.config import policy, settings
from app.db import now, session
from app.models import AuditLog, Department, Employee, Escalation
from app.telegram.messenger import Button, send_to_employee

KIND_TITLES = {
    "no_reply": "Xabarlarga javob bermayapti",
    "task_overdue": "Topshiriq bajarilmayapti",
    "report_missing": "Hisobot tashlanmadi",
    "meeting_absent": "Yig'ilishga kelmadi",
    "absence": "Ish joyida yo'q",
    "excuse_rejected": "Uzrsiz sabab bilan kelmayapti",
    "excuse_limit": "Tez-tez uzr aytmoqda",
    "suspicious": "Kamera: shubhali holat",
    "debt": "Mijoz qarzi",
    "discrepancy": "Mahsulot hisobida farq",
    "other": "Muammo",
}


async def find_head(employee_id: int | None, department_id: int | None = None) -> Employee | None:
    async with session() as db:
        dep_id = department_id
        if employee_id and not dep_id:
            emp = await db.get(Employee, employee_id)
            dep_id = emp.department_id if emp else None
        if dep_id:
            dep = await db.get(Department, dep_id)
            if dep and dep.head_id and dep.head_id != employee_id:
                return await db.get(Employee, dep.head_id)
        # bo'lim boshlig'i yo'q yoki xodimning o'zi boshliq -> direktor
        return (await db.execute(select(Employee).where(Employee.is_director.is_(True)))).scalars().first()


async def escalate(
    kind: str,
    summary: str,
    *,
    subject_employee_id: int | None = None,
    department_id: int | None = None,
    ref_type: str | None = None,
    ref_id: int | None = None,
    question: str | None = None,
    snapshot: str | None = None,
) -> Escalation:
    """Eskalatsiya yaratadi va rahbardan 'nima qilay?' deb so'raydi.

    Bir xil ob'ekt bo'yicha ochiq eskalatsiya bo'lsa, takrorlamaydi.
    """
    async with session() as db:
        if ref_type and ref_id:
            dup = (await db.execute(select(Escalation).where(
                Escalation.ref_type == ref_type, Escalation.ref_id == ref_id,
                Escalation.kind == kind, Escalation.status != "resolved"))).scalars().first()
            if dup:
                return dup

    head = await find_head(subject_employee_id, department_id)
    subj = None
    if subject_employee_id:
        async with session() as db:
            subj = await db.get(Employee, subject_employee_id)
        if subj is not None and not subj.active:      # faol bo'lmagan (eski sinov) xodim - hech kimga yozilmaydi
            async with session() as db:
                esc = Escalation(kind=kind, subject_employee_id=subject_employee_id, summary=summary,
                                 ref_type=ref_type, ref_id=ref_id, status="resolved",
                                 head_decision="faol xodim emas - yuborilmadi")
                db.add(esc)
                await db.flush()
                return esc

    async with session() as db:
        esc = Escalation(kind=kind, subject_employee_id=subject_employee_id,
                         head_id=head.id if head else None, summary=summary,
                         ref_type=ref_type, ref_id=ref_id, status="waiting_head")
        db.add(esc)
        db.add(AuditLog(actor="agent", action="escalate", details=f"{kind}: {summary[:300]}"))
        await db.flush()
        esc_id = esc.id

    recipients = [head] if head else []
    if head and head.is_director:            # bo'lim boshlig'i yo'q - barcha katta boshliqlarga
        from app.services.people import directors
        recipients = await directors() or [head]
    for head in recipients:
        title = KIND_TITLES.get(kind, kind)
        from app.services.people import address
        lines = [f"{html.escape(address(head))}, ⚠️ <b>{title}</b> (#{esc_id})"]
        if subj:
            lines.append(html.escape(f"Xodim: {subj.full_name}" + (f" ({subj.position})" if subj.position else "")))
        lines.append(html.escape(summary))
        lines.append("")
        lines.append(html.escape(question) if question else "Nima qilay? Javobingizni shu xabarga reply qilib yozing.")
        opts = policy().get("escalation", {}).get("head_options", [])
        buttons = [[Button(o, f"esc:{esc_id}:{i}")] for i, o in enumerate(opts)] or None
        await send_to_employee(head, "\n".join(lines), kind="escalation", ref_type="escalation",
                               ref_id=esc_id, requires_reply=True, buttons=buttons, file=snapshot)
    return esc


async def record_decision(escalation_id: int, decision: str) -> Escalation | None:
    async with session() as db:
        esc = await db.get(Escalation, escalation_id)
        if not esc:
            return None
        esc.head_decision = decision
        esc.status = "resolved"
        esc.resolved_at = now()
        db.add(AuditLog(actor="head", action="decision", details=f"#{escalation_id}: {decision}"))
        return esc


async def check_stale_escalations() -> None:
    """Bo'lim boshlig'i javob bermasa - direktorga ko'taradi."""
    hours = policy().get("escalation", {}).get("head_reply_hours", 3)
    cutoff = now() - timedelta(hours=hours)
    async with session() as db:
        stale = (await db.execute(select(Escalation).where(
            Escalation.status == "waiting_head", Escalation.created_at < cutoff))).scalars().all()
        for esc in stale:
            esc.status = "open"  # direktorga bir marta yuboriladi
    from app.services.people import address, directors
    dirs = await directors()
    for esc in stale:
        for director in dirs:
            if esc.head_id == director.id:
                continue
            await send_to_employee(
                director,
                f"{html.escape(address(director))}, ⏫ #{esc.id} bo'yicha bo'lim boshlig'i {hours} soatdan beri "
                f"javob bermadi.\n{KIND_TITLES.get(esc.kind, esc.kind)}: {html.escape(esc.summary)}\nNima qilay?",
                kind="escalation", ref_type="escalation", ref_id=esc.id, requires_reply=True)


def director_id() -> int | None:
    return settings().director_tg_id
