import { agent, recordDecision } from "./agent";
import { expect, test } from "@playwright/test";
import { signIn } from "./signin";

const standIn = "http://127.0.0.1:8003";

test.beforeEach(async ({ page }) => {
  await signIn(page);
});

test("starting a dispatch reaches the agent with N", async ({
  page,
  request,
}) => {
  await page.goto("/");
  await page.getByLabel("Claim agents at once").fill("7");
  await page.getByRole("button", { name: "Start dispatch" }).click();
  await expect(page.getByRole("status")).toHaveText("Started.");
  const started = (await (
    await request.get(`${standIn}/api/started`)
  ).json()) as { operation: string; run_id: number }[];
  const asked = started.at(-1);
  expect(asked?.operation).toBe("work_run");
  const run = await request.get(`/api/runs/${String(asked?.run_id)}`, {
    headers: agent,
  });
  expect(await run.json()).toMatchObject({ kind: "dispatch", concurrency: 7 });
});

test("a dispatch played out through the API shows in the run panel", async ({
  page,
  request,
}) => {
  const run = await request.post("/api/runs", {
    headers: agent,
    data: {
      kind: "dispatch",
      concurrency: 3,
      set_name: null,
      tiny: false,
      version: null,
      round_id: null,
    },
  });
  const { run_id } = (await run.json()) as { run_id: number };
  const taken = (await (
    await request.post(`/api/runs/${String(run_id)}/work`, { headers: agent })
  ).json()) as string[];
  const [first, second] = taken;
  for (const claimId of [first, second]) {
    await request.post(`/api/claims/${claimId}/start`, {
      headers: agent,
      data: { run_id, thread_id: `${claimId}-e2e` },
    });
  }
  await recordDecision(request, first, "decline", 0);
  await page.goto("/");
  const table = page.getByRole("table", { name: "Claims in this dispatch" });
  await expect(table.locator("tbody tr")).toHaveCount(26);
  await expect(page.getByText(/1 of 26 finished/)).toBeVisible();
  await recordDecision(request, second, "refer", 0);
  await expect(page.getByText(/2 of 26 finished/)).toBeVisible();
  await request.post(`/api/runs/${String(run_id)}/finish`, { headers: agent });
  const summary = page.getByLabel("Dispatch summary");
  await expect(summary).toContainText("0 approved, 1 declined and 1 referred.");
  await expect(summary).toContainText("Still in progress:");
});
