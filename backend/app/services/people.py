"""Boshliqlar va murojaat qilish."""
from __future__ import annotations

from sqlalchemy import select

from app.db import session
from app.models import Employee


async def directors() -> list[Employee]:
    """Barcha katta boshliqlar (bir nechta bo'lishi mumkin)."""
    async with session() as db:
        return list((await db.execute(select(Employee).where(
            Employee.is_director.is_(True), Employee.active.is_(True)).order_by(Employee.id))).scalars())


def address(e: Employee | None) -> str:
    """Odamga qanday murojaat qilinadi: belgilangan bo'lsa o'sha ("Asadbek aka"), bo'lmasa ismi."""
    if not e:
        return ""
    return e.address_as or e.full_name.split()[0]


def _norm_words(name: str) -> set[str]:
    import re
    cyr = {"а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "yo", "ж": "j", "з": "z", "и": "i",
           "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t",
           "у": "u", "ф": "f", "х": "x", "ц": "s", "ч": "ch", "ш": "sh", "щ": "sh", "ъ": "", "ы": "i", "ь": "",
           "э": "e", "ю": "yu", "я": "ya", "ў": "o'", "қ": "q", "ғ": "g'", "ҳ": "h"}
    s = "".join(cyr.get(ch, ch) for ch in name.lower())
    s = s.replace("ʻ", "'").replace("‘", "'").replace("’", "'")
    s = s.replace("yo", "e").replace("ye", "e").replace("y", "i").replace("o'", "u").replace("g'", "g")
    s = s.replace("x", "h").replace("'", "")   # Қаҳрамон / Қахрамон / Qahramon / Qaxramon - bir xil
    return {w for w in re.findall(r"[a-zа-я]+", s) if len(w) >= 4}


async def find_similar(db, full_name: str, department_id: int | None = None) -> Employee | None:
    """Telegrami bog'lanmagan, ismi/familiyasi mos keladigan xodim (masalan "Iles Kulamatov" = "Kulamatov Ilyos")."""
    from sqlalchemy import select
    words = _norm_words(full_name)
    if not words:
        return None
    q = select(Employee).where(Employee.active.is_(True), Employee.tg_user_id.is_(None), Employee.is_director.is_(False))
    if department_id:
        q = q.where(Employee.department_id == department_id)
    best, score = None, 0
    for e in (await db.execute(q)).scalars():
        s = len(words & _norm_words(e.full_name))
        if s > score:
            best, score = e, s
    return best if score >= (2 if not department_id else 1) else None


PHONE_RE = None


def _phone_re():
    import re
    global PHONE_RE
    if PHONE_RE is None:
        PHONE_RE = re.compile(r"(?:\+?998|\b)[\s\-()]*(\d{2})[\s\-()]*(\d{3})[\s\-]*(\d{2})[\s\-]*(\d{2})\b")
    return PHONE_RE


def norm_phone(s: str) -> str | None:
    m = _phone_re().search(s or "")
    return f"+998{''.join(m.groups())}" if m else None


def phone_from_texts(full_name: str, texts: list[str]) -> str | None:
    """Bo'lim profili / tanishuv yozuvlaridan shu odam ismi bor qatordagi telefon raqamini topadi."""
    words = _norm_words(full_name)
    if len(words) < 2:   # bitta so'zli ism (Zair, Asadbek) - qaysi odamniki ekanini aniq bilib bo'lmaydi
        return None
    for t in texts:
        for line in (t or "").splitlines():
            for part in line.split(";"):
                if len(words & _norm_words(part)) >= 2:
                    p = norm_phone(part)
                    if p:
                        return p
    return None


async def knowledge_texts(db) -> list[str]:
    """Agent o'rgangan barcha matnlar: bo'lim profillari, tanishuv javoblari, eslatmalar."""
    import json

    from sqlalchemy import select

    from app.models import AgentNote, Department, Onboarding
    out = [d.profile for d in (await db.execute(select(Department))).scalars() if d.profile]
    for o in (await db.execute(select(Onboarding))).scalars():
        if o.summary:
            out.append(o.summary)
        try:
            out += [str(n.get("answer", "")) for n in json.loads(o.notes or "[]")]
        except ValueError:
            pass
    out += [n.text for n in (await db.execute(select(AgentNote))).scalars()]
    return out
