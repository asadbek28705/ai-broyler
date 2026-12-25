"""Ma'lumotlar bazasi jadvallari."""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    BigInteger, Boolean, Date, DateTime, Float, ForeignKey, Integer, String, Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base, now


# ---------------------------------------------------------------- Tashkilot
class Department(Base):
    __tablename__ = "departments"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    head_id: Mapped[int | None] = mapped_column(ForeignKey("employees.id", use_alter=True))
    group_chat_id: Mapped[int | None] = mapped_column(BigInteger)
    # Agent bo'lim boshlig'idan o'rgangan bilim (suhbat orqali) va ma'lumot yetkazish qoidalari
    profile: Mapped[str | None] = mapped_column(Text)
    relay_rules: Mapped[str | None] = mapped_column(Text)


class Employee(Base):
    __tablename__ = "employees"
    id: Mapped[int] = mapped_column(primary_key=True)
    full_name: Mapped[str] = mapped_column(String(160))
    position: Mapped[str | None] = mapped_column(String(120))
    phone: Mapped[str | None] = mapped_column(String(32))
    tg_user_id: Mapped[int | None] = mapped_column(BigInteger, unique=True)
    tg_username: Mapped[str | None] = mapped_column(String(64))
    department_id: Mapped[int | None] = mapped_column(ForeignKey("departments.id"))
    is_head: Mapped[bool] = mapped_column(Boolean, default=False)
    is_director: Mapped[bool] = mapped_column(Boolean, default=False)
    desk_zone: Mapped[str | None] = mapped_column(String(64))  # kamera zonasi: "buxgalteriya.stol_1"
    address_as: Mapped[str | None] = mapped_column(String(60))  # qanday murojaat qilinadi: "Asadbek aka"
    active: Mapped[bool] = mapped_column(Boolean, default=True)

    department: Mapped[Department | None] = relationship(foreign_keys=[department_id])


class Chat(Base):
    """Agent a'zo bo'lgan Telegram guruh yoki shaxsiy chat."""
    __tablename__ = "chats"
    id: Mapped[int] = mapped_column(primary_key=True)
    tg_chat_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    title: Mapped[str | None] = mapped_column(String(200))
    # department | client | general | reports | private | management
    kind: Mapped[str] = mapped_column(String(20), default="general")
    department_id: Mapped[int | None] = mapped_column(ForeignKey("departments.id"))
    client_id: Mapped[int | None] = mapped_column(ForeignKey("clients.id"))
    # Agent faqat yoqilgan guruhlarda ishlaydi (shaxsiy akkaunt boshqa chatlarini o'qimaydi)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")


# ---------------------------------------------------------------- Xabarlar
class OutboundMessage(Base):
    """Agent yuborgan va javob/tasdiq kutilayotgan xabar."""
    __tablename__ = "outbound_messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    tg_chat_id: Mapped[int] = mapped_column(BigInteger)
    tg_message_id: Mapped[int | None] = mapped_column(BigInteger)
    via: Mapped[str] = mapped_column(String(10), default="userbot")  # userbot | bot
    agent: Mapped[str | None] = mapped_column(String(20))  # qaysi AI agent yubordi (nazoratchi, buxgalter...)
    employee_id: Mapped[int | None] = mapped_column(ForeignKey("employees.id"))
    text: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(30), default="info")  # task, meeting, report, followup, info
    ref_type: Mapped[str | None] = mapped_column(String(30))
    ref_id: Mapped[int | None] = mapped_column(Integer)
    requires_reply: Mapped[bool] = mapped_column(Boolean, default=False)
    sent_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    read_at: Mapped[datetime | None] = mapped_column(DateTime)
    replied_at: Mapped[datetime | None] = mapped_column(DateTime)
    acked_at: Mapped[datetime | None] = mapped_column(DateTime)
    nag_level: Mapped[int] = mapped_column(Integer, default=0)
    next_check_at: Mapped[datetime | None] = mapped_column(DateTime)
    resolved: Mapped[bool] = mapped_column(Boolean, default=False)


