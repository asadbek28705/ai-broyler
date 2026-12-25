import { usePoll } from "../lib/hooks";

type U = {
  days: { day: string; calls: number; input: number; output: number; cache_read: number; usd: number }[];
  today: { calls: number; usd: number } | null; month_usd: number; note: string;
};

/** Claude API sarfi: bugun, shu oy va oxirgi kunlar (taxminiy narx). */
export function UsageCard() {
  const { data } = usePoll<U>("/api/usage", 60000);
  const last = (data?.days ?? []).slice(-14);
  const max = Math.max(0.01, ...last.map((d) => d.usd));
  const usd = (x: number, d = 2) => "$" + x.toFixed(d);
  const today = data?.today;
  return (
    <div className="card usage">
      <div className="hd"><h2>Claude AI sarfi</h2><span className="meta">{data?.note}</span></div>
      <div className="bd">
        <div className="kpis">
          <div className="kpi"><div className="l">Bugun</div><div className="v">{usd(today?.usd ?? 0)}</div><div className="s">{today?.calls ?? 0} ta murojaat</div></div>
          <div className="kpi"><div className="l">Shu oy</div><div className="v">{usd(data?.month_usd ?? 0)}</div></div>
          <div className="kpi"><div className="l">1 murojaat o'rtacha</div><div className="v">{today?.calls ? usd(today.usd / today.calls, 3) : "—"}</div></div>
        </div>
        {last.length > 1 && (
          <div className="ubars">
            {last.map((d) => (
              <div key={d.day} title={d.day + ": " + usd(d.usd) + ", " + d.calls + " murojaat"}>
                <i style={{ height: (100 * d.usd) / max + "%" }} /><small>{d.day.slice(8)}</small>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
