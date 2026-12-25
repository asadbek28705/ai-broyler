// Boshliq paneli uchun umumiy ma'lumot turlari va yordamchilar
import { useI18n } from "../i18n";

export type Dept = {
  id: number; name: string; pending: boolean; head: { id: number; name: string; position: string } | null;
  staff: number; task_line: string | null; learn: "done" | "progress" | "none"; facts: number;
  tasks_open: number; reports_total: number; reports_done: number; late: number; issues: number;
  state: "ok" | "bad" | "idle";
};
export type Report = {
  kind: "schedule" | "task"; id: number; title: string; employee_id: number; employee: string;
  department_id: number | null; due: string; status: "done" | "late" | "waiting"; at: string | null; text: string | null;
};
export type Person = {
  id: number; name: string; position: string | null; department_id: number | null; department: string | null;
  role: "director" | "head" | "staff"; telegram: boolean; learn: string | null; tasks_open: number;
  tasks_overdue: number; no_reply_7d: number; last_seen: string | null;
};
export type Attention = {
  type: "report" | "task" | "escalation"; title: string; sub: string; employee_id: number | null;
  escalation_id?: number; task_id?: number; at: string;
};
export type Overview = {
  now: string;
  summary: {
    departments: number; people: number; learned_people: number; learning_people: number; reports_total: number;
    reports_done: number; reports_late: number; tasks_open: number; tasks_overdue: number; waiting: number;
  };
  attention: Attention[]; departments: Dept[]; reports: Report[]; people: Person[];
  schedules: { id: number; title: string; employee: string; employee_id: number; due_time: string; weekdays: number[] }[];
};

const W = {
  uz: {
    depts: "Bo'limlar", reports: "Hisobotlar", people: "Xodimlar", tasks: "Topshiriqlar", waiting: "Javob kutilmoqda",
    attention: "Diqqat talab qiladi", allGood: "Hozircha hammasi joyida — kechikkan hisobot yoki javobsiz masala yo'q",
    learned: "o'rganildi", learning: "o'rganilmoqda", notLearned: "hali o'rganilmagan", head: "Boshliq", noHead: "boshliq belgilanmagan",
    staffN: "xodim", today: "bugun", done: "Topshirildi", late: "Kechikdi", wait: "Kutilmoqda", due: "muddat",
    openTasks: "ochiq topshiriq", overdue: "kechikkan", issues: "muammo", director: "Rahbar", headRole: "Bo'lim boshlig'i",
    staff: "Xodim", lastSeen: "Oxirgi yozgan", never: "yozmagan", noReply: "javobsiz (7 kun)", noTg: "Telegram yo'q",
    all: "Hammasi", open: "Ochish", whatLearned: "Agent o'rgangan ish tartibi", noProfile: "Agent bu bo'lim bilan hali tanishmoqda.",
    schedule: "Doimiy hisobot jadvali", noSchedule: "Doimiy jadval hali belgilanmagan", todayReports: "Bugungi hisobotlar",
    noReports: "Bugun hisobot kutilmayapti", back: "Barcha bo'limlar", giveTask: "Topshiriq berish", reply: "Javob yozish",
    search: "Qidirish…", days: ["Du", "Se", "Ch", "Pa", "Ju", "Sh", "Ya"], everyDay: "har kuni",
  },
  ru: {
    depts: "Отделы", reports: "Отчёты", people: "Сотрудники", tasks: "Задания", waiting: "Ждут ответа",
    attention: "Требует внимания", allGood: "Пока всё в порядке — нет просроченных отчётов и вопросов без ответа",
    learned: "изучен", learning: "изучается", notLearned: "ещё не изучен", head: "Руководитель", noHead: "руководитель не назначен",
    staffN: "сотр.", today: "сегодня", done: "Сдан", late: "Просрочен", wait: "Ожидается", due: "срок",
    openTasks: "открытых заданий", overdue: "просрочено", issues: "проблем", director: "Директор", headRole: "Начальник отдела",
    staff: "Сотрудник", lastSeen: "Последнее сообщение", never: "не писал", noReply: "без ответа (7 дн.)", noTg: "Нет Telegram",
    all: "Все", open: "Открыть", whatLearned: "Что агент узнал о работе", noProfile: "Агент ещё знакомится с отделом.",
    schedule: "Регулярные отчёты", noSchedule: "График ещё не задан", todayReports: "Отчёты на сегодня",
    noReports: "Сегодня отчётов не ожидается", back: "Все отделы", giveTask: "Дать задание", reply: "Ответить",
    search: "Поиск…", days: ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"], everyDay: "ежедневно",
  },
};
export type Words = typeof W.uz;
export function useWords(): Words {
  const { lang } = useI18n();
  return W[lang === "ru" ? "ru" : "uz"];
}

export const time = (s?: string | null) => (s ? new Date(s).toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" }) : "—");
export function ago(s?: string | null, never = "—") {
  if (!s) return never;
  const m = Math.round((Date.now() - new Date(s).getTime()) / 60000);
  if (m < 1) return "hozir";
  if (m < 60) return `${m} daq oldin`;
  const h = Math.round(m / 60);
  if (h < 24) return `${h} soat oldin`;
  return `${Math.round(h / 24)} kun oldin`;
}
export const weekdays = (d: number[], w: Words) => (d.length === 7 ? w.everyDay : d.map((x) => w.days[x - 1]).join(", "));

/** Agent yozgan qisqa markdown (## sarlavha, **qalin**, ro'yxat) ni xavfsiz HTML'ga aylantiradi. */
export function md(src: string): string {
  const esc = (s: string) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  const inline = (s: string) => esc(s).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/(^|\s)_(.+?)_(?=\s|$)/g, "$1<i>$2</i>");
  const out: string[] = [];
  let list = false;
  for (const raw of src.split("\n")) {
    const line = raw.trim();
    const li = line.match(/^(?:[-*•]|\d+[.)])\s+(.*)/);
    if (li) {
      if (!list) { out.push("<ul>"); list = true; }
      out.push(`<li>${inline(li[1])}</li>`);
      continue;
    }
    if (list) { out.push("</ul>"); list = false; }
    if (!line) continue;
    const h = line.match(/^#{1,4}\s+(.*)/);
    out.push(h ? `<h4>${inline(h[1])}</h4>` : `<p>${inline(line)}</p>`);
  }
  if (list) out.push("</ul>");
  return out.join("");
}
