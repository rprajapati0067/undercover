import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { type Evaluation, when } from "./api";
import { App } from "./App";
import { dana, signInForTest } from "./testAuth";

vi.mock("./supabase", async () => ({
  supabase: (await import("./testAuth")).fakeSupabase,
}));

const measures = {
  decision_accuracy: 0.5,
  accuracy: 0.5,
  cost_of_mistakes: 1500,
  straight_through: 1,
  cost_per_claim: 0.012,
  seconds_per_claim: 40,
  grade: 1.5,
  seconds: 95,
  judge_cost: 0.0002,
};

const evaluationRun = {
  run_id: 7,
  kind: "evaluation",
  concurrency: 25,
  status: "finished",
  set_name: "held_out",
  tiny: true,
  model: "openai/gpt-6-luna",
  reasoning_effort: "low",
  started_at: "2026-12-24T10:00:00+00:00",
  finished_at: "2026-12-24T10:01:35+00:00",
  stop_reason: null,
} as const;

const evaluation: Evaluation = {
  ...evaluationRun,
  measures,
  claims: [
    {
      claim_id: "CLM-1101-E7",
      copy_of: "CLM-1101",
      status: "decided",
      decision: "approve",
      payout: 420,
      reason: "Covered.",
      handler_decision: "approve",
      handler_payout: 420,
      right: true,
      mistake_cost: 0,
      cost: 0.01,
      seconds: 30,
      grade: 2.6,
      letter: "A",
      same_grounds: 0.9,
      same_section: 0.7,
      judge_cost: 0.0001,
    },
    {
      claim_id: "CLM-1102-E7",
      copy_of: "CLM-1102",
      status: "decided",
      decision: "decline",
      payout: 0,
      reason: "Not covered.",
      handler_decision: "approve",
      handler_payout: 800,
      right: false,
      mistake_cost: 1500,
      cost: 0.014,
      seconds: 50,
      grade: null,
      letter: null,
      same_grounds: null,
      same_section: null,
      judge_cost: 0,
    },
  ],
};

let posted: { path: string; body: unknown }[];
const responses: Record<string, unknown> = {
  "/api/evaluations": [{ ...evaluationRun, claims: 2, measures }],
  "/api/evaluations/7": evaluation,
  "/api/me": dana,
};
const fetchMock = vi.fn((path: string, init?: RequestInit) => {
  if (init?.method === "POST") {
    posted.push({ path, body: JSON.parse(init.body as string) });
    return Promise.resolve(new Response("{}", { status: 202 }));
  }
  if (!(path in responses))
    return Promise.resolve(new Response("{}", { status: 404 }));
  return Promise.resolve(new Response(JSON.stringify(responses[path])));
});

beforeEach(() => {
  posted = [];
  signInForTest();
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  cleanup();
  fetchMock.mockClear();
  vi.unstubAllGlobals();
  window.location.hash = "";
});

it("starts an evaluation of a set, whole or tiny, with N claim agents", async () => {
  window.location.hash = "#/scoreboard";
  render(<App />);
  fireEvent.change(await screen.findByLabelText("Set"), {
    target: { value: "held_out" },
  });
  fireEvent.click(screen.getByLabelText("Only the five tiny claims"));
  fireEvent.change(screen.getByLabelText("Claim agents at once"), {
    target: { value: "5" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Start evaluation" }));
  expect(await screen.findByText("Started.")).toBeDefined();
  expect(posted).toEqual([
    {
      path: "/api/evaluations",
      body: { concurrency: 5, set_name: "held_out", tiny: true },
    },
  ]);
});

it("lists the evaluations with their measures", async () => {
  window.location.hash = "#/scoreboard";
  render(<App />);
  const table = await screen.findByRole("table", { name: "Evaluations" });
  const cells = (await within(table).findAllByRole("cell")).map(
    (cell) => cell.textContent,
  );
  expect(cells).toEqual([
    `Evaluation 7${when(evaluationRun.started_at)}Held-out set, tiny · 2 claims25 claim agents at onceopenai/gpt-6-luna low`,
    "Finished",
    "50%",
    "50%",
    "1.50 of 3",
    "$1,500.00",
    "100%",
    "$0.012",
    "40s",
    "1m 35s",
  ]);
});

it("shows an evaluation's claims with the misses marked", async () => {
  window.location.hash = "#/scoreboard/7";
  render(<App />);
  const table = await screen.findByRole("table", {
    name: "Claims in this evaluation",
  });
  const rows = within(table)
    .getAllByRole("row")
    .slice(1)
    .map((row) =>
      within(row)
        .getAllByRole("cell")
        .map((cell) => cell.textContent),
    );
  expect(rows[1]).toEqual([
    "CLM-1102",
    "Approved $800.00",
    "Declined",
    "Miss",
    "Not graded",
    "-",
    "-",
    "$1,500.00",
    "Decided",
    "$0.014",
    "50s",
  ]);
  expect(
    within(table).getByRole("link", { name: "CLM-1102" }).getAttribute("href"),
  ).toBe("#/claims/CLM-1102-E7");
  expect(screen.getByText("Right").className).toContain("right");
  expect(screen.getByText("Miss").className).toContain("miss");
  expect(screen.getByLabelText("Measures").textContent).toContain("1m 35s");
  expect(screen.getByLabelText("Measures").textContent).toContain("1.50 of 3");
  expect(within(table).getAllByRole("row")[1].textContent).toContain(
    "A (2.6)YesYes",
  );
});

it("shows an unknown evaluation", async () => {
  window.location.hash = "#/scoreboard/99";
  render(<App />);
  expect(
    await screen.findByText(/no evaluation 99, or the backend/),
  ).toBeDefined();
});

it("marks the scoreboard in the navigation", async () => {
  window.location.hash = "#/scoreboard/7";
  render(<App />);
  await screen.findByText("Evaluation 7");
  const nav = screen.getByRole("navigation", { name: "Main" });
  expect(
    within(nav)
      .getByRole("link", { name: "Scoreboard" })
      .getAttribute("aria-current"),
  ).toBe("page");
});

it("makes a running evaluation stand out", async () => {
  const before = responses["/api/evaluations"];
  responses["/api/evaluations"] = [
    { ...evaluationRun, status: "running", claims: 2, measures },
  ];
  window.location.hash = "#/scoreboard";
  render(<App />);
  const running = await screen.findByText("Running");
  expect(running.className).toContain("run-running");
  expect(running.querySelector(".pulse")).not.toBeNull();
  responses["/api/evaluations"] = before;
});