class InboundMessage(Base):
    __tablename__ = "inbound_messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    tg_chat_id: Mapped[int] = mapped_column(BigInteger, index=True)
    tg_message_id: Mapped[int] = mapped_column(BigInteger)
    tg_user_id: Mapped[int | None] = mapped_column(BigInteger)
    employee_id: Mapped[int | None] = mapped_column(ForeignKey("employees.id"))
    sender_name: Mapped[str | None] = mapped_column(String(160))
    text: Mapped[str | None] = mapped_column(Text)
    media_path: Mapped[str | None] = mapped_column(String(300))
    reply_to_msg_id: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


# ---------------------------------------------------------------- Vazifalar
class Task(Base):
    __tablename__ = "tasks"
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(300))
    description: Mapped[str | None] = mapped_column(Text)
    assignee_id: Mapped[int] = mapped_column(ForeignKey("employees.id"))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("employees.id"))
    tg_chat_id: Mapped[int | None] = mapped_column(BigInteger)
    due_at: Mapped[datetime | None] = mapped_column(DateTime)
    # open | in_progress | blocked | done | cancelled
    status: Mapped[str] = mapped_column(String(20), default="open")
    checkin_interval_min: Mapped[int] = mapped_column(Integer, default=240)
    next_checkin_at: Mapped[datetime | None] = mapped_column(DateTime)
    nag_level: Mapped[int] = mapped_column(Integer, default=0)
    last_update: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime)

    assignee: Mapped[Employee] = relationship(foreign_keys=[assignee_id])


class TaskUpdate(Base):
    __tablename__ = "task_updates"
    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id"))
    author_id: Mapped[int | None] = mapped_column(ForeignKey("employees.id"))
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


# ---------------------------------------------------------------- Uzrlar, ruxsat
class Excuse(Base):
    __tablename__ = "excuses"
    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id"))
    ref_type: Mapped[str | None] = mapped_column(String(30))  # meeting, task, absence, report
    ref_id: Mapped[int | None] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(String(40))  # illness, family_emergency, ... , other
    accepted: Mapped[bool] = mapped_column(Boolean)
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


# ---------------------------------------------------------------- Yig'ilishlar
class Meeting(Base):
    __tablename__ = "meetings"
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(300))
    agenda: Mapped[str | None] = mapped_column(Text)
    department_id: Mapped[int | None] = mapped_column(ForeignKey("departments.id"))
    organizer_id: Mapped[int | None] = mapped_column(ForeignKey("employees.id"))
    starts_at: Mapped[datetime] = mapped_column(DateTime)
    location: Mapped[str | None] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(20), default="scheduled")  # scheduled, done, cancelled
    reminded_60: Mapped[bool] = mapped_column(Boolean, default=False)
    reminded_15: Mapped[bool] = mapped_column(Boolean, default=False)
    escalation_id: Mapped[int | None] = mapped_column(ForeignKey("escalations.id"))


class MeetingInvite(Base):
    __tablename__ = "meeting_invites"
    id: Mapped[int] = mapped_column(primary_key=True)
    meeting_id: Mapped[int] = mapped_column(ForeignKey("meetings.id"))
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id"))
    # pending | accepted | excused | attended | absent
    status: Mapped[str] = mapped_column(String(20), default="pending")
    excuse_id: Mapped[int | None] = mapped_column(ForeignKey("excuses.id"))


# ---------------------------------------------------------------- Eskalatsiya
class Escalation(Base):
    """Muammo bo'lim boshlig'iga (yoki direktorga) yetkazilgan holat."""
    __tablename__ = "escalations"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(40))  # no_reply, task_overdue, suspicious, absence, debt, report_missing...
    subject_employee_id: Mapped[int | None] = mapped_column(ForeignKey("employees.id"))
    head_id: Mapped[int | None] = mapped_column(ForeignKey("employees.id"))
    summary: Mapped[str] = mapped_column(Text)
    ref_type: Mapped[str | None] = mapped_column(String(30))
    ref_id: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default="open")  # open, waiting_head, resolved
    head_decision: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime)


