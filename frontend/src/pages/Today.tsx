import { useState } from "react";
import { useI18n } from "../i18n";
import { usePoll } from "../lib/hooks";
import { api } from "../lib/api";
import { dt, hm, mln, num, som } from "../lib/format";
import { Layout } from "../components/Layout";
import { Bar, Card, Kpi, Table, Tag } from "../components/ui";

/** Telegram HTML belgilarini (<b>, &quot; ...) olib tashlab, oddiy matn qiladi. */
function plain(s: string): string {
  const el = document.createElement("textarea");
  let out = s;
  for (let k = 0; k < 2; k++) { el.innerHTML = out.replace(/<[^>]+>/g, ""); out = el.value; }
  return out.replace(/<[^>]+>/g, "").replace(/\s+/g, " ").trim();
}
import { Icon } from "../components/Icon";
import { DLG_TXT, TaskDialog, type DialogState } from "../components/TaskDialog";
import { LiveFeed, type FeedItem } from "../components/LiveFeed";

type Dash = {
  stats: Record<string, number>;
  debtors: { name: string; debt: number; over_limit: boolean }[];
  tasks: { id: number; title: string; assignee: string; due_at: string | null; overdue: boolean; last_update: string | null }[];
  escalations: { id: number; kind: string; summary: string; status: string; decision: string | null; at: string; subject_id: number | null; subject: string | null }[];
  alerts: { id: number; ts: string; camera: string; kind: string; zone: string | null; details: string | null }[];
  absences: { employee: string; from: string; to: string | null; minutes: number; reason: string | null; accepted: boolean | null }[];
};
type Office = { feed: FeedItem[] };

