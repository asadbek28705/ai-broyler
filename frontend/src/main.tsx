import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Route, Routes } from "react-router-dom";
import "./styles.css";
import { I18nProvider } from "./i18n";
import { AuthProvider, useAuth } from "./lib/auth";
import { NAV } from "./components/Layout";
import Login from "./pages/Login";
import Today from "./pages/Today";
import Agents from "./pages/Agents";
import Soon from "./pages/Soon";
import { Department, Departments } from "./pages/Departments";
import Reports from "./pages/Reports";
import People from "./pages/People";
import Office from "./pages/Office";

function App() {
  const { me, loading } = useAuth();
  if (loading) return null;
  if (!me) return <Login />;
  return (
    <Routes>
      <Route path="/" element={<Today />} />
      <Route path="/agentlar" element={<Agents />} />
      <Route path="/bolimlar" element={<Departments />} />
      <Route path="/bolimlar/:id" element={<Department />} />
      <Route path="/hisobotlar" element={<Reports />} />
      <Route path="/xodimlar" element={<People />} />
      <Route path="/ofis" element={<Office />} />
      {NAV.filter((n) => !n.ready).map((n) => <Route key={n.to} path={n.to} element={<Soon titleKey={n.key} />} />)}
      <Route path="*" element={<Today />} />
    </Routes>
  );
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <I18nProvider>
      <AuthProvider>
        <BrowserRouter>
          <App />
        </BrowserRouter>
      </AuthProvider>
    </I18nProvider>
  </StrictMode>,
);
