"""Agent akkaunti yangi guruhga qo'shilganda: guruhni yoqish, bo'limga bog'lash, rahbarlarga xabar.
Har kuni kechqurun: har bir faol guruhda kun davomida bo'lgan ishlardan bilim yig'ish (guruh nima uchun,
kim qanday hisobot tashlaydi, qachon, muammolar) - bitta qisqa AI chaqiruvi bilan.
"""
from __future__ import annotations

import html
import logging
import re
from datetime import timedelta

from sqlalchemy import select

from app.calls.voice import uz_latin
from app.db import now, session
from app.models import AgentNote, Chat, Department, Employee, InboundMessage, OutboundMessage

log = logging.getLogger("groups")


def _norm(s: str) -> str:
    s = uz_latin(s or "").lower().replace("‘", "'").replace("’", "'").replace("ʻ", "'")
    s = s.replace("o'", "u").replace("g'", "g").replace("'", "")   # go'sht ~ gusht, so'yish ~ suyish
    return re.sub(r"[^a-z0-9 ]+", " ", s)


async def match_department(title: str) -> Department | None:
    """Guruh nomidagi so'zlar bo'yicha bo'limni topadi (masalan "go'sht ombor" -> Go'sht ombori)."""
    t = _norm(title)
    async with session() as db:
        deps = (await db.execute(select(Department))).scalars().all()
    best, score = None, 0
    for d in deps:
        if d.name.startswith("Aniqlanmoqda"):
            continue
        words = [w for w in _norm(d.name).split() if len(w) >= 4]
        hit = sum(1 for w in words if w[:5] in t)
        sc = hit / len(words) + 0.01 * hit if words else 0
        if sc > score:
            best, score = d, sc
    return best if score >= 0.5 else None


async def on_joined(tg_chat_id: int, title: str | None, members: int | None = None, added_by: str | None = None) -> None:
    """Agent yangi guruhga qo'shildi (yoki o'chiq paytda qo'shilgan guruh topildi)."""
    from app.telegram.messenger import send
    async with session() as db:
        c = (await db.execute(select(Chat).where(Chat.tg_chat_id == tg_chat_id))).scalars().first()
        if c:
            return  # allaqachon ma'lum (yoqilgan yoki rahbar ataylab o'chirgan)
    dep = await match_department(title or "")
    async with session() as db:
        c = (await db.execute(select(Chat).where(Chat.tg_chat_id == tg_chat_id))).scalars().first()
        if not c:
            c = Chat(tg_chat_id=tg_chat_id)
            db.add(c)
        c.title = title or c.title
        c.enabled = True
        c.kind = "department" if dep else "work"
        c.department_id = dep.id if dep else None
        if dep and not dep.group_chat_id:
            d = await db.get(Department, dep.id)
            d.group_chat_id = tg_chat_id
        db.add(AgentNote(subject=f"group:{tg_chat_id}", text=(
            f"{now():%d.%m.%Y %H:%M}: agent \"{title}\" guruhiga qo'shildi"
            + (f" ({members} a'zo)" if members else "") + (f", qo'shgan: {added_by}" if added_by else "")
            + (f". Bo'lim: {dep.name}." if dep else ". Bo'limi hali aniqlanmagan.")
            + " Bugundan boshlab xabarlar kuzatiladi, hisobotlar saqlanadi, har kuni kechqurun guruh ishi o'rganiladi.")))
        bosses = (await db.execute(select(Employee).where(Employee.is_director.is_(True), Employee.active.is_(True)))).scalars().all()
    text = (f"🆕 <b>Yangi guruhga qo'shildim</b>: {html.escape(title or str(tg_chat_id), quote=False)}"
            + (f" · {members} a'zo" if members else "")
            + (f"\nBo'lim: <b>{html.escape(uz_latin(dep.name), quote=False)}</b>" if dep else "\nBo'limi hali aniqlanmagan — kuzatib, aniqlayman.")
            + "\nBugundan boshlab guruhni kuzataman: hisobotlarni o'qib saqlayman, tekshiraman va har kuni kechqurun "
              "guruh ishini o'rganib boraman.")
    for b in bosses:
        if b.tg_user_id:
            await send(b.tg_user_id, text, employee_id=b.id, kind="info")
    log.info("Yangi guruh yoqildi: %s (%s) bo'lim=%s", title, tg_chat_id, dep.name if dep else None)
    import asyncio
    asyncio.get_running_loop().create_task(greet_and_learn(tg_chat_id))


async def scan_new_groups() -> int:
    """Ishga tushganda: agent a'zo bo'lgan, lekin bazada umuman yo'q guruhlarni topib yoqadi."""
    from app.telegram.messenger import clients
    if clients.userbot is None:
        return 0
    async with session() as db:
        known = {c for (c,) in (await db.execute(select(Chat.tg_chat_id))).all()}
    n = 0
    async for d in clients.userbot.iter_dialogs(limit=300):
        if (d.is_group or d.is_channel) and not getattr(d.entity, "broadcast", False) and d.id not in known:
            await on_joined(d.id, d.name, getattr(d.entity, "participants_count", None))
            n += 1
    return n


LEARN_PROMPT = """Siz Chorkesar Broyler korxonasining AI nazoratchisisiz. Quyida bitta ish guruhining bugungi \
xabarlari va guruh haqida avval bilganlaringiz bor. Qisqa, aniq, o'zbek lotin yozuvida yozing:
1) Guruh nima uchun (qaysi bo'lim/ish).
2) Kim qanday hisobot yoki ma'lumot tashlaydi, soat nechada, qaysi shaklda (rasm, matn, Excel).
3) Bugun nima bo'ldi: asosiy raqamlar, topshiriqlar, kelishuvlar.
4) Muammolar, kechikishlar, nomuvofiqliklar.
5) Avvalgi bilimga qo'shiladigan YANGI qoidalar yoki tartiblar (bo'lmasa "yangi qoida yo'q").
Faqat xabarlarda bor narsani yozing, o'ylab topmang. 12 qatordan oshmasin."""