# ---------------------------------------------------------------- Hisobotlar
class ReportSchedule(Base):
    """Kim, qaysi hisobotni, qachongacha tashlashi kerak."""
    __tablename__ = "report_schedules"
    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id"))
    title: Mapped[str] = mapped_column(String(200))  # "Kunlik kassa hisoboti"
    due_time: Mapped[str] = mapped_column(String(5))  # "18:00"
    weekdays: Mapped[str] = mapped_column(String(20), default="1234567")  # 1=Du ... 7=Ya
    tg_chat_id: Mapped[int | None] = mapped_column(BigInteger)  # hisobot tashlanadigan guruh
    keywords: Mapped[str | None] = mapped_column(String(300))  # "kassa,hisobot"
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class ReportSubmission(Base):
    __tablename__ = "report_submissions"
    id: Mapped[int] = mapped_column(primary_key=True)
    schedule_id: Mapped[int] = mapped_column(ForeignKey("report_schedules.id"))
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id"))
    for_date: Mapped[date] = mapped_column(Date)
    text: Mapped[str | None] = mapped_column(Text)
    media_path: Mapped[str | None] = mapped_column(String(300))
    submitted_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    nag_level: Mapped[int] = mapped_column(Integer, default=0)


class ReportNag(Base):
    __tablename__ = "report_nags"
    id: Mapped[int] = mapped_column(primary_key=True)
    schedule_id: Mapped[int] = mapped_column(ForeignKey("report_schedules.id"))
    for_date: Mapped[date] = mapped_column(Date)
    level: Mapped[int] = mapped_column(Integer, default=0)
    last_at: Mapped[datetime] = mapped_column(DateTime, default=now)


# ---------------------------------------------------------------- Buxgalteriya
class Client(Base):
    __tablename__ = "clients"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), unique=True)
    phone: Mapped[str | None] = mapped_column(String(32))
    tg_chat_id: Mapped[int | None] = mapped_column(BigInteger)  # mijoz guruhi
    credit_limit: Mapped[float] = mapped_column(Float, default=0)
    note: Mapped[str | None] = mapped_column(Text)


class LedgerEntry(Base):
    """Mijoz hisob-kitobi: sale (+qarz), payment (-qarz), adjustment (±)."""
    __tablename__ = "ledger"
    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20))
    amount: Mapped[float] = mapped_column(Float)  # so'mda, har doim musbat
    product: Mapped[str | None] = mapped_column(String(100))
    weight_kg: Mapped[float | None] = mapped_column(Float)
    note: Mapped[str | None] = mapped_column(Text)
    receipt_path: Mapped[str | None] = mapped_column(String(300))
    receipt_data: Mapped[str | None] = mapped_column(Text)  # AI o'qigan chek ma'lumoti (JSON)
    verified: Mapped[bool] = mapped_column(Boolean, default=False)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("employees.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)

    client: Mapped[Client] = relationship()


class Expense(Base):
    __tablename__ = "expenses"
    id: Mapped[int] = mapped_column(primary_key=True)
    category: Mapped[str] = mapped_column(String(80))  # yem, dori, elektr, maosh, transport...
    amount: Mapped[float] = mapped_column(Float)
    note: Mapped[str | None] = mapped_column(Text)
    receipt_path: Mapped[str | None] = mapped_column(String(300))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("employees.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


# ---------------------------------------------------------------- Ishlab chiqarish va do'kon
class ProductMovement(Base):
    """Go'sht/tovuq harakati: produced (so'yilib hosil bo'ldi), out (chiqib ketdi), in, waste."""
    __tablename__ = "product_movements"
    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    kind: Mapped[str] = mapped_column(String(20))
    product: Mapped[str] = mapped_column(String(100), default="tovuq go'shti")
    weight_kg: Mapped[float] = mapped_column(Float)
    units: Mapped[int | None] = mapped_column(Integer)  # yashik/bosh soni
    vehicle: Mapped[str | None] = mapped_column(String(40))
    document_no: Mapped[str | None] = mapped_column(String(60))  # nakladnoy
    client_id: Mapped[int | None] = mapped_column(ForeignKey("clients.id"))
    source: Mapped[str] = mapped_column(String(20), default="manual")  # scale | manual | camera
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("employees.id"))


class FlockRecord(Base):
    """Broyler poda kunlik ko'rsatkichlari."""
    __tablename__ = "flock_records"
    id: Mapped[int] = mapped_column(primary_key=True)
    day: Mapped[date] = mapped_column(Date, index=True)
    house: Mapped[str] = mapped_column(String(40))  # sex/korpus
    alive: Mapped[int | None] = mapped_column(Integer)
    mortality: Mapped[int] = mapped_column(Integer, default=0)
    feed_kg: Mapped[float | None] = mapped_column(Float)
    avg_weight_g: Mapped[float | None] = mapped_column(Float)
    note: Mapped[str | None] = mapped_column(Text)


class ShopSale(Base):
    __tablename__ = "shop_sales"
    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    product: Mapped[str] = mapped_column(String(100))
    weight_kg: Mapped[float | None] = mapped_column(Float)
    amount: Mapped[float] = mapped_column(Float)
    payment: Mapped[str] = mapped_column(String(20), default="naqd")  # naqd, karta, qarz
    client_id: Mapped[int | None] = mapped_column(ForeignKey("clients.id"))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("employees.id"))


