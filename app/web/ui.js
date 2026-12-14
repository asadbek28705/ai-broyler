// Umumiy: token, menyu, tizim holati, formatlash
(() => {
  const q = new URLSearchParams(location.search).get("token");
  if (q) {
    localStorage.setItem("agent_token", q);
    const p = new URLSearchParams(location.search); p.delete("token");
    history.replaceState(null, "", location.pathname + (p.toString() ? "?" + p : ""));
  }
})();
window.TOKEN = localStorage.getItem("agent_token") || (() => {
  const t = prompt("Kirish kaliti (.env dagi API_TOKEN):") || ""; localStorage.setItem("agent_token", t); return t;
})();

const ICONS = {
  panel: '<path d="M3 3h7v9H3zM14 3h7v5h-7zM14 12h7v9h-7zM3 16h7v5H3z"/>',
  ai: '<circle cx="12" cy="12" r="3"/><circle cx="5" cy="5" r="2"/><circle cx="19" cy="5" r="2"/><circle cx="5" cy="19" r="2"/><circle cx="19" cy="19" r="2"/><path d="M7 7l3 3M17 7l-3 3M7 17l3-3M17 17l-3-3"/>',
  office: '<path d="M3 21V8l9-5 9 5v13"/><path d="M9 21v-6h6v6"/><path d="M7 10h2M15 10h2"/>',
  cam: '<rect x="2" y="6" width="14" height="12" rx="2"/><path d="M16 10l6-3v10l-6-3"/>',
  scale: '<path d="M12 3v18M5 21h14"/><path d="M5 7h14"/><path d="M5 7l-3 7a3 3 0 006 0zM19 7l-3 7a3 3 0 006 0z"/>',
  setup: '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 00.3 1.8l.1.1a2 2 0 11-2.8 2.8l-.1-.1a1.7 1.7 0 00-1.8-.3 1.7 1.7 0 00-1 1.5V21a2 2 0 11-4 0v-.1a1.7 1.7 0 00-1.1-1.5 1.7 1.7 0 00-1.8.3l-.1.1a2 2 0 11-2.8-2.8l.1-.1a1.7 1.7 0 00.3-1.8 1.7 1.7 0 00-1.5-1H3a2 2 0 110-4h.1a1.7 1.7 0 001.5-1.1 1.7 1.7 0 00-.3-1.8l-.1-.1a2 2 0 112.8-2.8l.1.1a1.7 1.7 0 001.8.3H9a1.7 1.7 0 001-1.5V3a2 2 0 114 0v.1a1.7 1.7 0 001 1.5 1.7 1.7 0 001.8-.3l.1-.1a2 2 0 112.8 2.8l-.1.1a1.7 1.7 0 00-.3 1.8V9a1.7 1.7 0 001.5 1H21a2 2 0 110 4h-.1a1.7 1.7 0 00-1.5 1z"/>',
  dl: '<path d="M12 3v12M7 10l5 5 5-5M5 21h14"/>', ul: '<path d="M12 21V9M7 14l5-5 5 5M5 3h14"/>',
  refresh: '<path d="M21 12a9 9 0 11-3-6.7L21 8M21 3v5h-5"/>',
};
window.icon = (n) => `<svg viewBox="0 0 24 24">${ICONS[n] || ""}</svg>`;

const PAGES = [["/", "panel", "Boshqaruv paneli"], ["/markaz", "ai", "AI markazi"], ["/office", "office", "Agentlar ofisi"],
  ["/kameralar", "cam", "Kameralar"], ["/tarozi", "scale", "Tarozi"], ["/sozlash", "setup", "Sozlash"]];

window.renderShell = (title, sub) => {
  const side = document.getElementById("side");
  side.innerHTML = `<div class="brand"><div class="logo"><svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2"><path d="M12 2l8 4.5v9L12 20l-8-4.5v-9z"/><path d="M12 11l8-4.5M12 11v9M12 11L4 6.5"/></svg></div>
    <div><b>Chorkesar AI</b><small>Boshqaruv tizimi</small></div></div>
    <nav class="nav">${PAGES.map(([h, i, t]) => `<a href="${h}" class="${location.pathname === h ? "on" : ""}">${icon(i)}${t}</a>`).join("")}</nav>
    <div class="foot"><div class="sys" id="sys"></div></div>`;
  const top = document.getElementById("top");
  if (top && !top.dataset.done) {
    top.dataset.done = 1;
    top.insertAdjacentHTML("afterbegin", `<div><h1>${title}</h1><div class="sub">${sub || ""}</div></div><span class="sp"></span>`);
    top.insertAdjacentHTML("beforeend", `<span class="clock" id="clock"></span>`);
    const tick = () => { document.getElementById("clock").textContent = new Date().toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit" }); };
    tick(); setInterval(tick, 1000);
  }
  loadSys(); setInterval(loadSys, 20000);
};

async function loadSys() {
  try {
    const s = await api("/api/setup/status");
    const row = (n, ok, t) => `<div><span>${n}</span><span title="${esc(t || "")}"><span class="dot ${ok ? "ok" : "bad"}"></span></span></div>`;
    document.getElementById("sys").innerHTML = row("Claude AI", s.anthropic.set, s.anthropic.model) +
      row("Telegram akkaunt", s.userbot.connected, s.userbot.name) + row("Telegram bot", s.bot.connected, s.bot.name) +
      row("Kameralar", s.cameras_online > 0, s.cameras_online + " onlayn") + row("Tarozi", s.scale_recent, "");
  } catch (e) { /* jim */ }
}

window.api = async (url, opts = {}) => {
  const r = await fetch(url, { ...opts, headers: { Authorization: "Bearer " + TOKEN, ...(opts.body && !(opts.body instanceof FormData) ? { "Content-Type": "application/json" } : {}), ...(opts.headers || {}) } });
  if (r.status === 401) { localStorage.removeItem("agent_token"); location.reload(); throw new Error("401"); }
  if (!r.ok) { let m = r.statusText; try { m = (await r.json()).detail || m; } catch (e) {} throw new Error(m); }
  const ct = r.headers.get("content-type") || "";
  return ct.includes("json") ? r.json() : r;
};
window.esc = (s) => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
window.som = (x) => Math.round(x || 0).toLocaleString("ru-RU").replace(/,/g, " ") + " so'm";
window.mln = (x) => (x / 1e6).toLocaleString("ru-RU", { maximumFractionDigits: 1 }) + " mln";
window.tn = (kg) => kg == null ? "—" : (kg / 1000).toFixed(3) + " t";
window.dt = (s) => s ? new Date(s).toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }) : "—";
window.hm = (s) => s ? new Date(s).toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" }) : "—";
window.table = (rows, cols, emptyText) => {
  if (!rows || !rows.length) return `<div class="empty">${emptyText || "Ma'lumot yo'q"}</div>`;
  return "<table><tr>" + cols.map(c => `<th class="${c[2] || ""}">${c[0]}</th>`).join("") + "</tr>" +
    rows.map(r => "<tr>" + cols.map(c => `<td class="${c[2] || ""}">${c[1](r)}</td>`).join("") + "</tr>").join("") + "</table>";
};
window.ROLE = {
  nazoratchi: { name: "Nazoratchi", code: "NZ", color: "#3d8bfd" }, buxgalter: { name: "Buxgalter", code: "BX", color: "#3fb67a" },
  kuzatuvchi: { name: "Kuzatuvchi", code: "KZ", color: "#e0883a" }, omborchi: { name: "Omborchi", code: "OM", color: "#d6b23a" },
  tahlilchi: { name: "Tahlilchi", code: "TH", color: "#a371f7" },
};
