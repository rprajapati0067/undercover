import { expect, test } from "@playwright/test";

test("the queue lists every claim, waiting", async ({ page }) => {
  await page.goto("/");
  const rows = page
    .getByRole("table", { name: "Claims queue" })
    .locator("tbody tr");
  await expect(rows).toHaveCount(25);
  await expect(rows.getByText("Waiting", { exact: true })).toHaveCount(25);
});

test("a claim page opens from the queue", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("link", { name: "CLM-1001" }).click();
  await expect(page.getByRole("heading", { name: /CLM-1001/ })).toBeVisible();
  await expect(page.getByText(/My flight home from Rome/)).toBeVisible();
  await expect(page.getByText("No decision yet.")).toBeVisible();
});

test("the instructions page shows both sets of instructions", async ({
  page,
}) => {
  await page.goto("/#/instructions");
  await expect(
    page.getByRole("heading", { name: "Running the queue" }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Working a claim" }),
  ).toBeVisible();
});

test("the to-do list appears and updates", async ({ page, request }) => {
  const run = await request.post("/api/runs", { data: { cap: 2 } });
  const { run_id } = (await run.json()) as { run_id: number };
  const todos = (second: string) => ({
    items: [
      { claim_id: "CLM-1001", title: "Work CLM-1001", status: "done" },
      { claim_id: "CLM-1002", title: "Work CLM-1002", status: second },
    ],
  });
  await request.put(`/api/runs/${String(run_id)}/todos`, {
    data: todos("in_progress"),
  });
  await page.goto("/");
  const list = page.getByRole("list", { name: "To-do list" });
  await expect(list.getByText("Done")).toBeVisible();
  await expect(list.getByText("In progress")).toBeVisible();
  await request.put(`/api/runs/${String(run_id)}/todos`, {
    data: todos("done"),
  });
  await expect(list.getByText("Done")).toHaveCount(2);
  await expect(page.getByText(/2 of 2 finished/)).toBeVisible();
});
