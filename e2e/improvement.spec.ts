import { agent, asDana } from "./agent";
import { expect, test } from "@playwright/test";
import { signIn } from "./signin";

const standIn = "http://127.0.0.1:8003";

test.beforeEach(async ({ page }) => {
  await signIn(page);
});

test("Dana starts a round, then approves the change the improver proposed", async ({
  page,
  request,
}) => {
  await page.goto("/#/improvement");
  await page.getByRole("button", { name: "Start a round" }).click();
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "Start the round" })
    .click();
  await expect(page.getByText(/Started\. The first stage/)).toBeVisible();
  const started = (await (
    await request.get(`${standIn}/api/started`)
  ).json()) as { operation: string; round_id: number }[];
  const asked = started.at(-1);
  expect(asked?.operation).toBe("work_round");
  const round_id = asked?.round_id ?? 0;

  // The test plays the round out through the API, as the agent would
  const rounds = `/api/improver/rounds/${String(round_id)}`;
  await request.put(`${rounds}/stage`, {
    headers: agent,
    data: { stage: "first_evaluations", progress: "2 of 3" },
  });
  await expect(
    page.getByText("Evaluating the current version").first(),
  ).toBeVisible();
  await request.post(`${rounds}/proposal`, {
    headers: agent,
    data: {
      kind: "change",
      args: {
        instructions: "# Working a claim\n\nRead manual 8 before you decide.",
        model: "openai/gpt-6-luna",
        reasoning_effort: "medium",
        reason: "Most mistakes were stories that disagree with documents",
      },
    },
  });

  const proposal = page.getByRole("region", {
    name: "The improver proposes a new change",
  });
  await expect(proposal).toBeVisible();
  await expect(proposal.getByText("openai/gpt-6-luna at low")).toBeVisible();
  await proposal.getByRole("button", { name: "Approve the change" }).click();
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "Approve the change" })
    .click();
  await expect(page.getByText("Approved.")).toBeVisible();
  const reviewed = await request.get(`${standIn}/api/reviewed`);
  expect(await reviewed.json()).toContainEqual({
    operation: "carry_round_on",
    round_id,
    proposal_id: 1,
  });
  const shown = await request.get(rounds, { headers: agent });
  expect(await shown.json()).toMatchObject({
    stage: "improver_working",
    reviews: [{ decision: "approve", reason: "", handler_id: "HND-01" }],
  });
  // Stop the round, so the next spec can start work
  await request.post(`/api/rounds/${String(round_id)}/stop`, {
    headers: await asDana(request),
  });
});
