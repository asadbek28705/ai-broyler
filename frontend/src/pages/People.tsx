import { useState } from "react";
import { Link } from "react-router-dom";
import { usePoll } from "../lib/hooks";
import { Layout } from "../components/Layout";
import { Card } from "../components/ui";
import { TaskDialog, type DialogState } from "../components/TaskDialog";
import { ago, useWords, type Overview } from "../lib/overview";

export default function People() {
  const w = useWords();
  const { data: o } = usePoll<Overview>("/api/overview", 30000);
  const [q, setQ] = useState("");
  const [dlg, setDlg] = useState<DialogState | null>(null);
  const rows = (o?.people ?? []).filter((p) => !q || `${p.name} ${p.department ?? ""} ${p.position ?? ""}`.toLowerCase().includes(q.toLowerCase()));
  const role = (r: string) => (r === "director" ? w.director : r === "head" ? w.headRole : w.staff);
  const learn = (l: string | null) => (l === "done" || l === "review" ? <span className="tag ok">{w.learned}</span>
    : l === "in_progress" ? <span className="tag warn">{w.learning}</span> : <span className="tag">{w.notLearned}</span>);
  return (
    <Layout title={w.people} sub={o ? `${o.summary.people} · ${o.summary.learned_people} ${w.learned}` : ""}
      actions={<input className="search" placeholder={w.search} value={q} onChange={(e) => setQ(e.target.value)} />}>
      <TaskDialog state={dlg} onClose={() => setDlg(null)} />
      <Card title={w.people} meta={rows.length} scroll={false}>
        <table className="people">
          <thead><tr><th>{w.people}</th><th>{w.depts}</th><th></th><th>{w.tasks}</th><th>{w.lastSeen}</th><th></th></tr></thead>
          <tbody>
            {rows.map((p) => (
              <tr key={p.id}>
                <td><b>{p.name}</b><div className="mute">{role(p.role)}{p.position && p.position.toLowerCase() !== role(p.role).toLowerCase() ? ` · ${p.position}` : ""}</div></td>
                <td>{p.department_id ? <Link to={`/bolimlar/${p.department_id}`}>{p.department}</Link> : null}</td>
                <td>{p.role !== "director" ? learn(p.learn) : null}</td>
                <td>{p.tasks_open > 0 ? <span className="tag info">📌 {p.tasks_open} {w.openTasks}</span> : null}
                  {p.tasks_overdue > 0 ? <span className="tag bad" style={{ marginLeft: 6 }}>{p.tasks_overdue} {w.overdue}</span> : null}
                  {p.no_reply_7d > 0 ? <span className="tag warn" style={{ marginLeft: 6 }}>{p.no_reply_7d} {w.noReply}</span> : null}</td>
                <td className="mute">{p.telegram ? `${w.lastSeen}: ${ago(p.last_seen, w.never)}` : w.noTg}</td>
                <td className="n">{p.telegram && p.role !== "director" ? <button className="btn" onClick={() => setDlg({ mode: "task", assigneeId: p.id })}>{w.giveTask}</button> : null}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
    </Layout>
  );
}