async def learn_group(c: Chat, min_msgs: int = 2) -> str | None:
    """Bitta guruhning bugungi xabarlaridan bilim yig'adi va AgentNote ga yozadi."""
    from app.brain.agent import client
    from app.config import settings
    since = now().replace(hour=0, minute=0, second=0, microsecond=0)
    async with session() as db:
        msgs = (await db.execute(select(InboundMessage).where(
            InboundMessage.tg_chat_id == c.tg_chat_id, InboundMessage.created_at >= since).order_by(
            InboundMessage.id))).scalars().all()
        outs = (await db.execute(select(OutboundMessage).where(
            OutboundMessage.tg_chat_id == c.tg_chat_id, OutboundMessage.sent_at >= since).order_by(
            OutboundMessage.id))).scalars().all()
        notes = (await db.execute(select(AgentNote).where(AgentNote.subject == f"group:{c.tg_chat_id}").order_by(
            AgentNote.id.desc()).limit(3))).scalars().all()
    lines = [f"{m.created_at:%H:%M} {m.sender_name or '?'}: {(m.text or '[rasm/fayl]')[:400]}" for m in msgs[-150:]]
    lines += [f"{o.sent_at:%H:%M} AGENT: {re.sub(r'<[^>]+>', '', o.text or '')[:200]}" for o in outs[-40:]]
    members = await _members_text(c.tg_chat_id)
    if len(msgs) < min_msgs and not members:
        return None
    lines.sort()
    prev = "\n".join(n.text for n in reversed(notes)) or "yo'q"
    try:
        resp = await client().messages.create(
            model=settings().llm_model, max_tokens=1200,
            messages=[{"role": "user", "content": f"{LEARN_PROMPT}\n\nGuruh: {c.title}\n\nA'zolar:\n{members}\n\n"
                                                  f"Avvalgi bilim:\n{prev}\n\nBugungi xabarlar:\n" + ("\n".join(lines) or "(hali yo'q)")}])
        try:
            from app.services import usage
            usage.record(settings().llm_model, "o'rganish", resp.usage)
        except Exception:  # noqa: BLE001
            pass
        text = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text").strip()
    except Exception:  # noqa: BLE001
        log.exception("guruh bilimi yig'ilmadi: %s", c.title)
        return None
    if text:
        async with session() as db:
            db.add(AgentNote(subject=f"group:{c.tg_chat_id}", text=f"{now():%d.%m.%Y %H:%M} o'rganish — {c.title}:\n{text}"))
    return text or None


async def _members_text(tg_chat_id: int) -> str:
    """Guruh a'zolari: ism va bazadagi lavozimi (bo'lsa)."""
    from app.telegram.messenger import clients
    if clients.userbot is None:
        return ""
    out = []
    try:
        async with session() as db:
            emps = {e.tg_user_id: e for e in (await db.execute(select(Employee).where(Employee.tg_user_id.is_not(None)))).scalars()}
        async for u in clients.userbot.iter_participants(tg_chat_id, limit=200):
            if getattr(u, "bot", False) or u.id == clients.agent_user_id:
                continue
            nm = " ".join(filter(None, [u.first_name, u.last_name])) or (u.username or str(u.id))
            e = emps.get(u.id)
            out.append(f"- {nm}" + (f" — {uz_latin(e.full_name)}, {uz_latin(e.position or '')}" if e else " — ro'yxatda yo'q"))
    except Exception:  # noqa: BLE001
        log.debug("a'zolar olinmadi", exc_info=True)
    return "\n".join(out)


async def learn_daily() -> int:
    """Har kuni kechqurun: har bir faol guruh bo'yicha bugungi bilim (1 ta AI chaqiruvi / guruh)."""
    async with session() as db:
        chats = (await db.execute(select(Chat).where(Chat.enabled.is_(True), Chat.kind != "private"))).scalars().all()
    done = 0
    for c in chats:
        if await learn_group(c):
            done += 1
    log.info("Kunlik guruh o'rganishi: %d guruh", done)
    return done


async def greet_and_learn(tg_chat_id: int) -> None:
    """Qo'shilgan guruhga darhol "qo'shildim" deb yozadi va guruhni o'rganadi."""
    import asyncio

    from app.telegram.messenger import send
    async with session() as db:
        c = (await db.execute(select(Chat).where(Chat.tg_chat_id == tg_chat_id))).scalars().first()
        dep = await db.get(Department, c.department_id) if c and c.department_id else None
    if not c:
        return
    await send(tg_chat_id, "🧭 <b>Nazoratchi</b>\nAssalomu alaykum! Guruhga qo'shildim ✅\n"
               + (f"Bu guruhni <b>{html.escape(uz_latin(dep.name), quote=False)}</b> bo'limi ishi sifatida kuzataman. " if dep else "")
               + "Hisobotlarni o'qib, tekshirib boraman. Savol bo'lsa, shu yerga yozing yoki @ai_nazoratchi deb belgilang — aniq javob beraman.",
               kind="info")
    await asyncio.sleep(5)
    await learn_group(c, min_msgs=0)


async def cleanup_old_notes(days: int = 60) -> None:
    async with session() as db:
        old = (await db.execute(select(AgentNote).where(
            AgentNote.subject.like("group:%"), AgentNote.created_at < now() - timedelta(days=days)))).scalars().all()
        for n in old:
            await db.delete(n)
