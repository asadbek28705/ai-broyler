"""Agent "miyasi": Claude + asboblar bilan ishlash sikli."""
from __future__ import annotations

import base64
import json
import logging
import mimetypes
from pathlib import Path

import anthropic
from sqlalchemy import select

from app.brain.prompts import system_prompt
from app.brain.tools import TOOLS, Ctx, execute
from app.config import settings
from app.db import now, session
from app.models import (
    Chat, Client, Department, Employee, Escalation, InboundMessage, OutboundMessage, ReportSchedule,
    ReportSubmission, Task,
)

log = logging.getLogger("agent")
MAX_STEPS = 12

_client: anthropic.AsyncAnthropic | None = None


def client() -> anthropic.AsyncAnthropic:
    global _client
    if _client is None:
        key = settings().anthropic_api_key
        _client = anthropic.AsyncAnthropic(api_key=key) if key else anthropic.AsyncAnthropic()
    return _client


def _tools_payload() -> list[dict]:
    tools = [dict(t) for t in TOOLS]
    tools[-1] = {**tools[-1], "cache_control": {"type": "ephemeral"}}
    return tools


async def build_context(ctx: Ctx, trigger: str) -> str:
    """Har chaqiruvda yangilanadigan vaziyat (kesh prefiksidan keyin turadi)."""
    parts = [f"Hozirgi vaqt: {now():%Y-%m-%d %H:%M} (Asia/Tashkent, {now():%A})"]
    async with session() as db:
        deps = (await db.execute(select(Department))).scalars().all()
        org = []
        for d in deps:
            head = await db.get(Employee, d.head_id) if d.head_id else None
            org.append(f"- {d.name} (id={d.id}), boshliq: {head.full_name + f' (id={head.id})' if head else '-'}")
        director = (await db.execute(select(Employee).where(Employee.is_director.is_(True)))).scalars().first()
        parts.append("Bo'limlar:\n" + ("\n".join(org) or "- (kiritilmagan)")
                     + (f"\nDirektor: {director.full_name} (id={director.id})" if director else ""))

        if ctx.chat_id is not None:
            chat = (await db.execute(select(Chat).where(Chat.tg_chat_id == ctx.chat_id))).scalars().first()
            desc = (f"Chat: {(chat.title if chat else None) or ''} (tg_chat_id={ctx.chat_id}, "
                    f"turi={chat.kind if chat else ('private' if ctx.chat_id > 0 else 'general')})")
            if chat and chat.client_id:
                c = await db.get(Client, chat.client_id)
                desc += f"\nBu mijoz guruhi: {c.name} (client_id={c.id})"
            if chat and chat.department_id:
                d = await db.get(Department, chat.department_id)
                desc += f"\nBu bo'lim guruhi: {d.name if d else ''} (department_id={chat.department_id})"
            parts.append(desc)

            hist = (await db.execute(select(InboundMessage).where(InboundMessage.tg_chat_id == ctx.chat_id).order_by(
                InboundMessage.created_at.desc()).limit(15))).scalars().all()
            outs = (await db.execute(select(OutboundMessage).where(OutboundMessage.tg_chat_id == ctx.chat_id).order_by(
                OutboundMessage.sent_at.desc()).limit(8))).scalars().all()
            lines = [(m.created_at, f"[{m.created_at:%H:%M}] {m.sender_name or m.tg_user_id}: "
                                    f"{(m.text or '')[:400]}{' [rasm]' if m.media_path else ''}") for m in hist]
            lines += [(o.sent_at, f"[{o.sent_at:%H:%M}] SIZ (agent): {o.text[:300]}") for o in outs]
            lines.sort(key=lambda x: x[0])
            if lines:
                parts.append("Chatdagi oxirgi xabarlar:\n" + "\n".join(l for _, l in lines[-20:]))

        if ctx.sender:
            e = ctx.sender
            dep = await db.get(Department, e.department_id) if e.department_id else None
            parts.append(f"Yozuvchi: {e.full_name} (employee_id={e.id}), lavozim: {e.position or '-'}, "
                         f"bo'lim: {dep.name if dep else '-'}, boshliq: {e.is_head}, direktor: {e.is_director}")
            tasks = (await db.execute(select(Task).where(Task.assignee_id == e.id, Task.status.in_(
                ["open", "in_progress", "blocked"])))).scalars().all()
            if tasks:
                parts.append("Uning ochiq topshiriqlari:\n" + "\n".join(
                    f"- #{t.id} {t.title} [{t.status}]" + (f", muddat {t.due_at:%d.%m %H:%M}" if t.due_at else "")
                    + (f", oxirgi holat: {t.last_update}" if t.last_update else "") for t in tasks))
            pend = (await db.execute(select(OutboundMessage).where(
                OutboundMessage.employee_id == e.id, OutboundMessage.requires_reply.is_(True),
                OutboundMessage.sent_at > now().replace(hour=0, minute=0)).order_by(
                OutboundMessage.sent_at.desc()).limit(5))).scalars().all()
            if pend:
                parts.append("Bugun unga yuborgan, javob kutgan xabarlaringiz:\n" + "\n".join(
                    f"- [{o.sent_at:%H:%M}] ({o.kind} {o.ref_type or ''}#{o.ref_id or ''}) {o.text[:200]}" for o in pend))
            reps = (await db.execute(select(ReportSchedule).where(ReportSchedule.employee_id == e.id,
                                                                  ReportSchedule.active.is_(True)))).scalars().all()
            for r in reps:
                done = (await db.execute(select(ReportSubmission).where(
                    ReportSubmission.schedule_id == r.id, ReportSubmission.for_date == now().date()))).scalars().first()
                parts.append(f"Hisobot jadvali: schedule_id={r.id} \"{r.title}\" muddat {r.due_time}, "
                             f"bugun {'tashlangan' if done else 'TASHLANMAGAN'}")
            if e.is_head or e.is_director:
                escs = (await db.execute(select(Escalation).where(
                    Escalation.head_id == e.id, Escalation.status != "resolved"))).scalars().all()
                if escs:
                    parts.append("Bu rahbardan javob kutilayotgan eskalatsiyalar:\n" + "\n".join(
                        f"- #{x.id} [{x.kind}] xodim_id={x.subject_employee_id}: {x.summary[:250]}" for x in escs))
        elif ctx.chat_id is not None:
            parts.append("Yozuvchi xodimlar ro'yxatida yo'q (mijoz yoki begona bo'lishi mumkin).")

    parts.append(f"=== HODISA ===\n{trigger}")
    return "\n\n".join(parts)


