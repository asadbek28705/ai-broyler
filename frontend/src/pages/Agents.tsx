import { lazy, Suspense, useState } from "react";
import { useI18n } from "../i18n";
import { usePoll } from "../lib/hooks";
import { ROLE_CODE, ROLE_COLOR } from "../lib/format";
import { Layout } from "../components/Layout";
import { Card, Tag } from "../components/ui";
import { LiveFeed, type FeedItem } from "../components/LiveFeed";
import { UsageCard } from "../components/UsageCard";

const Office3D = lazy(() => import("../office3d/Office3D"));

type Agent = { key: string; state: string; text: string | null; done_today: number; about: string };
type Office = { agents: Agent[]; feed: FeedItem[] };

export default function Agents() {
  const { t } = useI18n();
  const [tab, setTab] = useState<"office" | "agents">("agents");
  const { data } = usePoll<Office>(tab === "agents" ? "/api/office" : null, 5000);
  const [sel, setSel] = useState<string | null>(null);
  return (
    <Layout title={t("agents.title")} sub={t("agents.sub")}>
      <div className="atabs">
        <button className={tab === "office" ? "on" : ""} onClick={() => setTab("office")}>3D ofis</button>
        <button className={tab === "agents" ? "on" : ""} onClick={() => setTab("agents")}>Agentlar faoliyati</button>
      </div>
      {tab === "office" ? (
        <Suspense fallback={<div className="o3" style={{ display: "grid", placeItems: "center", color: "var(--mute)" }}>Ofis yuklanmoqda…</div>}>
          <Office3D />
        </Suspense>
      ) : (<>
      <UsageCard />
      <div style={{ display: "grid", gap: 12, gridTemplateColumns: "repeat(auto-fit, minmax(210px, 1fr))" }}>
        {data?.agents.map((a) => {
          const busy = a.state !== "idle";
          return (
            <button key={a.key} onClick={() => setSel(sel === a.key ? null : a.key)} className="card"
              style={{ textAlign: "left", padding: 14, cursor: "pointer", color: "inherit", font: "inherit", borderColor: sel === a.key ? "var(--acc)" : undefined }}>
              <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                <div style={{ width: 32, height: 32, borderRadius: 8, background: ROLE_COLOR[a.key], color: "#fff", display: "grid", placeItems: "center", font: "700 11px var(--mono)" }}>{ROLE_CODE[a.key]}</div>
                <b style={{ fontWeight: 600 }}>{t(`agent.${a.key}`)}</b>
                <span style={{ marginLeft: "auto" }}><Tag kind={a.state === "escalating" ? "bad" : busy ? "ok" : undefined}>{t(`agents.state.${a.state}`)}</Tag></span>
              </div>
              <div style={{ marginTop: 10, color: "var(--ink2)", fontSize: 12.5, minHeight: 36 }}>{a.text || "—"}</div>
              <div className="mute" style={{ fontSize: 11.5, marginTop: 6 }}>{t("agents.today", { n: a.done_today })}</div>
            </button>
          );
        })}
      </div>
      <Card title={t("card.feed")} meta={sel ? t(`agent.${sel}`) : ""} scroll={false}>
        <LiveFeed initial={data?.feed ?? []} filter={sel} />
      </Card>
      </>)}
    </Layout>
  );
}
