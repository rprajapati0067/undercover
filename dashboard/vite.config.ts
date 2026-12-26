import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig(({ command }) => ({
  plugins: [react()],
  // .env at the repo root for npm run dev and npm run build, which without one
  // takes the VITE_ values from the environment; the tests set their own values
  envDir:
    command === "build" || (!process.env.VITEST && !process.env.UNDERCOVER_TEST)
      ? ".."
      : ".",
  server: {
    proxy: {
      "/api": process.env.UNDERCOVER_BACKEND ?? "http://127.0.0.1:8000",
    },
  },
  test: {
    environment: "jsdom",
    env: {
      VITE_SUPABASE_URL: "http://auth.test",
      VITE_SUPABASE_PUBLISHABLE_KEY: "sb_publishable_test",
    },
    coverage: {
      include: ["src/**"],
      exclude: ["src/main.tsx"],
      thresholds: { statements: 80 },
    },
  },
}));
