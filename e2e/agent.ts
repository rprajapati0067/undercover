import type { APIRequestContext } from "@playwright/test";

import { handlers } from "./signin";

// The API key the test backend is given in playwright.config.ts
export const AGENT_KEY = "e2e-agent-key-0123456789abcdef0123456789abcdef";

// The headers of a request from the agent's side
export const agent = { "X-API-Key": AGENT_KEY };

// The headers of a request from Dana, signed in through the Auth stand-in
export async function asDana(
  request: APIRequestContext,
): Promise<Record<string, string>> {
  const response = await request.post(
    "http://127.0.0.1:8004/auth/v1/token?grant_type=password",
    { data: { email: handlers.dana.email, password: "e2e-password" } },
  );
  const { access_token } = (await response.json()) as { access_token: string };
  return { Authorization: `Bearer ${access_token}` };
}