# ---------------------------------------------------------------- Kamera
class CameraEvent(Base):
    __tablename__ = "camera_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    camera_id: Mapped[str] = mapped_column(String(60))
    zone: Mapped[str | None] = mapped_column(String(60))
    # visitor_in, visitor_out, desk_absent, desk_present, restricted_zone, after_hours,
    # vehicle_out, crate_out, loitering, crowd
    kind: Mapped[str] = mapped_column(String(30), index=True)
    count: Mapped[int] = mapped_column(Integer, default=1)
    severity: Mapped[str] = mapped_column(String(10), default="info")  # info, warn, alert
    employee_id: Mapped[int | None] = mapped_column(ForeignKey("employees.id"))
    duration_sec: Mapped[int | None] = mapped_column(Integer)
    snapshot_path: Mapped[str | None] = mapped_column(String(300))
    details: Mapped[str | None] = mapped_column(Text)
    handled: Mapped[bool] = mapped_column(Boolean, default=False)


class AbsenceCase(Base):
    """Xodim ish joyida yo'q bo'lgan holat va uning izohi."""
    __tablename__ = "absence_cases"
    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id"))
    started_at: Mapped[datetime] = mapped_column(DateTime)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime)
    declared_reason: Mapped[str | None] = mapped_column(Text)  # "bankka ketdim"
    accepted: Mapped[bool | None] = mapped_column(Boolean)
    asked: Mapped[bool] = mapped_column(Boolean, default=False)


# ---------------------------------------------------------------- Agent xotirasi
class AgentNote(Base):
    """Agent eslab qolishi kerak bo'lgan faktlar (masalan, rahbar qarorlari)."""
    __tablename__ = "agent_notes"
    id: Mapped[int] = mapped_column(primary_key=True)
    subject: Mapped[str] = mapped_column(String(120), index=True)
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class AuditLog(Base):
    """Agent qilgan har bir harakat (shaffoflik uchun)."""
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    actor: Mapped[str] = mapped_column(String(40))  # agent, scheduler, vision, admin
    action: Mapped[str] = mapped_column(String(60))
    details: Mapped[str | None] = mapped_column(Text)


