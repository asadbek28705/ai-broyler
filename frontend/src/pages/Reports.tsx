import { useState } from "react";
import { usePoll } from "../lib/hooks";
import { Layout } from "../components/Layout";
import { Card } from "../components/ui";
import { TaskDialog, type DialogState } from "../components/TaskDialog";
import { time, useWords, weekdays, type Overview, type Report } from "../lib/overview";
import { StatusTag } from "./Today";
import { ReportTables } from "../components/ReportTables";

export default function Reports() {
  const w = useWords();
  const { data: o } = usePoll<Overview>("/api/overview", 20000);
  const [f, setF] = useState<"all" | Report["status"]>("all");
  const [dlg, setDlg] = useState<DialogState | null>(null);
  const rows = (o?.reports ?? []).filter((r) => f === "all" || r.status === f);
  const deptName = (id: number | null) => o?.departments.find((d) => d.id === id)?.name ?? "—";
  const cnt = (s: Report["status"]) => o?.reports.filter((r) => r.status === s).length ?? 0;
  return (
    <Layout title={w.reports} sub={o ? `${w.today}: ${o.summary.reports_done}/${o.summary.reports_total}` : ""}>
      <TaskDialog state={dlg} onClose={() => setDlg(null)} />
      <div className="chips">
        <button className={f === "all" ? "on" : ""} onClick={() => setF("all")}>{w.all} · {o?.reports.length ?? 0}</button>
        <button className={f === "late" ? "on" : ""} onClick={() => setF("late")}>{w.late} · {cnt("late")}</button>
        <button className={f === "waiting" ? "on" : ""} onClick={() => setF("waiting")}>{w.wait} · {cnt("waiting")}</button>
        <button className={f === "done" ? "on" : ""} onClick={() => setF("done")}>{w.done} · {cnt("done")}</button>
      </div>
      <div className="grid g12">
        <ReportTables />
        <Card span={8} title={w.todayReports} scroll={false}>
          {rows.length === 0 && <div className="empty">{w.noReports}</div>}
          {rows.map((r) => (
            <div key={`${r.kind}${r.id}`} className="rep-row big">
              <div style={{ flex: 1, minWidth: 0 }}>
                <b>{r.title}</b>
                <div className="mute">{r.employee} · {deptName(r.department_id)}</div>
                {r.text && <div className="rep-text clamp">{r.text}</div>}
              </div>
              <div className="rep-side">
                <StatusTag s={r.status} />
                <span className="mono mute">{r.status === "done" ? time(r.at) : `${w.due} ${time(r.due)}`}</span>
                {r.status !== "done" && <button className="btn" onClick={() => setDlg({ mode: "task", assigneeId: r.employee_id, title: `«${r.title}» hisobotini yuboring` })}>{w.giveTask}</button>}
              </div>
            </div>
          ))}
        </Card>
        <Card span={4} title={w.schedule} scroll={false}>
          {o && o.schedules.length === 0 && <div className="empty">{w.noSchedule}</div>}
          {o?.schedules.map((s) => (
            <div key={s.id} className="rep-row">
              <div style={{ flex: 1, minWidth: 0 }}><b>{s.title}</b><div className="mute">{s.employee}</div></div>
              <div className="rep-side"><span className="mono">{s.due_time}</span><span className="mute">{weekdays(s.weekdays, w)}</span></div>
            </div>
          ))}
        </Card>
      </div>
    </Layout>
  );
}
