import { agent, recordDecision } from "./agent";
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
  await request.post("/api/claims/CLM-1003/steps", {
    headers: agent,
    data: {
      kind: "lookup",
      text: "read_section: Claims manual section 14: Records",
      source: {
        looked_up: "Claims manual section 14: Records",
        files: [
          {
            file: "claims_manual.md",
            system: "Claims operations handbook",
            owner: "Claims operations",
            reviewed: "2026-09-01",
          },
        ],
      },
    },
  });
  await recordDecision(request, "CLM-1003", "approve", 1500);
  await page.goto("/#/claims/CLM-1003");
  await expect(page.getByText("Waiting for sign-off")).toBeVisible();
  await expect(
    page.getByText(/Decided by UnderCover Agent, version 1 on .* under the/),
  ).toBeVisible();
  await expect(page.getByRole("table", { name: "Calculation" })).toBeVisible();
  await expect(
    page
      .getByRole("list", { name: "Looked up in claims_manual.md" })
      .getByText("Claims manual section 14: Records"),
  ).toBeVisible();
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
    .toContain("CLM-1003");
});

test("a handler who can't sign off over the limit is told why", async ({
  page,
  request,
}) => {
  await request.post("/api/claims/CLM-1004/start", {
    headers: agent,
    data: { run_id: null, thread_id: "CLM-1004-e2e" },
  });
  await recordDecision(request, "CLM-1004", "approve", 1200);
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
  await signIn(page, "marcus");
  await page.goto("/#/claims/CLM-1004");
  await expect(page.getByText(/You can't sign it off/)).toBeVisible();
  await expect(
    page.getByRole("button", { name: /Sign off payment/ }),
  ).toHaveCount(0);
});

test("a senior handler sends a decision back with a note", async ({
  page,
  request,
}) => {
  await request.post("/api/claims/CLM-1007/start", {
    headers: agent,
    data: { run_id: null, thread_id: "CLM-1007-e2e" },
  });
  await recordDecision(request, "CLM-1007", "approve", 1300);
  await page.goto("/#/claims/CLM-1007");
  const note = "Check what the hotel refunded.";
  await page
    .getByRole("textbox", { name: /send it back to the agent/ })
    .fill(note);
  await page.getByRole("button", { name: "Send back" }).click();
  const sentBack = page.getByRole("list", { name: "Sent back" });
  await expect(sentBack.getByText(note)).toBeVisible();
  await expect(sentBack.getByText("$1,300.00")).toBeVisible();
  await expect(page.getByText("No decision yet.")).toBeVisible();
  await expect(
    page
      .getByRole("list", { name: "Steps" })
      .getByText(`Sent back by Dana Whitfield: ${note}`),
  ).toBeVisible();
  await expect
    .poll(async () => {
      const resumed = await request.get(`${standIn}/api/resumed`);
      return (await resumed.json()) as string[];
    })
    .toContain("CLM-1007");
});