# ---------------------------------------------------------------- Buyurtmalar
class Order(Base):
    __tablename__ = "orders"
    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id"), index=True)
    product: Mapped[str] = mapped_column(String(100), default="tovuq go'shti")
    qty_kg: Mapped[float] = mapped_column(Float)
    price_per_kg: Mapped[float] = mapped_column(Float, default=0)
    deliver_at: Mapped[datetime | None] = mapped_column(DateTime)
    # new | confirmed | loading | shipped | delivered | cancelled
    status: Mapped[str] = mapped_column(String(20), default="new", index=True)
    shipped_kg: Mapped[float | None] = mapped_column(Float)
    vehicle: Mapped[str | None] = mapped_column(String(40))
    document_no: Mapped[str | None] = mapped_column(String(60))
    note: Mapped[str | None] = mapped_column(Text)
    reminded: Mapped[bool] = mapped_column(Boolean, default=False)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("employees.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    shipped_at: Mapped[datetime | None] = mapped_column(DateTime)

    client: Mapped[Client] = relationship()


# ---------------------------------------------------------------- Agentlar faoliyati (virtual ofis)
class AgentActivity(Base):
    __tablename__ = "agent_activity"
    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    agent: Mapped[str] = mapped_column(String(20), index=True)
    # working | tool | message | escalating | meeting | idle | watching
    state: Mapped[str] = mapped_column(String(20))
    text: Mapped[str | None] = mapped_column(Text)
    to_agent: Mapped[str | None] = mapped_column(String(20))


# ---------------------------------------------------------------- Tarozi
class Weighing(Base):
    """Tarozida tortish. Ikki bosqichli: mashina bo'sh (tara) va yuklangan (brutto) -> netto."""
    __tablename__ = "weighings"
    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    scale_id: Mapped[str] = mapped_column(String(40), default="tarozi_sex")
    weight_kg: Mapped[float] = mapped_column(Float)
    # first (birinchi tortish), second (ikkinchi), single (bir martalik, masalan sex tarozisi)
    stage: Mapped[str] = mapped_column(String(10), default="single")
    vehicle: Mapped[str | None] = mapped_column(String(40), index=True)
    photo_path: Mapped[str | None] = mapped_column(String(300))
    pair_id: Mapped[int | None] = mapped_column(Integer)
    net_kg: Mapped[float | None] = mapped_column(Float)
    direction: Mapped[str | None] = mapped_column(String(10))  # out (yuklab chiqdi) | in (tushirdi)
    product: Mapped[str | None] = mapped_column(String(100))
    order_id: Mapped[int | None] = mapped_column(ForeignKey("orders.id"))
    movement_id: Mapped[int | None] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(20), default="auto")  # auto | manual | telegram
    status: Mapped[str] = mapped_column(String(10), default="open")  # open | closed
    note: Mapped[str | None] = mapped_column(Text)


# ---------------------------------------------------------------- Agentni o'rgatish (bo'lim boshlig'i bilan suhbat)
class Onboarding(Base):
    __tablename__ = "onboardings"
    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id"), index=True)   # bo'lim boshlig'i
    department_id: Mapped[int | None] = mapped_column(ForeignKey("departments.id"))
    started_by_id: Mapped[int | None] = mapped_column(ForeignKey("employees.id"))
    # in_progress (savol-javob) | review (xulosa tasdiqlanmoqda) | done | cancelled
    status: Mapped[str] = mapped_column(String(20), default="in_progress")
    notes: Mapped[str | None] = mapped_column(Text)          # JSON: [{"topic": ..., "answer": ...}]
    summary: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
    # javob bermaslik nazorati: 0 - yo'q, 1-2 - eslatildi, 3 - boshliqlarga qo'ng'iroq qilindi
    nag_level: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    nag_for_msg_id: Mapped[int | None] = mapped_column(Integer)   # qaysi savol uchun (yangi savolda qaytadan)
    report_chat_id: Mapped[int | None] = mapped_column(BigInteger)  # natija (tanishtiruv) tashlanadigan guruh


class ReportData(Base):
    """Xodim tashlagan hisobot (odatda rasm/Excel) dan o'qilgan TO'LIQ ma'lumot: har bir qator saqlanadi."""
    __tablename__ = "report_data"
    id: Mapped[int] = mapped_column(primary_key=True)
    for_date: Mapped[date] = mapped_column(Date, index=True)
    kind: Mapped[str] = mapped_column(String(40))      # chakana_savdo, magazin_berilgan, ulgurji_savdo, qarzdorlik, kirim_pullar...
    title: Mapped[str] = mapped_column(String(300))
    employee_id: Mapped[int | None] = mapped_column(ForeignKey("employees.id"))
    department_id: Mapped[int | None] = mapped_column(ForeignKey("departments.id"))
    tg_chat_id: Mapped[int | None] = mapped_column(BigInteger)
    tg_message_id: Mapped[int | None] = mapped_column(BigInteger)
    columns: Mapped[str] = mapped_column(Text)          # JSON: ["Mahsulot", "Kg", "Narx", "Summa"]
    rows: Mapped[str] = mapped_column(Text)             # JSON: [[...], ...] - rasmdagi har bir qator
    totals: Mapped[str | None] = mapped_column(Text)    # JSON: {"Jami kg": 2310.3, "Jami summa": 52870650}
    check_note: Mapped[str | None] = mapped_column(Text)  # hisob-kitob tekshiruvi natijasi / nomuvofiqliklar
    media_path: Mapped[str | None] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
