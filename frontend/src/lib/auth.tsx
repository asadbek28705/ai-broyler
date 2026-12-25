import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { api, patch, post, setUnauthorizedHandler } from "./api";
import { useI18n, type Lang } from "../i18n";

export type Me = { id: number; username: string; full_name: string; role: "boss" | "admin" | "accountant" | "viewer"; lang: Lang };
type Ctx = {
  me: Me | null;
  loading: boolean;
  login: (u: string, p: string) => Promise<void>;
  logout: () => Promise<void>;
  changeLang: (l: Lang) => Promise<void>;
};
const AuthCtx = createContext<Ctx | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [loading, setLoading] = useState(true);
  const { setLang } = useI18n();

  useEffect(() => {
    setUnauthorizedHandler(() => setMe(null));
    api<Me>("/api/auth/me")
      .then((m) => {
        setMe(m);
        setLang(m.lang);
      })
      .catch(() => setMe(null))
      .finally(() => setLoading(false));
  }, [setLang]);

  const login = useCallback(
    async (username: string, password: string) => {
      const m = await post<Me>("/api/auth/login", { username, password });
      setMe(m);
      setLang(m.lang);
    },
    [setLang],
  );
  const logout = useCallback(async () => {
    await post("/api/auth/logout", {});
    setMe(null);
  }, []);
  const changeLang = useCallback(
    async (l: Lang) => {
      setLang(l);
      if (me) await patch("/api/auth/me", { lang: l });
    },
    [me, setLang],
  );
  return <AuthCtx.Provider value={{ me, loading, login, logout, changeLang }}>{children}</AuthCtx.Provider>;
}

export function useAuth(): Ctx {
  const c = useContext(AuthCtx);
  if (!c) throw new Error("AuthProvider yo'q");
  return c;
}
