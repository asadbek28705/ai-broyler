import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useI18n } from "../i18n";
import { usePoll } from "../lib/hooks";
import { api } from "../lib/api";
import { mln, num } from "../lib/format";
import { Layout } from "../components/Layout";
import { Card, Kpi } from "../components/ui";
import { Icon } from "../components/Icon";
import { LiveFeed, type FeedItem } from "../components/LiveFeed";
import { DLG_TXT, TaskDialog, type DialogState } from "../components/TaskDialog";
import { time, useWords, type Overview, type Report } from "../lib/overview";

type Dash = { stats: Record<string, number> };
type Office = { feed: FeedItem[] };

const UZ_M = ["yanvar", "fevral", "mart", "aprel", "may", "iyun", "iyul", "avgust", "sentabr", "oktabr", "noyabr", "dekabr"];
const UZ_D = ["yakshanba", "dushanba", "seshanba", "chorshanba", "payshanba", "juma", "shanba"];
function uzDate(d: Date, lang: string) {
  if (lang === "ru") return d.toLocaleDateString("ru-RU", { weekday: "long", day: "numeric", month: "long" });
  return `${d.getDate()}-${UZ_M[d.getMonth()]}, ${UZ_D[d.getDay()]}`;
}

export function StatusTag({ s }: { s: Report["status"] }) {
  const w = useWords();
  return <span className={`tag ${s === "done" ? "ok" : s === "late" ? "bad" : ""}`}>{s === "done" ? w.done : s === "late" ? w.late : w.wait}</span>;
}

