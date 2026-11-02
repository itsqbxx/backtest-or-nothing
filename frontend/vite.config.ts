import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// While the screens move from backtester/web (plain JS), the new frontend is served at
// /beta/ next to the old one; the last step of the move serves it at / instead.
export default defineConfig({
  base: "/beta/",
  plugins: [react()],
  build: {
    // Inside the Python package, so FastAPI serves it and the Docker image installs it.
    outDir: "../backtester/web_beta",
    emptyOutDir: true,
  },
  server: {
    // `npm run dev` next to `python -m backtester serve`.
    proxy: { "/api": "http://127.0.0.1:8000" },
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test/setup.ts"],
  },
});
