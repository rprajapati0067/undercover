import { expect, test } from "@playwright/test";

const standIn = "http://127.0.0.1:8003";

test("a sign-off on the dashboard reaches the agent's service", async ({
  page,
  request,
}) => {
  const run = await request.post("/api/runs", { data: { cap: 0 } });
  const { run_id } = (await run.json()) as { run_id: number };
  await request.post("/api/claims/CLM-1003/start", {
    data: { run_id, thread_id: "CLM-1003-e2e" },
  });
  await request.post("/api/claims/CLM-1003/decision", {
    data: {
      decision: "approve",
      payout: 1500,
      reason: "Covered.",
      section: "6. Emergency Medical",
    },
  });
  await page.goto("/#/claims/CLM-1003");
  await expect(page.getByText("Waiting for sign-off")).toBeVisible();
  await page.getByRole("combobox").selectOption({ label: "Dana Whitfield" });
  await page.getByRole("button", { name: "Sign off payment" }).click();
  await expect(page.getByText(/Signed off by Dana Whitfield on/)).toBeVisible();
  await expect(page.getByText("In progress")).toBeVisible();
  await expect(page.getByText("Not paid yet")).toBeVisible();
  await expect
    .poll(async () => {
      const resumed = await request.get(`${standIn}/api/resumed`);
      return (await resumed.json()) as string[];
    })
    .toEqual(["CLM-1003"]);
});
