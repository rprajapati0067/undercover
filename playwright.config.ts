import { defineConfig } from "@playwright/test";

import { AGENT_KEY } from "./e2e/agent";

const backend = "http://127.0.0.1:8001";
const outside = "http://127.0.0.1:8004"; // Supabase Auth and the judge

export default defineConfig({
  testDir: "e2e",
  outputDir: "e2e/test-results",
  reporter: "list",
  workers: 1,
  use: { baseURL: "http://localhost:5174" },
  webServer: [
    {
      command: "node e2e/agent-standin.mjs",
      url: "http://127.0.0.1:8003/ping",
      env: { UNDERCOVER_API_KEY: AGENT_KEY, UNDERCOVER_API: backend },
      reuseExistingServer: false,
    },
    {
      command: "node e2e/copilot-standin.mjs",
      url: "http://127.0.0.1:8005/ping",
      env: { UNDERCOVER_API: backend },
      reuseExistingServer: false,
    },
    {
      command: "node e2e/outside-standin.mjs",
      url: `${outside}/health`,
      reuseExistingServer: false,
    },
    {
      command:
        "uv run -m backend.seed && uv run -m uvicorn backend.main:app --port 8001",
      url: `${backend}/api/health`,
      env: {
        UNDERCOVER_DB: "e2e/test.db",
        UNDERCOVER_AGENT: "http://127.0.0.1:8003",
        UNDERCOVER_AGENT_RUNTIME: "",
        UNDERCOVER_COPILOT: "http://127.0.0.1:8005",
        UNDERCOVER_COPILOT_RUNTIME: "",
        VITE_SUPABASE_URL: outside,
        JUDGE_URL: outside,
        OPENROUTER_API_KEY: "e2e",
        UNDERCOVER_API_KEY: AGENT_KEY,
      },
      reuseExistingServer: false,
    },
    {
      command: "npx vite dashboard --port 5174 --strictPort",
      url: "http://localhost:5174",
      env: {
        UNDERCOVER_BACKEND: backend,
        UNDERCOVER_TEST: "1",
        VITE_SUPABASE_URL: outside,
        VITE_SUPABASE_PUBLISHABLE_KEY: "sb_publishable_e2e",
      },
      reuseExistingServer: false,
    },
  ],
});
