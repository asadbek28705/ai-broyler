import { useState, type FormEvent } from "react";
import { useI18n } from "../i18n";
import { useAuth } from "../lib/auth";
import { Icon } from "../components/Icon";

export default function Login() {
  const { t, lang, setLang } = useI18n();
  const { login } = useAuth();
  const [u, setU] = useState("");
  const [p, setP] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setErr("");
    try {
      await login(u, p);
    } catch {
      setErr(t("login.error"));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div style={{ minHeight: "100vh", display: "grid", placeItems: "center", padding: 24 }}>
      <form onSubmit={submit} className="card" style={{ width: 360, padding: 28 }}>
        <div className="brand" style={{ padding: 0, border: 0, marginBottom: 22 }}>
          <div className="logo"><span style={{ color: "#fff" }}><Icon name="logo" /></span></div>
          <div><b>{t("app.name")}</b><small>{t("app.sub")}</small></div>
        </div>
        <h1 style={{ fontSize: 17, margin: "0 0 16px" }}>{t("login.title")}</h1>
        <label className="mute" style={{ fontSize: 12 }}>{t("login.username")}</label>
        <input value={u} onChange={(e) => setU(e.target.value)} autoComplete="username" autoFocus required style={{ width: "100%", margin: "4px 0 12px" }} />
        <label className="mute" style={{ fontSize: 12 }}>{t("login.password")}</label>
        <input type="password" value={p} onChange={(e) => setP(e.target.value)} autoComplete="current-password" required style={{ width: "100%", margin: "4px 0 16px" }} />
        {err && <div className="bad" style={{ marginBottom: 12, fontSize: 12.5 }}>{err}</div>}
        <button className="btn pri" disabled={busy} style={{ width: "100%", justifyContent: "center", padding: "9px 12px" }}>{t("login.submit")}</button>
        <div style={{ marginTop: 16, textAlign: "center" }}>
          <select value={lang} onChange={(e) => setLang(e.target.value as "uz" | "ru")} aria-label={t("lang")}>
            <option value="uz">O'zbekcha</option>
            <option value="ru">Русский</option>
          </select>
        </div>
      </form>
    </div>
  );
}
