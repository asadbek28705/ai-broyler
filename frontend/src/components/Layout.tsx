import { useEffect, useState, type ReactNode } from "react";
import { NavLink, useLocation } from "react-router-dom";
import { useI18n, type Lang } from "../i18n";
import { useAuth } from "../lib/auth";
import { usePoll } from "../lib/hooks";
import { Icon } from "./Icon";

type SysStatus = {
  anthropic: { set: boolean; model: string }; bot: { connected: boolean; name: string | null };
  userbot: { connected: boolean; name: string | null }; cameras_online: number; scale_recent: boolean;
};

export const NAV: { to: string; icon: string; key: string; ready: boolean }[] = [
  { to: "/", icon: "today", key: "nav.today", ready: true },
  { to: "/bolimlar", icon: "depts", key: "nav.departments", ready: true },
  { to: "/hisobotlar", icon: "reports", key: "nav.reports", ready: true },
  { to: "/xodimlar", icon: "staff", key: "nav.staff", ready: true },
  { to: "/ofis", icon: "office", key: "nav.office", ready: true },
  { to: "/agentlar", icon: "agents", key: "nav.agents", ready: true },
  // Ma'lumot kelganda ochiladi (hozircha menyuda ko'rinmaydi)
  { to: "/savdo", icon: "sales", key: "nav.sales", ready: false },
  { to: "/ferma", icon: "farm", key: "nav.farm", ready: false },
  { to: "/ombor", icon: "warehouse", key: "nav.warehouse", ready: false },
  { to: "/tarozi", icon: "scale", key: "nav.scale", ready: false },
  { to: "/kameralar", icon: "cameras", key: "nav.cameras", ready: false },
];

function Clock() {
  const [now, setNow] = useState(new Date());
  useEffect(() => {
    const id = setInterval(() => setNow(new Date()), 1000);
    return () => clearInterval(id);
  }, []);
  return <span className="clock">{now.toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit" })}</span>;
}

export function Layout({ title, sub, actions, children }: { title: string; sub?: string; actions?: ReactNode; children: ReactNode }) {
  const { t, lang } = useI18n();
  const { me, logout, changeLang } = useAuth();
  const { data: sys } = usePoll<SysStatus>("/api/system", 20000);
  useEffect(() => {
    document.title = `${title} — ${t("app.name")}`;
  }, [title, t]);
  const [menu, setMenu] = useState(false);
  const [theme, setTheme] = useState(() => document.documentElement.dataset.theme || "light");
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    try { localStorage.setItem("theme", theme); } catch { /* */ }
  }, [theme]);
  const loc = useLocation();
  useEffect(() => setMenu(false), [loc.pathname]);
  const dot = (ok: boolean | undefined) => <span className={`dot ${ok ? "ok" : "bad"}`} />;
  return (
    <div className={`app${menu ? " menu-open" : ""}`}>
      <div className="scrim" onClick={() => setMenu(false)} />
      <aside className="side">
        <div className="brand">
          <div className="logo"><span style={{ color: "#fff" }}><Icon name="logo" /></span></div>
          <div><b>{t("app.name")}</b><small>{t("app.sub")}</small></div>
        </div>
        <nav className="nav">
          {NAV.filter((n) => n.ready).map((n) => (
            <NavLink key={n.to} to={n.to} end={n.to === "/"} className={({ isActive }) => (isActive ? "on" : "")}>
              <Icon name={n.icon} />
              <span style={{ flex: 1 }}>{t(n.key)}</span>
              {!n.ready && <small className="mute" style={{ fontSize: 10.5 }}>{t("nav.soon")}</small>}
            </NavLink>
          ))}
        </nav>
        <div className="foot">
          <div className="sys">
            <div><span>{t("sys.claude")}</span>{dot(sys?.anthropic.set)}</div>
            <div><span>{t("sys.userbot")}</span>{dot(sys?.userbot.connected)}</div>
            <div><span>{t("sys.bot")}</span>{dot(sys?.bot.connected)}</div>
            <div><span>{t("sys.cameras")}</span>{dot((sys?.cameras_online ?? 0) > 0)}</div>
            <div><span>{t("sys.scale")}</span>{dot(sys?.scale_recent)}</div>
          </div>
          <div style={{ marginTop: 14, paddingTop: 12, borderTop: "1px solid var(--line)", display: "flex", alignItems: "center", gap: 8 }}>
            <div style={{ flex: 1, minWidth: 0 }}>
              <div style={{ color: "var(--ink)", fontWeight: 600, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{me?.full_name}</div>
              <select value={lang} onChange={(e) => changeLang(e.target.value as Lang)} aria-label={t("lang")} style={{ padding: "2px 6px", marginTop: 4, fontSize: 12 }}>
                <option value="uz">O'zbekcha</option>
                <option value="ru">Русский</option>
              </select>
            </div>
            <button className="btn" title={t("logout")} onClick={logout}><Icon name="logout" size={15} /></button>
          </div>
          <button className="btn theme-btn" onClick={() => setTheme(theme === "dark" ? "light" : "dark")}>
            {theme === "dark" ? (lang === "ru" ? "☀️ Дневной режим" : "☀️ Kunduzgi rejim") : (lang === "ru" ? "🌙 Ночной режим" : "🌙 Tungi rejim")}
          </button>
        </div>
      </aside>
      <div className="main">
        <div className="top">
          <button className="btn burger" aria-label="Menyu" onClick={() => setMenu(true)}>
            <svg viewBox="0 0 24 24"><path d="M4 7h16M4 12h16M4 17h16" /></svg>
          </button>
          <div style={{ minWidth: 0 }}><h1>{title}</h1>{sub && <div className="sub">{sub}</div>}</div>
          <span className="sp" />
          {actions}
          <Clock />
        </div>
        <div className="content grid">{children}</div>
      </div>
    </div>
  );
}
