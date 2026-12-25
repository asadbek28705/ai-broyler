// 3D ofis sahifasi: sahna + o'ng panel (tanlangan odam/xona), xonalar ro'yxati, yangi kelganlar xabari.
import { md } from "../lib/overview";
import { useEffect, useMemo, useRef, useState } from "react";
import { usePoll } from "../lib/hooks";
import { OfficeWorld, type Company, type Person, type Selection } from "./world";

const SEEN_KEY = "o3_seen";
type Toast = { id: number; name: string; room: string };

function loadSeen(): Set<number> {
  try { return new Set(JSON.parse(localStorage.getItem(SEEN_KEY) || "[]") as number[]); } catch { return new Set(); }
}

export default function Office3D() {
  const host = useRef<HTMLDivElement>(null);
  const world = useRef<OfficeWorld | null>(null);
  const { data, error } = usePoll<Company>("/api/office/company", 10000);
  const [sel, setSel] = useState<Selection>(null);
  const [toasts, setToasts] = useState<Toast[]>([]);
  const seen = useRef<Set<number>>(loadSeen());

  useEffect(() => {
    if (!host.current) return;
    const w = new OfficeWorld(host.current);
    world.current = w;
    w.onSelect = setSel;
    w.onArrive = (p, room) => {
      const id = Date.now() + p.id;
      setToasts((t) => [...t, { id, name: p.name, room }]);
      setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), 7000);
    };
    return () => { w.dispose(); world.current = null; };
  }, []);

  useEffect(() => {
    if (!data || !world.current) return;
    world.current.sync(data, seen.current);
    const all = [...data.directors, ...data.departments.flatMap((d) => [d.head, ...d.staff])].filter(Boolean) as Person[];
    all.forEach((p) => seen.current.add(p.id));
    localStorage.setItem(SEEN_KEY, JSON.stringify([...seen.current]));
    // tanlangan odam ma'lumoti yangilansin
    setSel((s) => {
      if (s?.kind !== "person") return s;
      const p = all.find((x) => x.id === s.person.id);
      return p ? { ...s, person: p } : null;
    });
  }, [data]);

  const stats = useMemo(() => {
    if (!data) return null;
    const heads = data.departments.filter((d) => d.head).length;
    const people = data.departments.reduce((n, d) => n + (d.head ? 1 : 0) + d.staff.length, 0);
    const learned = data.departments.filter((d) => d.head?.onboarding?.status === "done").length;
    return { rooms: data.departments.length, heads, people, learned };
  }, [data]);

  const focus = (id: string) => { world.current?.focus(id); if (id !== "all") setSel({ kind: "room", roomId: id }); else setSel(null); };
  const room = sel?.kind === "room" ? roomInfo(data, sel.roomId) : null;

  return (
    <div className="o3">
      <div ref={host} className="o3-stage" />

      <div className="o3-hud">
        <div className="o3-title">
          <b>{data?.company ?? "Korxona"}</b>
          <span>raqamli ofis</span>
        </div>
        {stats && (
          <div className="o3-stats">
            <div><em>{stats.rooms}</em>bo'lim</div>
            <div><em>{stats.people}</em>xodim</div>
            <div><em>{stats.learned}/{stats.heads}</em>o'rganildi</div>
          </div>
        )}
        {error && <div className="o3-err">{error}</div>}
      </div>

      <div className="o3-rooms">
        <button onClick={() => focus("all")}>Umumiy ko'rinish</button>
        <button onClick={() => focus("exec")}>Rahbariyat</button>
        <button onClick={() => focus("hall")}>Yig'ilishlar zali</button>
        <button onClick={() => focus("ai")}>AI markazi</button>
        {data?.departments.map((d) => (
          <button key={d.id} className={d.pending ? "pend" : ""} onClick={() => focus(`d${d.id}`)}>
            {d.pending ? `Aniqlanmoqda · ${d.head?.name ?? ""}` : d.name}
          </button>
        ))}
      </div>

      <div className="o3-legend">
        <span><i style={{ background: "#58a6ff" }} />rahbar</span>
        <span><i style={{ background: "#d6a23a" }} />agent o'rganmoqda</span>
        <span><i style={{ background: "#3fb67a" }} />tanishildi</span>
        <span><i style={{ background: "#5d6a7a" }} />xodim</span>
      </div>

      <div className="o3-toasts">
        {toasts.map((t) => (
          <div key={t.id} className="o3-toast"><b>Yangi xodim</b>{t.name} — {t.room} xonasiga kirmoqda</div>
        ))}
      </div>

      {sel && (
        <aside className="o3-panel">
          <button className="x" onClick={() => { setSel(null); world.current?.select(null); }}>×</button>
          {sel.kind === "person" ? <PersonCard p={sel.person} room={sel.room} /> : room ? <RoomCard r={room} /> : null}
        </aside>
      )}
    </div>
  );
}

