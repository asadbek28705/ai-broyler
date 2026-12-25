export const num = (x: number, d = 0) =>
  (x ?? 0).toLocaleString("ru-RU", { minimumFractionDigits: d, maximumFractionDigits: d }).replace(/,/g, d ? "." : " ").replace(/ /g, " ");

export const som = (x: number, unit = "so'm") => `${num(Math.round(x || 0))} ${unit}`;
export const mln = (x: number, unit = "mln") => `${(x / 1e6).toLocaleString("ru-RU", { maximumFractionDigits: 1 })} ${unit}`;
export const dt = (s?: string | null) =>
  s ? new Date(s).toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }) : "—";
export const hm = (s?: string | null) => (s ? new Date(s).toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" }) : "—");

export const ROLE_COLOR: Record<string, string> = {
  nazoratchi: "#3d8bfd", buxgalter: "#3fb67a", kuzatuvchi: "#e0883a", omborchi: "#d6b23a", tahlilchi: "#a371f7", yordamchi: "#58a6ff",
};
export const ROLE_CODE: Record<string, string> = {
  nazoratchi: "NZ", buxgalter: "BX", kuzatuvchi: "KZ", omborchi: "OM", tahlilchi: "TH", yordamchi: "YR",
};
