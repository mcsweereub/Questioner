import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// `vite build` -> dist/, the web page the Python API serves (standalone, and in Orpheus's iframe).
export default defineConfig({
  plugins: [react()],
  build: { outDir: "dist" },
  // `npm run dev`: run `uv run questioner-api --dev` (port 8773) alongside; same-origin via proxy.
  server: { proxy: { "/api": "http://127.0.0.1:8773", "/health": "http://127.0.0.1:8773" } },
});
