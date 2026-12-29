import { expect, type Page } from "@playwright/test";

export const handlers = {
  dana: { email: "dana.whitfield@undercover.example", name: "Dana Whitfield" },
  marcus: {
    email: "marcus.oyelaran@undercover.example",
    name: "Marcus Oyelaran",
  },
} as const;

// The password the Auth stand-in (e2e/outside-standin.mjs) accepts
const PASSWORD = "e2e-password";

export async function signIn(page: Page, who: keyof typeof handlers = "dana") {
  await page.goto("/");
  await page.getByLabel("Email address").fill(handlers[who].email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(
    page.getByRole("banner").getByText(handlers[who].name),
  ).toBeVisible();
}