def _image_block(path: str) -> dict | None:
    p = Path(path)
    if not p.exists() or p.stat().st_size > 5_000_000:
        return None
    mt = mimetypes.guess_type(p.name)[0] or "image/jpeg"
    if mt not in ("image/jpeg", "image/png", "image/webp", "image/gif"):
        return None
    return {"type": "image", "source": {"type": "base64", "media_type": mt,
                                        "data": base64.b64encode(p.read_bytes()).decode()}}


async def run(trigger: str, ctx: Ctx) -> list[str]:
    """Bitta hodisani qayta ishlaydi. Agent yuborgan xabarlar ro'yxatini qaytaradi."""
    s = settings()
    content: list[dict] = []
    if ctx.media_path and (img := _image_block(ctx.media_path)):
        content.append(img)
    content.append({"type": "text", "text": await build_context(ctx, trigger)})
    messages: list[dict] = [{"role": "user", "content": content}]

    extra: dict = {}
    if s.llm_fallbacks:
        extra = {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}

    for _ in range(MAX_STEPS):
        try:
            resp = await client().beta.messages.create(
                model=s.llm_model,
                max_tokens=16000,
                system=[{"type": "text", "text": system_prompt(), "cache_control": {"type": "ephemeral"}}],
                tools=_tools_payload(),
                messages=messages,
                output_config={"effort": s.llm_effort},
                **extra,
            )
        except anthropic.RateLimitError:
            log.warning("Claude rate limit")
            break
        except anthropic.APIStatusError as e:
            log.error("Claude API xato %s: %s", e.status_code, e.message)
            break
        except anthropic.APIConnectionError as e:
            log.error("Claude ulanish xatosi: %s", e)
            break

        if resp.stop_reason == "refusal":
            log.warning("Model rad etdi: %s", getattr(resp, "stop_details", None))
            break
        messages.append({"role": "assistant", "content": resp.content})
        if resp.stop_reason == "pause_turn":
            continue
        uses = [b for b in resp.content if b.type == "tool_use"]
        if resp.stop_reason != "tool_use" or not uses:
            break
        results = []
        for u in uses:
            out, is_err = await execute(ctx, u.name, u.input if isinstance(u.input, dict) else json.loads(u.input))
            log.info("tool %s(%s) -> %s", u.name, json.dumps(u.input, ensure_ascii=False)[:200], out[:200])
            results.append({"type": "tool_result", "tool_use_id": u.id, "content": out, "is_error": is_err})
        messages.append({"role": "user", "content": results})
    return ctx.sent
