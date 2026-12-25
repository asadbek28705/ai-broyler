import { lazy, Suspense } from "react";
import { Layout } from "../components/Layout";
import { useI18n } from "../i18n";

const Office3D = lazy(() => import("../office3d/Office3D"));

/** Kompaniyaning 3D ofisi: bo'limlar xonalari, xodimlar, yig'ilishlar zali va AI markazi. */
export default function Office() {
  const { lang } = useI18n();
  return (
    <Layout title={lang === "ru" ? "3D офис" : "3D ofis"}
      sub={lang === "ru" ? "Отделы, сотрудники и агенты — нажмите на комнату или человека" : "Bo'limlar, xodimlar va agentlar — xona yoki odam ustiga bosing"}>
      <Suspense fallback={<div className="empty">…</div>}>
        <Office3D />
      </Suspense>
    </Layout>
  );
}
