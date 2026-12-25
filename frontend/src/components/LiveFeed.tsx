import { useState } from "react";
import { useI18n } from "../i18n";
import { useStream, type StreamEvent } from "../lib/hooks";
import { hm, ROLE_COLOR } from "../lib/format";

const ta = typeof document !== "undefined" ? document.createElement("textarea") : null;
/** Telegram HTML belgilari (<b>, &quot;) siz oddiy matn */
function clean(s: string | null): string {
  if (!s) return "";
  let out = s.replace(/<[^>]+>/g, "");
  if (ta) { ta.innerHTML = out; out = ta.value; }
  return out.replace(/<[^>]+>/g, "");
}

export type FeedItem = { id?: number; ts: string; agent: string; state: string; text: string | null; to?: string | null };

/** Agentlar harakati: boshida API'dan, keyin jonli oqimdan qo'shilib boradi. */
export function LiveFeed({ initial, filter, max = 60 }: { initial: FeedItem[]; filter?: string | null; max?: number }) {
  const { t } = useI18n();
  const [extra, setExtra] = useState<FeedItem[]>([]);
  const online = useStream((e: StreamEvent) => {
    if (e.type === "activity") setExtra((x) => [e.data as unknown as FeedItem, ...x].slice(0, max));
  });
  const seen = new Set<string>();
  const items = [...extra, ...initial]
    .filter((f) => {
      const k = `${f.ts}|${f.agent}|${f.text}`;
      if (seen.has(k)) return false;
      seen.add(k);
      if (f.text && /^[a-z_]+$/.test(f.text.trim())) return false;  // ichki vosita nomi (save_onboarding_answer ...) ko'rsatilmaydi
      return !filter || f.agent === filter || f.to === filter;
    })
    .slice(0, max);
  return (
    <div>
      <div style={{ display: "flex", alignItems: "center", gap: 6, padding: "8px 16px", borderBottom: "1px solid var(--line)", fontSize: 12 }} className="mute">
        <span className={`dot ${online ? "ok" : "bad"}`} /> {online ? t("live") : t("offline")}
      </div>
      {items.length === 0 && <div className="empty">{t("empty")}</div>}
      {items.map((f, i) => (
        <div key={`${f.ts}-${i}`} style={{ padding: "9px 16px", borderBottom: "1px solid var(--line)" }}>
          <div style={{ display: "flex", gap: 6, alignItems: "center", fontSize: 12 }}>
            <b style={{ color: ROLE_COLOR[f.agent] ?? "var(--ink)", fontWeight: 600 }}>{t(`agent.${f.agent}`)}</b>
            {f.to && <><span className="mute">→</span><b style={{ color: ROLE_COLOR[f.to], fontWeight: 600 }}>{t(`agent.${f.to}`)}</b></>}
            {f.state === "escalating" && <span className="tag bad">{t("agents.state.escalating")}</span>}
            <span className="mono mute" style={{ marginLeft: "auto", fontSize: 11 }}>{hm(f.ts)}</span>
          </div>
          <div className="clamp" style={{ color: "var(--ink2)", fontSize: 12.5, marginTop: 2 }}>{clean(f.text)}</div>
        </div>
      ))}
    </div>
  );
}
