import { useI18n } from "../i18n";
import { Layout } from "../components/Layout";

export default function Soon({ titleKey }: { titleKey: string }) {
  const { t } = useI18n();
  const name = t(titleKey);
  return (
    <Layout title={name}>
      <div className="card" style={{ padding: 32, textAlign: "center" }}>
        <h2 style={{ margin: "0 0 8px", fontSize: 15 }}>{t("soon.title")}</h2>
        <div className="mute">{t("soon.text", { name })}</div>
      </div>
    </Layout>
  );
}
