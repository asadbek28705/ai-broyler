import { useEffect, useState } from "react";
import { api, post } from "../lib/api";
import { useI18n } from "../i18n";

type Emp = { id: number; full_name: string; position: string | null; department: string | null; active: boolean };

const TXT = {
  uz: {
    task: "Topshiriq berish", reply: "Javob yozish", who: "Kimga", pick: "Xodimni tanlang", what: "Topshiriq",
    whatPh: "Masalan: bugun 17:00 gacha so'yish sexi hisobotini tashlasin", more: "Izoh (ixtiyoriy)", due: "Muddat (ixtiyoriy)",
    check: "Necha vaqtda holat so'ralsin", send: "Yuborish", cancel: "Bekor", ok: "Yuborildi: agent Telegramda yetkazadi va kuzatib boradi",
    replyPh: "Qaroringiz: masalan, ogohlantirib qo'y, ertaga 9:00 da men bilan gaplashsin", about: "Mavzu",
    h1: "1 soat", h2: "2 soat", h4: "4 soat", d1: "kuniga 1 marta",
  },
  ru: {
    task: "Дать задание", reply: "Ответить", who: "Кому", pick: "Выберите сотрудника", what: "Задание",
    whatPh: "Например: до 17:00 сдать отчёт цеха убоя", more: "Комментарий (необязательно)", due: "Срок (необязательно)",
    check: "Как часто спрашивать статус", send: "Отправить", cancel: "Отмена", ok: "Отправлено: агент передаст в Telegram и проконтролирует",
    replyPh: "Ваше решение: например, предупреди, пусть завтра в 9:00 подойдёт ко мне", about: "Тема",
    h1: "1 час", h2: "2 часа", h4: "4 часа", d1: "раз в день",
  },
};

export type DialogState =
  | { mode: "task"; assigneeId?: number | null; title?: string }
  | { mode: "reply"; escId: number; summary: string; subjectId?: number | null; subject?: string | null };

export function TaskDialog({ state, onClose, onDone }: { state: DialogState | null; onClose: () => void; onDone?: (msg: string) => void }) {
  const { lang } = useI18n();
  const L = TXT[lang === "ru" ? "ru" : "uz"];
  const [emps, setEmps] = useState<Emp[]>([]);
  const [mode, setMode] = useState<"task" | "reply">("task");
  const [who, setWho] = useState<number | "">("");
  const [title, setTitle] = useState("");
  const [desc, setDesc] = useState("");
  const [due, setDue] = useState("");
  const [check, setCheck] = useState(240);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  useEffect(() => {
    if (!state) return;
    setMode(state.mode); setErr(""); setDesc(""); setDue(""); setCheck(240);
    setTitle(state.mode === "task" ? state.title ?? "" : "");
    setWho((state.mode === "task" ? state.assigneeId : state.subjectId) ?? "");
    if (!emps.length) api<Emp[]>("/api/employees").then((r) => setEmps(r.filter((e) => e.active))).catch(() => {});
  }, [state]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!state) return null;
  const canTask = state.mode === "task" || !!state.subjectId;

  async function submit() {
    setBusy(true); setErr("");
    try {
      if (mode === "reply" && state?.mode === "reply") {
        await post(`/api/escalations/${state.escId}/reply`, { text: title });
      } else {
        if (!who) throw new Error(L.pick);
        await post("/api/tasks", { assignee_id: who, title, description: desc || null, due_at: due || null, checkin_minutes: check });
      }
      onDone?.(L.ok);
      onClose();
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="dlg-wrap" onClick={onClose}>
      <form className="dlg" onClick={(e) => e.stopPropagation()} onSubmit={(e) => { e.preventDefault(); if (title.trim()) submit(); }}>
        {state.mode === "reply" && canTask ? (
          <div className="atabs">
            <button type="button" className={mode === "reply" ? "on" : ""} onClick={() => setMode("reply")}>{L.reply}</button>
            <button type="button" className={mode === "task" ? "on" : ""} onClick={() => setMode("task")}>{L.task}</button>
          </div>
        ) : <h3>{state.mode === "reply" ? L.reply : L.task}</h3>}

        {state.mode === "reply" && (
          <div className="dlg-about"><small>{L.about}</small>{state.subject && <b>{state.subject}</b>}<p>{state.summary}</p></div>
        )}

        {mode === "task" && (
          <label>{L.who}
            <select value={who} onChange={(e) => setWho(e.target.value ? Number(e.target.value) : "")} required>
              <option value="">{L.pick}</option>
              {emps.map((e) => <option key={e.id} value={e.id}>{e.full_name}{e.department ? ` — ${e.department}` : ""}</option>)}
            </select>
          </label>
        )}
        <label>{mode === "task" ? L.what : L.reply}
          <textarea rows={mode === "task" ? 3 : 4} value={title} onChange={(e) => setTitle(e.target.value)}
            placeholder={mode === "task" ? L.whatPh : L.replyPh} autoFocus required />
        </label>
        {mode === "task" && <>
          <label>{L.more}<textarea rows={2} value={desc} onChange={(e) => setDesc(e.target.value)} /></label>
          <div className="dlg-row">
            <label>{L.due}<input type="datetime-local" value={due} onChange={(e) => setDue(e.target.value)} /></label>
            <label>{L.check}
              <select value={check} onChange={(e) => setCheck(Number(e.target.value))}>
                <option value={60}>{L.h1}</option><option value={120}>{L.h2}</option>
                <option value={240}>{L.h4}</option><option value={1440}>{L.d1}</option>
              </select>
            </label>
          </div>
        </>}
        {err && <div className="bad" style={{ fontSize: 12.5 }}>{err}</div>}
        <div className="dlg-act">
          <button type="button" className="btn" onClick={onClose}>{L.cancel}</button>
          <button type="submit" className="btn pri" disabled={busy || !title.trim()}>{busy ? "…" : L.send}</button>
        </div>
      </form>
    </div>
  );
}

export const DLG_TXT = TXT;
