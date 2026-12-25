import type { ReactNode } from "react";
import { useI18n } from "../i18n";

export function Card({ title, meta, children, span = 12, flush = true, scroll = true }: {
  title: ReactNode; meta?: ReactNode; children: ReactNode; span?: number; flush?: boolean; scroll?: boolean;
}) {
  return (
    <div className="card" style={{ gridColumn: span >= 12 ? "1 / -1" : `span ${span}` }}>
      <div className="hd"><h2>{title}</h2>{meta != null && <span className="meta">{meta}</span>}</div>
      <div className={`bd${flush ? " flush" : ""}${scroll ? " scroll" : ""}`}>{children}</div>
    </div>
  );
}

export function Kpi({ label, value, unit, sub, color }: { label: string; value: ReactNode; unit?: string; sub?: string; color?: string }) {
  return (
    <div className="kpi" style={{ ["--k" as string]: color }}>
      <div className="l">{label}</div>
      <div className="v">{value}{unit && <small>{unit}</small>}</div>
      {sub ? <div className="s">{sub}</div> : null}
    </div>
  );
}

export function Tag({ kind, children, color }: { kind?: "ok" | "bad" | "warn" | "info"; children: ReactNode; color?: string }) {
  return <span className={`tag ${kind ?? ""}`} style={color ? { color } : undefined}>{children}</span>;
}

export type Col<T> = { head: ReactNode; cell: (r: T) => ReactNode; num?: boolean };

export function Table<T>({ rows, cols, empty }: { rows: T[] | undefined | null; cols: Col<T>[]; empty?: string }) {
  const { t } = useI18n();
  if (!rows || !rows.length) return <div className="empty">{empty ?? t("empty")}</div>;
  return (
    <table>
      {cols.some((c) => c.head) && <thead><tr>{cols.map((c, i) => <th key={i} className={c.num ? "n" : ""}>{c.head}</th>)}</tr></thead>}
      <tbody>
        {rows.map((r, i) => (
          <tr key={i}>{cols.map((c, j) => <td key={j} className={c.num ? "n" : ""} data-l={typeof c.head === "string" && c.head ? c.head : undefined}>{c.cell(r)}</td>)}</tr>
        ))}
      </tbody>
    </table>
  );
}

export function Bar({ pct, color }: { pct: number; color: string }) {
  return <div className="bar" style={{ width: 110 }}><i style={{ width: `${Math.max(0, Math.min(100, pct))}%`, background: color }} /></div>;
}
