import { expect, test } from "@playwright/test";
import { signIn } from "./signin";

test.beforeEach(async ({ page }) => {
  await signIn(page);
});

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

test("the instructions page shows the claim agent's instructions", async ({
  page,
}) => {
  await page.goto("/#/instructions");
  await expect(
    page.getByRole("heading", { name: "Working a claim" }),
  ).toBeVisible();
  await expect(page.getByText("Running the queue")).toHaveCount(0);
});
