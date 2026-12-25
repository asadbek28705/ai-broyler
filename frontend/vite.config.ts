import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Ishlab chiqishda /api so'rovlari backend'ga (8080) yo'naltiriladi
export default defineConfig({
  plugins: [react()],
  server: { port: 5173, proxy: { "/api": { target: "http://127.0.0.1:8080", changeOrigin: false } } },
  build: { outDir: "dist", sourcemap: false },
});
