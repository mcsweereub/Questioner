import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// `vite build`               -> dist/         the standalone app (served by the Python API)
// `vite build --mode module` -> dist-module/  a library the hub imports (React left to the hub)
export default defineConfig(({ mode }) =>
  mode === "module"
    ? {
        plugins: [react()],
        build: {
          outDir: "dist-module",
          lib: { entry: "src/module.tsx", formats: ["es"], fileName: () => "questioner-ui.js" },
          rollupOptions: { external: ["react", "react-dom", "react/jsx-runtime"] },
          cssFileName: "questioner-ui",
        },
      }
    : {
        plugins: [react()],
        build: { outDir: "dist" },
        // `npm run dev`: run `uv run questioner-api --dev` (port 8773) alongside; same-origin via proxy.
        server: { proxy: { "/api": "http://127.0.0.1:8773", "/health": "http://127.0.0.1:8773" } },
      },
);