export default function Today() {
  const { t, lang } = useI18n();
  const L = DLG_TXT[lang === "ru" ? "ru" : "uz"];
  const [period, setPeriod] = useState("today");
  const [dlg, setDlg] = useState<DialogState | null>(null);
  const [toast, setToast] = useState("");
  const { data: d } = usePoll<Dash>(`/api/dashboard?period=${period}`, 20000);
  const { data: office } = usePoll<Office>("/api/office", 60000);
  const s = d?.stats;
  const M = t("unit.mln");

  async function excel() {
    const r = (await api(`/api/export.xlsx?period=${period}`)) as Response;
    const a = document.createElement("a");
    a.href = URL.createObjectURL(await r.blob());
    a.download = `chorkesar_${period}.xlsx`;
    a.click();
  }

  const open = d?.escalations.filter((e) => e.status !== "resolved") ?? [];
  const maxDebt = Math.max(1, ...(d?.debtors.map((x) => x.debt) ?? [1]));

  return (
    <Layout
      title={t("today.title")}
      sub={t("today.sub")}
      actions={<>
        <select value={period} onChange={(e) => setPeriod(e.target.value)}>
          {["today", "yesterday", "week", "month"].map((p) => <option key={p} value={p}>{t(`period.${p}`)}</option>)}
        </select>
        <button className="btn pri" onClick={() => setDlg({ mode: "task" })}><Icon name="plus" size={15} />{L.task}</button>
        <button className="btn" onClick={excel}><Icon name="download" size={15} />{t("excel")}</button>
      </>}
    >
      <TaskDialog state={dlg} onClose={() => setDlg(null)} onDone={(m) => { setToast(m); setTimeout(() => setToast(""), 4000); }} />
      {toast && <div className="toast-ok">{toast}</div>}
      <div className="kpis">
        <Kpi label={t("kpi.produced")} value={s ? num(s.meat_produced_t, 2) : "—"} unit={t("unit.t")} color="#3fb67a" />
        <Kpi label={t("kpi.out")} value={s ? num(s.meat_out_t, 2) : "—"} unit={t("unit.t")} sub={s ? t("kpi.shipments", { n: s.shipments }) : ""} color="#3d8bfd" />
        <Kpi label={t("kpi.visitors")} value={s?.shop_visitors ?? "—"} unit={t("unit.people")} sub={s?.shop_conversion_pct != null ? t("kpi.conversion", { n: s.shop_conversion_pct }) : ""} color="#58a6ff" />
        <Kpi label={t("kpi.shop")} value={s ? mln(s.shop_sales_sum, M) : "—"} sub={s ? t("kpi.purchases", { n: s.shop_sales_count }) : ""} color="#a371f7" />
        <Kpi label={t("kpi.payments")} value={s ? mln(s.client_payments_sum, M) : "—"} sub={s ? t("kpi.credit", { v: mln(s.credit_sales_sum, M) }) : ""} color="#3fb67a" />
        <Kpi label={t("kpi.receivables")} value={s ? mln(s.total_receivables, M) : "—"} sub={s ? t("kpi.clients", { n: s.debtors_count }) : ""} color="#d6a23a" />
        <Kpi label={t("kpi.expenses")} value={s ? mln(s.expenses_sum, M) : "—"} color="#7d8896" />
        <Kpi label={t("kpi.alerts")} value={s?.camera_alerts ?? "—"} color={s?.camera_alerts ? "#e5534b" : "#7d8896"} />
      </div>

      <div className="grid g12">
        <Card span={7} title={t("card.escalations")} meta={open.length || ""}>
          <Table rows={open} empty={t("empty.escalations")} cols={[
            { head: "", cell: (r) => <Tag kind={r.kind === "suspicious" ? "bad" : "warn"}>{t(`esc.${r.kind}`)}</Tag> },
            { head: "", cell: (r) => <>
              {r.subject && <b className="esc-who">{r.subject}</b>}
              <span className="clamp">{plain(r.summary)}</span>
              <div className="esc-act">
                <button className="btn" onClick={() => setDlg({ mode: "reply", escId: r.id, summary: plain(r.summary), subjectId: r.subject_id, subject: r.subject })}>{L.reply}</button>
                {r.subject_id && <button className="btn" onClick={() => setDlg({ mode: "task", assigneeId: r.subject_id })}>{L.task}</button>}
              </div>
            </> },
            { head: "", cell: (r) => <span className="mono">{dt(r.at)}</span>, num: true },
          ]} />
        </Card>
        <Card span={5} title={t("card.feed")}>
          <LiveFeed initial={office?.feed ?? []} max={30} />
        </Card>
        <Card span={6} title={t("card.debtors")} meta={d ? t("kpi.clients", { n: d.debtors.length }) : ""}>
          <Table rows={d?.debtors.slice(0, 8)} cols={[
            { head: "", cell: (r) => <>{r.name}{r.over_limit && <> <Tag kind="bad">limit</Tag></>}</> },
            { head: "", cell: (r) => <Bar pct={(100 * r.debt) / maxDebt} color={r.over_limit ? "var(--bad)" : "var(--warn)"} /> },
            { head: "", cell: (r) => som(r.debt, t("som")), num: true },
          ]} />
        </Card>
        <Card span={6} title={t("card.tasks")} meta={d?.tasks.length ?? ""}>
          <Table rows={d?.tasks} cols={[
            { head: "", cell: (r) => <>{r.title}{r.last_update && <div className="mute">{r.last_update}</div>}</> },
            { head: "", cell: (r) => r.assignee },
            { head: "", cell: (r) => (r.overdue ? <Tag kind="bad">{dt(r.due_at)}</Tag> : dt(r.due_at)), num: true },
          ]} />
        </Card>
        <Card span={6} title={t("card.alerts")}>
          <Table rows={d?.alerts} cols={[
            { head: "", cell: (r) => <span className="mono">{dt(r.ts)}</span> },
            { head: "", cell: (r) => <><b style={{ fontWeight: 600 }}>{t(`cam.${r.kind}`)}</b><div className="mute">{r.camera}{r.zone ? ` · ${r.zone}` : ""}{r.details ? ` — ${r.details}` : ""}</div></> },
          ]} />
        </Card>
        <Card span={6} title={t("card.absences")}>
          <Table rows={d?.absences} cols={[
            { head: "", cell: (r) => r.employee },
            { head: "", cell: (r) => <span className="mono">{hm(r.from)} – {r.to ? hm(r.to) : t("now")}</span> },
            { head: "", cell: (r) => `${r.minutes}′`, num: true },
            { head: "", cell: (r) => (r.reason ? <Tag kind={r.accepted ? "ok" : "bad"}>{r.reason}</Tag> : <Tag kind="warn">{t("reason.none")}</Tag>) },
          ]} />
        </Card>
      </div>
    </Layout>
  );
}