export default function Today() {
  const { t, lang } = useI18n();
  const w = useWords();
  const L = DLG_TXT[lang === "ru" ? "ru" : "uz"];
  const nav = useNavigate();
  const { data: o, reload } = usePoll<Overview>("/api/overview", 20000);
  const { data: d } = usePoll<Dash>("/api/dashboard?period=today", 60000);
  const { data: office } = usePoll<Office>("/api/office", 60000);
  const [dlg, setDlg] = useState<DialogState | null>(null);
  const [toast, setToast] = useState("");
  const s = o?.summary;
  const st = d?.stats;
  const money = st && ["meat_produced_t", "meat_out_t", "shop_sales_sum", "client_payments_sum", "total_receivables", "expenses_sum"]
    .some((k) => (st[k] ?? 0) > 0);

  async function excel() {
    const r = (await api("/api/export.xlsx?period=today")) as Response;
    const a = document.createElement("a");
    a.href = URL.createObjectURL(await r.blob());
    a.download = "chorkesar_bugun.xlsx";
    a.click();
  }

  const dateStr = uzDate(new Date(), lang);
  const headline = !s ? "…" : lang === "ru"
    ? `Отчётов сегодня: ${s.reports_done} из ${s.reports_total} сдано${s.reports_late ? `, просрочено ${s.reports_late}` : ""}. Открытых заданий: ${s.tasks_open}.`
    : `Bugun ${s.reports_total} ta hisobotdan ${s.reports_done} tasi topshirildi${s.reports_late ? `, ${s.reports_late} tasi kechikdi` : ""}. Ochiq topshiriqlar: ${s.tasks_open} ta.`;

  return (
    <Layout
      title={t("today.title")}
      sub={dateStr}
      actions={<>
        <button className="btn pri" onClick={() => setDlg({ mode: "task" })}><Icon name="plus" size={15} />{L.task}</button>
        <button className="btn hide-sm" onClick={excel}><Icon name="download" size={15} />{t("excel")}</button>
      </>}
    >
      <TaskDialog state={dlg} onClose={() => setDlg(null)} onDone={(m) => { setToast(m); reload(); setTimeout(() => setToast(""), 4000); }} />
      {toast && <div className="toast-ok">{toast}</div>}

      <div className="hero">
        <div className="hero-txt">{headline}</div>
        {s && s.waiting + s.reports_late + s.tasks_overdue === 0 && <span className="tag ok">✓ {lang === "ru" ? "Всё в порядке" : "Hammasi joyida"}</span>}
      </div>

      <div className="kpis">
        <Kpi label={w.reports + " · " + w.today} value={s ? `${s.reports_done}/${s.reports_total}` : "—"}
          sub={s ? (s.reports_late ? `${s.reports_late} ${w.late.toLowerCase()}` : w.wait) : ""} color={s?.reports_late ? "var(--bad)" : "var(--ok)"} />
        <Kpi label={w.tasks} value={s?.tasks_open ?? "—"} sub={s ? `${s.tasks_overdue} ${w.overdue}` : ""} color={s?.tasks_overdue ? "var(--bad)" : "var(--info)"} />
        <Kpi label={w.waiting} value={s?.waiting ?? "—"} color={s?.waiting ? "var(--warn)" : "var(--mute)"} />
        <Kpi label={w.depts} value={s?.departments ?? "—"}
          sub={s ? `${s.learned_people} ${w.learned}, ${s.learning_people} ${w.learning}` : ""} color="var(--acc)" />
      </div>

      {money && st && (
        <div className="kpis">
          <Kpi label={t("kpi.produced")} value={num(st.meat_produced_t, 2)} unit={t("unit.t")} color="#3fb67a" />
          <Kpi label={t("kpi.out")} value={num(st.meat_out_t, 2)} unit={t("unit.t")} color="#3d8bfd" />
          <Kpi label={t("kpi.shop")} value={mln(st.shop_sales_sum, t("unit.mln"))} color="#a371f7" />
          <Kpi label={t("kpi.receivables")} value={mln(st.total_receivables, t("unit.mln"))} color="#d6a23a" />
        </div>
      )}

      <div className="grid g12">
        <Card span={7} title={w.attention} meta={o?.attention.length || ""}>
          {o && o.attention.length === 0 && <div className="empty good">✓ {w.allGood}</div>}
          <div className="att">
            {o?.attention.map((a, i) => (
              <div key={i} className={`att-row ${a.type}`}>
                <i className="att-dot" />
                <div className="att-body">
                  <b>{a.title}</b>
                  <div className="att-sub clamp">{a.sub}</div>
                  <div className="esc-act">
                    {a.escalation_id && <button className="btn" onClick={() => setDlg({ mode: "reply", escId: a.escalation_id!, summary: a.sub, subjectId: a.employee_id, subject: a.title })}>{w.reply}</button>}
                    {a.employee_id && <button className="btn" onClick={() => setDlg({ mode: "task", assigneeId: a.employee_id })}>{w.giveTask}</button>}
                  </div>
                </div>
                <span className="mono mute att-time">{time(a.at)}</span>
              </div>
            ))}
          </div>
        </Card>

        <Card span={5} title={w.todayReports} meta={<Link to="/hisobotlar">{w.all} →</Link>}>
          {o && o.reports.length === 0 && <div className="empty">{w.noReports}</div>}
          {o?.reports.slice(0, 8).map((r) => (
            <div key={`${r.kind}${r.id}`} className="rep-row">
              <div style={{ minWidth: 0, flex: 1 }}>
                <b>{r.title}</b>
                <div className="mute">{r.employee}</div>
              </div>
              <div className="rep-side">
                <StatusTag s={r.status} />
                <span className="mono mute">{r.status === "done" ? time(r.at) : `${w.due} ${time(r.due)}`}</span>
              </div>
            </div>
          ))}
        </Card>

        <div className="c12">
          <div className="sec-hd"><h2>{w.depts}</h2><Link to="/bolimlar">{w.all} →</Link></div>
          <div className="dep-grid">
            {o?.departments.map((dp) => <DeptCard key={dp.id} d={dp} onClick={() => nav(`/bolimlar/${dp.id}`)} />)}
          </div>
        </div>

        <Card span={12} title={t("card.feed")}>
          <LiveFeed initial={office?.feed ?? []} max={20} />
        </Card>
      </div>
    </Layout>
  );
}

export function DeptCard({ d, onClick }: { d: Overview["departments"][number]; onClick: () => void }) {
  const w = useWords();
  return (
    <button className={`dep-card ${d.state}`} onClick={onClick}>
      <div className="dep-top">
        <b className="dep-name">{d.pending ? d.name.replace(/^Aniqlanmoqda:\s*/, "") + " (?)" : d.name}</b>
        <span className={`tag ${d.learn === "done" ? "ok" : d.learn === "progress" ? "warn" : ""}`}>
          {d.learn === "done" ? w.learned : d.learn === "progress" ? w.learning : w.notLearned}
        </span>
      </div>
      <div className="dep-head">{d.head ? <>{w.head}: <b>{d.head.name}</b></> : <span className="mute">{w.noHead}</span>} · {d.staff} {w.staffN}</div>
      {d.task_line && <div className="dep-line clamp2">{d.task_line}</div>}
      <div className="dep-stats">
        {d.reports_total > 0 && <span className={d.reports_done === d.reports_total ? "ok" : ""}>📋 {d.reports_done}/{d.reports_total}</span>}
        {d.tasks_open > 0 && <span>📌 {d.tasks_open}</span>}
        {d.late > 0 && <span className="bad">⏰ {d.late} {w.late.toLowerCase()}</span>}
        {d.issues > 0 && <span className="warn">⚠ {d.issues}</span>}
      </div>
    </button>
  );
}