type RoomView = { title: string; kind: string; people: Person[]; profile?: string | null; meeting?: Company["meeting"] };

function roomInfo(d: Company | null, id: string): RoomView | null {
  if (!d) return null;
  if (id === "exec") return { title: "Rahbariyat", kind: "Katta boshliqlar", people: d.directors };
  if (id === "ai") return { title: "AI markazi", kind: `${d.agents.length} ta AI agent ishlaydi`, people: [] };
  if (id === "hall") return { title: "Yig'ilishlar zali", kind: "Yig'ilishlar", people: [], meeting: d.meeting };
  const dep = d.departments.find((x) => `d${x.id}` === id);
  if (!dep) return null;
  return { title: dep.pending ? "Bo'lim aniqlanmoqda" : dep.name, kind: "Bo'lim", profile: dep.profile,
           people: [dep.head, ...dep.staff].filter(Boolean) as Person[] };
}

function status(p: Person) {
  if (p.is_director) return <span className="tag info">rahbar</span>;
  const o = p.onboarding;
  if (!o) return <span className="tag">xodim</span>;
  if (o.status === "done") return <span className="tag ok">tanishildi</span>;
  return <span className="tag warn">o'rganilmoqda · {o.done}/{o.total}</span>;
}

function PersonCard({ p, room }: { p: Person; room: string }) {
  const o = p.onboarding;
  return (
    <div>
      <div className="o3-pk">{room}</div>
      <h3>{p.name}</h3>
      <div className="o3-sub">
        {p.address && p.address !== p.name ? <>Murojaat: <b>{p.address}</b> · </> : null}
        {p.position || "lavozim aniqlanmoqda"}
        {p.username ? <> · @{p.username}</> : null}
      </div>
      <div style={{ margin: "10px 0 14px" }}>{status(p)}</div>
      {o && (
        <>
          <div className="o3-pk">Agent o'rgangan narsalar</div>
          <div className="bar" style={{ width: "100%", margin: "6px 0 12px" }}>
            <i style={{ width: `${(o.done / o.total) * 100}%`, background: o.status === "done" ? "var(--ok)" : "var(--warn)" }} />
          </div>
          {o.notes.length === 0 && <div className="mute">Hali javob yo'q</div>}
          <dl className="o3-notes">
            {o.notes.map((n, i) => (
              <div key={i}><dt>{n.label.split(":")[0]}</dt><dd>{n.answer}</dd></div>
            ))}
          </dl>
        </>
      )}
    </div>
  );
}

function RoomCard({ r }: { r: RoomView }) {
  return (
    <div>
      <div className="o3-pk">{r.kind}</div>
      <h3>{r.title}</h3>
      {r.profile && <div className="o3-sub md" dangerouslySetInnerHTML={{ __html: md(r.profile) }} />}
      {r.meeting !== undefined && (
        r.meeting ? (
          <>
            <div className="o3-sub">{r.meeting.title} · {new Date(r.meeting.starts_at).toLocaleString("uz-UZ", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" })}</div>
            <ul className="o3-list">
              {r.meeting.invites.map((i) => (
                <li key={i.employee_id}>{i.name}
                  <span className={`tag ${["accepted", "attended", "present"].includes(i.status) ? "ok" : i.status === "pending" ? "warn" : "bad"}`}>
                    {["accepted", "attended", "present"].includes(i.status) ? "keladi" : i.status === "pending" ? "kutilmoqda" : i.status === "excused" ? "uzrli" : "kelmaydi"}
                  </span>
                </li>
              ))}
            </ul>
          </>
        ) : <div className="mute">Rejalashtirilgan yig'ilish yo'q</div>
      )}
      {r.people.length > 0 && (
        <ul className="o3-list">
          {r.people.map((p) => <li key={p.id}><span>{p.name}<small>{p.position || ""}</small></span>{status(p)}</li>)}
        </ul>
      )}
    </div>
  );
}
