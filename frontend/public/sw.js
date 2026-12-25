// Chorkesar AI service worker: ilova o'rnatilishi uchun. Ma'lumotlar keshlanmaydi (doim yangi),
// faqat internet yo'q bo'lsa oddiy "ulanish yo'q" sahifasi ko'rsatiladi.
const OFFLINE = "<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>" +
  "<body style='font:16px system-ui;display:grid;place-items:center;height:100vh;margin:0;background:#f4f5f7;color:#222'>" +
  "<div style='text-align:center'><b style='color:#e30613;font-size:20px'>Chorkesar AI</b><p>Internet aloqasi yo'q.<br>Ulanish tiklangach sahifani yangilang.</p></div>";
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));
self.addEventListener("fetch", (e) => {
  if (e.request.mode !== "navigate") return;
  e.respondWith(fetch(e.request).catch(() => new Response(OFFLINE, { headers: { "Content-Type": "text/html; charset=utf-8" } })));
});
