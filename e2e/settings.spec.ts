import { agent } from "./agent";
import { expect, test } from "@playwright/test";
import { signIn } from "./signin";

test.beforeEach(async ({ page }) => {
  await signIn(page);
});

test("Dana changes a setting after confirming it", async ({
  page,
  request,
}) => {
  await page.goto("/#/settings");
  await page.getByLabel("Spending limit for each round").fill("0.75");
  await page.getByRole("button", { name: "Save settings" }).click();
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "Save settings" })
    .click();
  await expect(page.getByText(/Saved. The new settings apply/)).toBeVisible();
  await expect(page.getByText(/Last changed by Dana Whitfield/)).toBeVisible();
  const saved = (await (
    await request.get("/api/settings", { headers: agent })
  ).json()) as {
    spending_limit: number;
    changed_by: string;
  };
  expect([saved.spending_limit, saved.changed_by]).toEqual([0.75, "HND-01"]);
});

test("the appearance switches and stays after a reload", async ({ page }) => {
  await page.goto("/#/settings");
  await page.getByLabel("Dark").check();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await page.getByLabel("Light").check();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
});
