import { agent, recordDecision } from "./agent";
import {
  expect,
  type APIRequestContext,
  type Page,
  test,
} from "@playwright/test";
import { signIn } from "./signin";

const standIn = "http://127.0.0.1:8005";

test.beforeEach(async ({ page }) => {
  await signIn(page);
});

// A claim the agent approved over the limit, waiting for a sign-off
async function hold(request: APIRequestContext, claimId: string) {
  await request.post(`/api/claims/${claimId}/start`, {
    headers: agent,
    data: { run_id: null, thread_id: `${claimId}-e2e` },
  });
  await recordDecision(request, claimId, "approve", 1500);
}

async function ask(page: Page, question: string) {
  const copilot = page.getByRole("complementary", { name: "Copilot" });
  await copilot.getByRole("button", { name: "New conversation" }).click();
  const box = copilot.getByRole("textbox", { name: "Ask the Copilot" });
  await box.fill(question);
  await box.press("Enter");
  return copilot;
}

test("the Copilot's turn shows its cards, and a sign-off pays the claim", async ({
  page,
  request,
}) => {
  await hold(request, "CLM-1010");
  const copilot = await ask(page, "Sign off CLM-1010");
  const steps = copilot.getByRole("list", { name: "Steps" });
  await expect(steps.getByText("get_claim")).toBeVisible();
  await expect(steps.getByText("start_dispatch")).toBeVisible();
  const refused = steps.getByRole("listitem").filter({ hasText: "send_back" });
  await expect(refused.getByText("Refused")).toBeVisible();
  const card = copilot.getByRole("region", { name: "Confirm the sign-off" });
  await expect(card.getByText("$1,500.00")).toBeVisible();
  await expect(
    copilot.getByRole("textbox", { name: "Ask the Copilot" }),
  ).toHaveAttribute("placeholder", "Answer the confirmation first");
  await card.getByRole("button", { name: "Sign off and pay" }).click();
  const table = copilot.getByRole("table");
  await expect(table.getByText("$1,500.00")).toBeVisible();
  await expect(table.getByText("HND-01")).toBeVisible();
  await expect(copilot.getByText("4 model calls · $0.0042")).toBeVisible();
  await table.getByRole("link", { name: "CLM-1010" }).click();
  await expect(page.getByText(/Signed off by Dana Whitfield on/)).toBeVisible();
  await expect(page.getByText(/^Paid on /)).toBeVisible();
  const payloads = (await (
    await request.get(`${standIn}/api/payloads`)
  ).json()) as { operation: string; keyed: boolean }[];
  expect(payloads.map((p) => p.operation)).toEqual(
    expect.arrayContaining(["turn", "answer"]),
  );
  expect(payloads.some((p) => p.keyed)).toBe(false); // never the agent's key
});

test("a conversation is listed and reopened after a reload, and a Cancel pays nothing", async ({
  page,
  request,
}) => {
  await hold(request, "CLM-1011");
  const copilot = await ask(page, "Sign off CLM-1011");
  const card = copilot.getByRole("region", { name: "Confirm the sign-off" });
  await expect(card).toBeVisible();
  await page.reload();
  await expect(card).toBeVisible(); // still waiting after a reload
  await copilot.getByText("Earlier conversations").click();
  await expect(
    copilot.getByRole("button", { name: "Sign off CLM-1011" }),
  ).toBeVisible();
  await card.getByRole("button", { name: "Cancel" }).click();
  await expect(
    copilot.getByText(
      "I haven't signed off CLM-1011. What would you like instead?",
    ),
  ).toBeVisible();
  const claim = await request.get("/api/claims/CLM-1011", { headers: agent });
  expect(await claim.json()).toMatchObject({
    status: "awaiting_signoff",
    paid: false,
  });
});
