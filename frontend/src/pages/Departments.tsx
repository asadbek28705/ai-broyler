import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { usePoll } from "../lib/hooks";
import { Layout } from "../components/Layout";
import { Card } from "../components/ui";
import { TaskDialog, type DialogState } from "../components/TaskDialog";
import { ago, md, time, useWords, weekdays, type Overview, type Report } from "../lib/overview";
import { DeptCard, StatusTag } from "./Today";

export function Departments() {
  const w = useWords();
  const nav = useNavigate();
  const { data: o } = usePoll<Overview>("/api/overview", 30000);
  return (
    <Layout title={w.depts} sub={o ? `${o.summary.departments} · ${o.summary.people} ${w.staffN}` : ""}>
      <div className="dep-grid">
        {o?.departments.map((d) => <DeptCard key={d.id} d={d} onClick={() => nav(`/bolimlar/${d.id}`)} />)}
      </div>
    </Layout>
  );
}

type DeptDetail = {
  id: number; name: string; head: { id: number; name: string } | null; profile: string | null;
  learned: { employee: string; status: string; summary: string | null; notes: { topic: string; answer: string }[] }[];
  staff: { id: number; name: string; position: string | null; head: boolean; telegram: boolean; learn: string | null; last_seen: string | null; no_reply_7d: number }[];
  reports: Report[];
  schedules: { id: number; title: string; employee: string; due_time: string; weekdays: number[] }[];
  tasks: { id: number; title: string; employee: string; employee_id: number; status: string; due: string | null; overdue: boolean; update: string | null }[];
  issues: { id: number; summary: string; status: string; at: string; employee: string | null; employee_id: number | null }[];
};

export function Department() {
  const w = useWords();
  const { id } = useParams();
  const { data: d, error } = usePoll<DeptDetail>(`/api/overview/department/${id}`, 30000);
  const [dlg, setDlg] = useState<DialogState | null>(null);
  const [open, setOpen] = useState<number | null>(0);
  const tasksOpen = d?.tasks.filter((k) => !["done", "cancelled"].includes(k.status)) ?? [];
  return (
    <Layout title={d?.name ?? "…"} sub={d?.head ? `${w.head}: ${d.head.name}` : w.noHead}
      actions={<Link className="btn" to="/bolimlar">← {w.back}</Link>}>
      <TaskDialog state={dlg} onClose={() => setDlg(null)} />
      {error && <div className="bad">{error}</div>}
      <div className="grid g12">
        <Card span={7} title={w.whatLearned} scroll={false} flush={false}>
          {d && !d.profile && d.learned.length === 0 && <div className="empty">{w.noProfile}</div>}
          {d?.profile && <div className="md" dangerouslySetInnerHTML={{ __html: md(d.profile) }} />}
          {d?.learned.map((l, i) => (
            <div key={i} className="learn-box">
              <button className="learn-hd" onClick={() => setOpen(open === i ? null : i)}>
                <b>{l.employee}</b>
                <span className={`tag ${l.status === "done" || l.status === "review" ? "ok" : "warn"}`}>
                  {l.status === "done" || l.status === "review" ? w.learned : w.learning}
                </span>
                <span className="mute" style={{ marginLeft: "auto" }}>{open === i ? "▲" : "▼"}</span>
              </button>
              {open === i && (
                <dl className="facts">
                  {l.notes.map((n, j) => <div key={j}><dt>{n.topic}</dt><dd>{n.answer}</dd></div>)}
                </dl>
              )}
            </div>
          ))}
        </Card>

        <div className="c5 stack">
          <Card title={w.todayReports} meta={d?.reports.length || ""}>
            {d && d.reports.length === 0 && <div className="empty">{w.noReports}</div>}
            {d?.reports.map((r) => (
              <div key={`${r.kind}${r.id}`} className="rep-row">
                <div style={{ minWidth: 0, flex: 1 }}><b>{r.title}</b><div className="mute">{r.employee}</div></div>
                <div className="rep-side"><StatusTag s={r.status} /><span className="mono mute">{r.status === "done" ? time(r.at) : `${w.due} ${time(r.due)}`}</span></div>
              </div>
            ))}
          </Card>
          <Card title={w.schedule}>
            {d && d.schedules.length === 0 && <div className="empty">{w.noSchedule}</div>}
            {d?.schedules.map((s) => (
              <div key={s.id} className="rep-row">
                <div style={{ flex: 1 }}><b>{s.title}</b><div className="mute">{s.employee}</div></div>
                <div className="rep-side"><span className="mono">{s.due_time}</span><span className="mute">{weekdays(s.weekdays, w)}</span></div>
              </div>
            ))}
          </Card>
        </div>

        <Card span={7} title={w.people} meta={d?.staff.length ?? ""}>
          {d?.staff.map((p) => (
            <div key={p.id} className="rep-row">
              <div style={{ flex: 1, minWidth: 0 }}>
                <b>{p.name}</b> {p.head && <span className="tag info">{w.headRole}</span>}
                <div className="mute">{p.position || "—"} · {w.lastSeen}: {ago(p.last_seen, w.never)}{!p.telegram && ` · ${w.noTg}`}</div>
              </div>
              <div className="rep-side">
                {p.no_reply_7d > 0 && <span className="tag warn">{p.no_reply_7d} {w.noReply}</span>}
                {p.telegram && <button className="btn" onClick={() => setDlg({ mode: "task", assigneeId: p.id })}>{w.giveTask}</button>}
              </div>
            </div>
          ))}
        </Card>

        <Card span={5} title={w.tasks} meta={tasksOpen.length || ""}>
          {d && d.tasks.length === 0 && <div className="empty">—</div>}
          {d?.tasks.map((k) => (
            <div key={k.id} className="rep-row">
              <div style={{ flex: 1, minWidth: 0 }}>
                <b>{k.title}</b><div className="mute">{k.employee}{k.update ? ` — ${k.update}` : ""}</div>
              </div>
              <div className="rep-side">
                <span className={`tag ${k.status === "done" ? "ok" : k.overdue ? "bad" : ""}`}>{k.status === "done" ? w.done : k.overdue ? w.late : w.wait}</span>
                {k.due && <span className="mono mute">{time(k.due)}</span>}
              </div>
            </div>
          ))}
        </Card>

        {d && d.issues.length > 0 && (
          <Card span={12} title={w.waiting}>
            {d.issues.map((x) => (
              <div key={x.id} className="rep-row">
                <div style={{ flex: 1, minWidth: 0 }}><b>{x.employee}</b><div className="mute clamp">{x.summary}</div></div>
                <div className="esc-act">
                  <button className="btn" onClick={() => setDlg({ mode: "reply", escId: x.id, summary: x.summary, subjectId: x.employee_id, subject: x.employee })}>{w.reply}</button>
                </div>
              </div>
            ))}
          </Card>
        )}
      </div>
    </Layout>
  );
}
