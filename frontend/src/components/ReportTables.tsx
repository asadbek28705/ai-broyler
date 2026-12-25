import { useState } from "react";
import { usePoll } from "../lib/hooks";
import { useI18n } from "../i18n";

type RD = {
  id: number; kind: string; title: string; employee: string | null; columns: string[];
  rows: (string | number | null)[][]; totals: Record<string, number | null>; check: string | null; photo: boolean; at: string;
};
type Resp = { day: string; days: string[]; items: RD[] };

const KIND: Record<string, string> = {
  chakana_savdo: "Chakana savdo", magazin_berilgan: "Magazinga berilgan", ulgurji_savdo: "Ulgurji savdo",
  qarzdorlik: "Qarzdorlik", kirim_pullar: "Kirim pullar", omborga_kirim: "Omborga kirim",
  ishlab_chiqarish: "Ishlab chiqarish", xarajat: "Xarajat", boshqa: "Boshqa",
};
const fmt = (v: string | number | null | undefined) =>
  v == null || v === "" ? "" : typeof v === "number" ? v.toLocaleString("ru-RU", { maximumFractionDigits: 2 }).replace(/,/g, ",") : String(v);

/** Xodimlar tashlagan hisobot rasmlaridan o'qilgan to'liq jadvallar (bitta ham qator tushib qolmaydi). */
export function ReportTables() {
  const { lang } = useI18n();
  const [day, setDay] = useState<string | null>(null);
  const { data } = usePoll<Resp>(`/api/overview/report-data${day ? `?day=${day}` : ""}`, 30000);
  const [open, setOpen] = useState<number | null>(null);
  const [photo, setPhoto] = useState<number | null>(null);
  const T = lang === "ru"
    ? { h: "Данные отчётов (из фото)", none: "За этот день данных отчётов нет", check: "Проверка", pic: "Фото", rows: "строк" }
    : { h: "Hisobot ma'lumotlari (rasmdan o'qilgan)", none: "Bu kun uchun hisobot ma'lumoti yo'q", check: "Tekshiruv", pic: "Rasm", rows: "qator" };
  return (
    <div className="card" style={{ gridColumn: "1 / -1" }}>
      <div className="hd">
        <h2>{T.h}</h2>
        <div className="chips" style={{ marginLeft: "auto" }}>
          {(data?.days ?? []).slice(0, 7).map((d) => (
            <button key={d} className={(day ?? data?.day) === d ? "on" : ""} onClick={() => setDay(d)}>{d.slice(8, 10)}.{d.slice(5, 7)}</button>
          ))}
        </div>
      </div>
      <div className="bd flush">
        {data && data.items.length === 0 && <div className="empty">{T.none}</div>}
        {data?.items.map((r) => (
          <div key={r.id} className="rd">
            <button className="rd-hd" onClick={() => setOpen(open === r.id ? null : r.id)}>
              <span className="tag info">{KIND[r.kind] ?? r.kind}</span>
              <b className="rd-title">{r.title}</b>
              <span className="mute rd-meta">{r.employee} · {r.rows.length} {T.rows}</span>
              <span className="mute">{open === r.id ? "▲" : "▼"}</span>
            </button>
            <div className="rd-totals">
              {Object.entries(r.totals).filter(([, v]) => v != null).map(([k, v]) => (
                <span key={k}><small>{k}</small><b>{fmt(v)}</b></span>
              ))}
            </div>
            {open === r.id && (
              <div className="rd-body">
                <div className="rd-scroll">
                  <table className="rd-table">
                    <thead><tr>{r.columns.map((c, i) => <th key={i}>{c}</th>)}</tr></thead>
                    <tbody>{r.rows.map((row, i) => (
                      <tr key={i}>{row.map((v, j) => <td key={j} className={typeof v === "number" ? "n" : ""}>{fmt(v)}</td>)}</tr>
                    ))}</tbody>
                  </table>
                </div>
                {r.check && <div className="rd-check"><b>{T.check}:</b> {r.check}</div>}
                {r.photo && (
                  <div>
                    <button className="btn" onClick={() => setPhoto(photo === r.id ? null : r.id)}>🖼 {T.pic}</button>
                    {photo === r.id && <img className="rd-photo" src={`/api/overview/report-data/${r.id}/photo`} alt={r.title} />}
                  </div>
                )}
              </div>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}
