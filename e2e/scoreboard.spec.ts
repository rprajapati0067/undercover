import { agent, asDana, recordDecision } from "./agent";
import { expect, test } from "@playwright/test";
import { signIn } from "./signin";

const standIn = "http://127.0.0.1:8003";

test.beforeEach(async ({ page }) => {
  await signIn(page);
});

test("starting an evaluation reaches the agent", async ({ page, request }) => {
  await page.goto("/#/scoreboard");
  await page.getByLabel("Set").selectOption({ label: "Held-out set" });
  await page.getByLabel("Only the five tiny claims").check();
  await page.getByLabel("Claim agents at once").fill("5");
  await page.getByRole("button", { name: "Start evaluation" }).click();
  await expect(page.getByRole("status")).toHaveText("Started.");
  const started = (await (
    await request.get(`${standIn}/api/started`)
  ).json()) as { operation: string; run_id: number }[];
  const asked = started.at(-1);
  expect(asked?.operation).toBe("work_run");
  const run = await request.get(`/api/runs/${String(asked?.run_id)}`, {
    headers: agent,
  });
  expect(await run.json()).toMatchObject({
    kind: "evaluation",
    concurrency: 5,
    set_name: "held_out",
    tiny: true,
  });
});

test("the scoreboard shows an evaluation played out through the API", async ({
  page,
  request,
}) => {
  const dana = await asDana(request);
  const queue: unknown = await (
    await request.get("/api/claims", { headers: dana })
  ).json();
  const run = await request.post("/api/runs", {
    headers: agent,
    data: {
      kind: "evaluation",
      concurrency: 25,
      set_name: "evaluation",
      tiny: true,
      version: null,
      round_id: null,
    },
  });
  const { run_id } = (await run.json()) as { run_id: number };
  const copies = (await (
    await request.post(`/api/runs/${String(run_id)}/work`, { headers: agent })
  ).json()) as string[];
  for (const copyId of copies) {
    await request.post(`/api/claims/${copyId}/start`, {
      headers: agent,
      data: { run_id, thread_id: `${copyId}-e2e` },
    });
    await recordDecision(request, copyId, "refer", 0);
  }
  await request.post(`/api/runs/${String(run_id)}/finish`, { headers: agent });
  await page.goto("/#/scoreboard");
  const row = page
    .getByRole("table", { name: "Evaluations" })
    .getByRole("row")
    .filter({ hasText: "Evaluation set, tiny · 5 claims" });
  await expect(row).toContainText("Finished");
  await expect(row).toContainText("0%");
  await expect(row).toContainText("2.10 of 3"); // graded by the judge's stand-in
  await row.getByRole("link", { name: `Evaluation ${String(run_id)}` }).click();
  const claims = page.getByRole("table", { name: "Claims in this evaluation" });
  await expect(claims.locator("tbody tr")).toHaveCount(5);
  await expect(page.getByLabel("Measures")).toContainText("Straight through");
  await expect(claims.locator("tbody tr").first()).toContainText("B (2.1)");
  expect(
    await (await request.get("/api/claims", { headers: dana })).json(),
  ).toEqual(queue);
});
