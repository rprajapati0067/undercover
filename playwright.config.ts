import { defineConfig } from "@playwright/test";

const backend = "http://127.0.0.1:8001";
const auth = "http://127.0.0.1:8004";

export default defineConfig({
  testDir: "e2e",
  outputDir: "e2e/test-results",
  reporter: "list",
  workers: 1,
  use: { baseURL: "http://localhost:5174" },
  webServer: [
    {
      command: "node e2e/agent-standin.mjs",
      url: "http://127.0.0.1:8003/api/health",
      reuseExistingServer: false,
    },
    {
      command: "node e2e/auth-standin.mjs",
      url: `${auth}/health`,
      reuseExistingServer: false,
    },
    {
      command:
        "uv run -m backend.seed && uv run -m uvicorn backend.main:app --port 8001",
      url: `${backend}/api/health`,
      env: {
        UNDERCOVER_DB: "e2e/test.db",
        UNDERCOVER_AGENT: "http://127.0.0.1:8003",
        VITE_SUPABASE_URL: auth,
      },
      reuseExistingServer: false,
    },
    {
      command: "npx vite dashboard --port 5174 --strictPort",
      url: "http://localhost:5174",
      env: {
        UNDERCOVER_BACKEND: backend,
        UNDERCOVER_TEST: "1",
        VITE_SUPABASE_URL: auth,
        VITE_SUPABASE_PUBLISHABLE_KEY: "sb_publishable_e2e",
      },
      reuseExistingServer: false,
    },
  ],
});
