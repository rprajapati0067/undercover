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

// One expense line for the payout tool
function expenses(amount: number) {
  return {
    benefit: "emergency_medical",
    lines: [
      {
        description: "Covered expenses",
        amount,
        quantity: 1,
        kind: "expense",
        nights: 0,
        hours: 0,
      },
    ],
    paid_by_others: 0,
  };
}

// Record a decision as the agent does. An approval first has its payout worked out:
// a calculation of the payout alone shows the plan's deductible, and a second of the
// payout plus the deductible comes to the payout, so it works on any claim.
export async function recordDecision(
  request: APIRequestContext,
  claimId: string,
  decision: "approve" | "decline" | "refer",
  payout: number,
  section = "6. Emergency Medical",
) {
  if (decision === "approve") {
    const url = `/api/claims/${claimId}/payout`;
    const first = await request.post(url, {
      headers: agent,
      data: expenses(payout),
    });
    const shown = ((await first.json()) as { payout: number }).payout;
    await request.post(url, {
      headers: agent,
      data: expenses(payout + payout - shown),
    });
  }
  return request.post(`/api/claims/${claimId}/decision`, {
    headers: agent,
    data: {
      decision,
      payout,
      reason: "Covered.",
      section,
      decided_by: "UnderCover Agent, version 1",
    },
  });
}
