"""Agent "miyasi": Claude + asboblar bilan ishlash sikli."""
from __future__ import annotations

import base64
import json
import logging
import mimetypes
from pathlib import Path

import asyncio

import anthropic
from sqlalchemy import select

from app.brain.prompts import system_prompt
from app.brain.roles import ROLES, activity, current_role, pick_role
from app.brain.tools import Ctx, execute, tools_for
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
        _client = (anthropic.AsyncAnthropic(api_key=key, max_retries=4) if key
                   else anthropic.AsyncAnthropic(max_retries=4))
    return _client


def _tools_payload(role: str) -> list[dict]:
    tools = [dict(t) for t in tools_for(role)]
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
            head = head if head and head.active else None
            if not head and not (await db.execute(select(Employee.id).where(
                    Employee.department_id == d.id, Employee.active.is_(True)).limit(1))).first():
                continue      # bo'sh / eski sinov bo'limi
            org.append(f"- {d.name} (id={d.id}), boshliq: {head.full_name + f' (id={head.id})' if head else '-'}")
        dirs = (await db.execute(select(Employee).where(Employee.is_director.is_(True)))).scalars().all()
        parts.append("Bo'limlar:\n" + ("\n".join(org) or "- (kiritilmagan)")
                     + "".join(f"\nKatta boshliq: {d.full_name} (id={d.id}, murojaat: \"{d.address_as or d.full_name}\")"
                               for d in dirs))

        groups = (await db.execute(select(Chat).where(Chat.enabled.is_(True), Chat.tg_chat_id < 0))).scalars().all()
        parts.append("Siz a'zo va ulangan Telegram guruhlar (faqat shularga yoza olasiz, boshqa guruh yo'q):\n"
                     + ("\n".join(f"- \"{g.title}\" (tg_chat_id={g.tg_chat_id}, turi={g.kind})" for g in groups)
                        or "- (hech biri)"))

        if ctx.chat_id is not None:
            chat = (await db.execute(select(Chat).where(Chat.tg_chat_id == ctx.chat_id))).scalars().first()
            desc = (f"Chat: {(chat.title if chat else None) or ''} (tg_chat_id={ctx.chat_id}, "
                    f"turi={chat.kind if chat else ('private' if ctx.chat_id > 0 else 'general')})")
            if chat and chat.client_id:
                c = await db.get(Client, chat.client_id)
                desc += f"\nBu mijoz guruhi: {c.name} (client_id={c.id})"
            if ctx.chat_id < 0:   # shu guruh haqida o'rganilgan bilim (kunlik o'rganishdan)
                from app.models import AgentNote
                gn = (await db.execute(select(AgentNote).where(AgentNote.subject == f"group:{ctx.chat_id}").order_by(
                    AgentNote.id.desc()).limit(2))).scalars().all()
                if gn:
                    desc += "\nBu guruh haqida bilganlaringiz:\n" + "\n".join(n.text[:1200] for n in reversed(gn))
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
            parts.append(f"Yozuvchi: {e.full_name} (employee_id={e.id}, murojaat: \"{e.address_as or e.full_name}\"), "
                         f"lavozim: {e.position or '-'}, "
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
            from app.services import onboarding as onb
            ob = await onb.active_for(e.id)
            if ob:
                parts.append(onb.context_text(ob, e, dep))
            know = await onb.knowledge_text(None if e.is_director else e.department_id)
            if know:
                parts.append("=== Bo'limlar haqida o'rganilgan bilim ===\n" + know[:12000])
            if e.is_head or e.is_director:
                escs = (await db.execute(select(Escalation).where(
                    Escalation.head_id == e.id, Escalation.status != "resolved"))).scalars().all()
                if escs:
                    parts.append("Bu rahbardan javob kutilayotgan eskalatsiyalar:\n" + "\n".join(
                        f"- #{x.id} [{x.kind}] xodim_id={x.subject_employee_id}: {x.summary[:250]}" for x in escs))
        elif ctx.chat_id is not None:
            parts.append("Yozuvchi xodimlar ro'yxatida yo'q (mijoz yoki begona bo'lishi mumkin).")

    if ctx.voice:
        parts.append("=== TELEFON SUHBATI ===\nSiz hozir Telegram qo'ng'irog'ida jonli gaplashyapsiz. Gapingizni FAQAT "
                     "reply asbobi bilan ayting - u ovozga aylanadi. 1-3 qisqa, tabiiy, muloyim gap; emoji, HTML, "
                     "ro'yxat, qavs ishlatmang; raqamlarni og'zaki aytiladigan qilib yozing. Suhbatdoshni diqqat bilan "
                     "tinglang, uning gapiga javob bering, keyin kerakli savolni bering. Javoblarni odatdagidek "
                     "saqlang (masalan save_onboarding_answer).")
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


async def run(trigger: str, ctx: Ctx, role: str | None = None) -> list[str]:
    """Bitta hodisani qayta ishlaydi. Agent yuborgan xabarlar ro'yxatini qaytaradi."""
    role = role if role in ROLES else pick_role(trigger, has_media=bool(ctx.media_path))
    token = current_role.set(role)
    await activity("working", trigger.splitlines()[0][:200] if trigger else None, agent=role)
    try:
        if not settings().anthropic_api_key:
            await _ai_unavailable(ctx, "sun'iy intellekt kaliti hali kiritilmagan")
            return ctx.sent
        sent = await _run(trigger, ctx, role)
        transient = bool(ctx.ai_error) and ("aloqa yo'q" in ctx.ai_error or "chegarasiga" in ctx.ai_error)
        if transient:
            # vaqtinchalik uzilish: darrov "javob bera olmayman" demaymiz - 2, 5, 10 daqiqadan keyin qayta urinamiz
            attempt = ctx.retry_n
            if attempt < 3 and not ctx.sent:
                import copy
                delay = (120, 300, 600)[attempt]
                log.warning("Claude bilan aloqa yo'q - %d soniyadan keyin qayta urinaman (%d)", delay, attempt + 1)
                c2 = copy.copy(ctx)
                c2.ai_error, c2.sent = None, []
                c2.retry_n = attempt + 1
                asyncio.get_running_loop().create_task(_retry_later(delay, trigger, c2, role))
                return sent
        if ctx.ai_error:
            await _ai_unavailable(ctx, ctx.ai_error)
        return sent
    except Exception:  # noqa: BLE001
        log.exception("agent xatosi")
        await _ai_unavailable(ctx, "ichki xato")
        return ctx.sent
    finally:
        await activity("idle", None, agent=role)
        current_role.reset(token)


async def _run(trigger: str, ctx: Ctx, role: str) -> list[str]:
    s = settings()
    content: list[dict] = []
    if ctx.media_path and (img := _image_block(ctx.media_path)):
        content.append(img)
    if ctx.media_path and ctx.media_path.lower().endswith((".xlsx", ".xlsm")):
        from app.services.excel import preview
        try:
            trigger += "\n\nIlova qilingan Excel fayl mazmuni:\n" + preview(ctx.media_path)[:30000]
        except Exception as e:  # noqa: BLE001
            trigger += f"\n(Excel faylni o'qib bo'lmadi: {e})"
    content.append({"type": "text", "text": await build_context(ctx, trigger)})
    messages: list[dict] = [{"role": "user", "content": content}]

    extra: dict = {}
    if s.llm_fallbacks:
        extra = {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}

    retries = 0
    step = 0
    while step < MAX_STEPS:
        step += 1
        _mark_cache(messages)
        try:
            resp = await client().beta.messages.create(
                model=s.llm_model,
                max_tokens=16000,
                system=[{"type": "text", "text": system_prompt(role), "cache_control": {"type": "ephemeral"}}],
                tools=_tools_payload(role),
                messages=messages,
                output_config={"effort": s.llm_effort},
                **extra,
            )
            try:
                from app.services import usage
                usage.record(getattr(resp, "model", s.llm_model) or s.llm_model, role, resp.usage)
            except Exception:  # noqa: BLE001
                log.debug("usage yozilmadi", exc_info=True)
        except (anthropic.APIConnectionError, anthropic.RateLimitError, anthropic.InternalServerError) as e:
            if retries < 3:                     # internet uzilishi / vaqtinchalik xato - biroz kutib qayta urinamiz
                retries += 1
                step -= 1
                log.warning("Claude vaqtincha ishlamadi (%s), %d-urinish", type(e).__name__, retries)
                await asyncio.sleep((5, 15, 40)[retries - 1])
                continue
            if isinstance(e, anthropic.RateLimitError):
                log.warning("Claude rate limit")
                ctx.ai_error = "sun'iy intellekt so'rovlar chegarasiga yetdi, birozdan keyin qayta urinaman"
            else:
                log.error("Claude ulanish xatosi: %s", e)
                ctx.ai_error = "sun'iy intellekt bilan aloqa yo'q (internet)"
            break
        except anthropic.RateLimitError:
            log.warning("Claude rate limit")
            ctx.ai_error = "sun'iy intellekt so'rovlar chegarasiga yetdi, birozdan keyin qayta urinaman"
            break
        except anthropic.AuthenticationError:
            log.error("Claude kaliti noto'g'ri")
            ctx.ai_error = "sun'iy intellekt kaliti noto'g'ri yoki bekor qilingan"
            break
        except anthropic.APIStatusError as e:
            log.error("Claude API xato %s: %s", e.status_code, e.message)
            ctx.ai_error = ("sun'iy intellekt hisobida mablag' tugagan" if e.status_code in (400, 402) and
                            "credit" in str(e.message).lower() else f"sun'iy intellekt xatosi ({e.status_code})")
            break
        except anthropic.APIConnectionError as e:
            log.error("Claude ulanish xatosi: %s", e)
            ctx.ai_error = "sun'iy intellekt bilan aloqa yo'q (internet)"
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
            args = u.input if isinstance(u.input, dict) else json.loads(u.input)
            if u.name not in ("delegate",):
                await activity("escalating" if u.name == "escalate" else
                               "meeting" if u.name == "schedule_meeting" else "tool",
                               _describe(u.name, args), agent=role)
            out, is_err = await execute(ctx, u.name, args)
            log.info("tool %s(%s) -> %s", u.name, json.dumps(u.input, ensure_ascii=False)[:200], out[:200])
            results.append({"type": "tool_result", "tool_use_id": u.id, "content": out, "is_error": is_err})
        messages.append({"role": "user", "content": results})
    return ctx.sent


TOOL_VERBS = {
    "reply": "javob yozdi", "send_message": "xabar yubordi", "create_task": "topshiriq berdi",
    "update_task": "topshiriqni yangiladi", "record_payment": "to'lovni yozdi", "record_credit_sale": "qarzga sotuvni yozdi",
    "escalate": "rahbarga yetkazdi", "schedule_meeting": "yig'ilish belgiladi", "register_excuse": "uzrni ko'rib chiqdi",
    "get_stats": "statistikani hisobladi", "send_excel_report": "Excel hisobot tayyorladi", "ship_order": "buyurtmani jo'natdi",
    "create_order": "buyurtma qabul qildi", "stock_levels": "omborni tekshirdi", "camera_events": "kameralarni ko'rdi",
    "presence_report": "ish joyidagi vaqtni hisobladi", "list_debtors": "qarzdorlarni ko'rdi",
}


def _describe(name: str, args: dict) -> str:
    verb = TOOL_VERBS.get(name, name)
    detail = args.get("text") or args.get("title") or args.get("summary") or args.get("message") or ""
    if "amount" in args:
        detail = f"{args['amount']:,.0f} so'm".replace(",", " ") + (f" - {detail}" if detail else "")
    return f"{verb}: {str(detail)[:160]}" if detail else verb


def _mark_cache(messages: list[dict]) -> None:
    """Suhbatning oxirgi blokini kesh nuqtasi qiladi: keyingi qadamlarda butun oldingi qism keshdan o'qiladi
    (10 baravar arzon). Kesh nuqtasi bittadan oshmasligi uchun eskisi olib tashlanadi."""
    for m in messages:
        c = m.get("content")
        if isinstance(c, list):
            for b in c:
                if isinstance(b, dict):
                    b.pop("cache_control", None)
    last = messages[-1].get("content") if messages else None
    if isinstance(last, list) and last and isinstance(last[-1], dict):
        last[-1]["cache_control"] = {"type": "ephemeral"}


async def _retry_later(delay: int, trigger: str, ctx: Ctx, role: str) -> None:
    await asyncio.sleep(delay)
    await run(trigger, ctx, role)


async def _ai_unavailable(ctx: Ctx, why: str) -> None:
    """AI ishlamasa jim qolmaydi: shaxsiy yozishmada (yoki agentga murojaat qilinganda) ochiq aytadi."""
    from app.telegram.messenger import send
    log.warning("AI ishlamadi: %s", why)
    await activity("escalating", f"AI ishlamadi: {why}")
    if ctx.chat_id is None or ctx.sent:
        return
    if not (ctx.sender and ctx.sender.is_director):
        return            # oddiy xodimlarga texnik xato ko'rsatilmaydi (faqat rahbarlarga)
    private = ctx.chat_id > 0
    if private or ctx.reply_to:
        await send(ctx.chat_id, f"Xabaringiz qabul qilindi, lekin hozir javob bera olmayman: {why}. "
                                f"Administrator tuzatishi bilan qayta ishlayman.", reply_to=ctx.reply_to,
                   kind="system")
