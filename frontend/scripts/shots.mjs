// Sahifalarni login qilib skrinshot qilish (tekshiruv uchun): node scripts/shots.mjs <outdir> [baseUrl]
import { chromium } from "playwright-core";
const out = process.argv[2] || "shots";
const base = process.argv[3] || "http://localhost:8080";
const user = process.env.SHOT_USER || "boshliq", pass = process.env.SHOT_PASS;
const browser = await chromium.launch({ executablePath: "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" });
const page = await browser.newPage({ viewport: { width: 1500, height: 950 } });
const errors = [];
page.on("pageerror", (e) => errors.push(String(e)));
page.on("console", (m) => m.type() === "error" && errors.push(m.text()));
await page.goto(base + "/");
await page.screenshot({ path: `${out}/login.png` });
await page.fill('input[autocomplete="username"]', user);
await page.fill('input[type="password"]', pass);
await page.click("button.pri");
await page.waitForSelector(".kpis .kpi");
for (const lang of ["uz", "ru"]) {
  await page.selectOption('aside select', lang);
  for (const [name, path] of [["bugun", "/"], ["agentlar", "/agentlar"], ["savdo", "/savdo"]]) {
    await page.goto(base + path);
    await page.waitForTimeout(1500);
    await page.screenshot({ path: `${out}/${lang}_${name}.png` });
  }
}
console.log(JSON.stringify({ errors }));
await browser.close();
