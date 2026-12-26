import { agent } from "./agent";
import { expect, test } from "@playwright/test";
import { signIn } from "./signin";

const standIn = "http://127.0.0.1:8003";

test.beforeEach(async ({ page }) => {
  await signIn(page);
});

test("a sign-off on the dashboard pays the claim, then tells the agent", async ({
  page,
  request,
}) => {
  await request.post("/api/claims/CLM-1003/start", {
    headers: agent,
    data: { run_id: null, thread_id: "CLM-1003-e2e" },
  });
  await request.post("/api/claims/CLM-1003/decision", {
    headers: agent,
    data: {
      decision: "approve",
      payout: 1500,
      reason: "Covered.",
      section: "6. Emergency Medical",
    },
  });
  await page.goto("/#/claims/CLM-1003");
  await expect(page.getByText("Waiting for sign-off")).toBeVisible();
  await page
    .getByRole("button", { name: "Sign off payment as Dana Whitfield" })
    .click();
  await expect(page.getByText(/Signed off by Dana Whitfield on/)).toBeVisible();
  await expect(page.getByText(/^Paid on /)).toBeVisible();
  await expect(page.getByText("Decided", { exact: true })).toBeVisible();
  await expect
    .poll(async () => {
      const resumed = await request.get(`${standIn}/api/resumed`);
      return (await resumed.json()) as string[];
    })
    .toEqual(["CLM-1003"]);
});

test("a handler who can't sign off over the limit is told why", async ({
  page,
  request,
}) => {
  await request.post("/api/claims/CLM-1004/start", {
    headers: agent,
    data: { run_id: null, thread_id: "CLM-1004-e2e" },
  });
  await request.post("/api/claims/CLM-1004/decision", {
    headers: agent,
    data: {
      decision: "approve",
      payout: 1200,
      reason: "Covered.",
      section: "6. Emergency Medical",
    },
  });
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
  await signIn(page, "marcus");
  await page.goto("/#/claims/CLM-1004");
  await expect(page.getByText(/You can't sign it off/)).toBeVisible();
  await expect(
    page.getByRole("button", { name: /Sign off payment/ }),
  ).toHaveCount(0);
});
