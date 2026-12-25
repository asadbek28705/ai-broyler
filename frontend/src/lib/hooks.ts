import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api";

/** Ma'lumotni yuklaydi va har `everyMs` da yangilaydi. */
export function usePoll<T>(url: string | null, everyMs = 20000) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const reload = useCallback(async () => {
    if (!url) return;
    try {
      setData(await api<T>(url));
      setError(null);
    } catch (e) {
      setError((e as Error).message);
    }
  }, [url]);
  useEffect(() => {
    reload();
    const id = setInterval(reload, everyMs);
    return () => clearInterval(id);
  }, [reload, everyMs]);
  return { data, error, reload };
}

export type StreamEvent = { type: "activity" | "escalation" | "camera"; data: Record<string, unknown> };

/** Jonli oqim (SSE). Uzilsa brauzer o'zi qayta ulanadi. */
export function useStream(onEvent: (e: StreamEvent) => void) {
  const [online, setOnline] = useState(false);
  const cb = useRef(onEvent);
  cb.current = onEvent;
  useEffect(() => {
    const es = new EventSource("/api/stream", { withCredentials: true });
    es.onopen = () => setOnline(true);
    es.onerror = () => setOnline(false);
    for (const type of ["activity", "escalation", "camera"] as const)
      es.addEventListener(type, (m) => cb.current({ type, data: JSON.parse((m as MessageEvent).data) }));
    return () => es.close();
  }, []);
  return online;
}
