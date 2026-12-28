import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { Improvement, Round } from "./api";
import { App } from "./App";
import { dana, marcus, signInForTest } from "./testAuth";

vi.mock("./supabase", async () => ({
  supabase: (await import("./testAuth")).fakeSupabase,
}));

const scores = (accuracy: number, grade: number) => ({
  runs: 2,
  accuracy,
  grade,
  cost_per_claim: 0.01,
  seconds_per_claim: 60,
});

const round: Round = {
  round_id: 3,
  status: "open",
  stage: "first_evaluations",
  progress: "2 of 3",
  recipe_version: 1,
  version_tried: null,
  reason: null,
  before: null,
  after: null,
  kept: null,
  why: null,
  proposal: null,
  reviews: [],
  started_by: "HND-01",
  started_at: "2026-12-26T10:00:00+00:00",
  finished_at: null,
  stop_reason: null,
  cost: 0.12,
  spending_limit: 0.5,
};

const change = {
  kind: "change" as const,
  args: {
    instructions: "Read manual 8 first.",
    model: "openai/gpt-6-luna",
    reasoning_effort: "medium",
    reason: "Most mistakes were stories that disagree with documents",
  },
  diff: [{ kind: "added" as const, text: "Read manual 8 first." }],
  model_before: "openai/gpt-6-luna",
  reasoning_effort_before: "low",
};

const finished: Round = {
  ...round,
  status: "finished",
  stage: "finished",
  progress: null,
  version_tried: 2,
  reason: "Most mistakes were stories that disagree with documents",
  before: scores(0.7, 1.8),
  after: scores(0.82, 1.9),
  kept: true,
  why: "accuracy improved by more than the noise",
  cost: 0.41,
  finished_at: "2026-12-26T11:00:00+00:00",
};

const recipe = {
  version: 1,
  recipe: "1. Call read_results.",
  reason: "The lab's first recipe",
  proposed_by: "seed",
  approved_by: null,
  approved_at: null,
  created_at: "2026-12-26T09:00:00+00:00",
  diff: [{ kind: "added" as const, text: "1. Call read_results." }],
};

const improvement = (changes: Partial<Improvement>): Improvement => ({
  round: null,
  rounds: [],
  chart: [],
  recipes: [recipe],
  current_version: 1,
  can_run: true,
  ...changes,
});

let responses: Record<string, unknown>;
let sent: { path: string; body: unknown }[];
const fetchMock = vi.fn((path: string, init?: RequestInit) => {
  if (init?.method === "POST") {
    sent.push({ path, body: JSON.parse(init.body as string) });
    return Promise.resolve(new Response("{}", { status: 202 }));
  }
  if (!(path in responses))
    return Promise.resolve(new Response("{}", { status: 404 }));
  return Promise.resolve(new Response(JSON.stringify(responses[path])));
});

beforeEach(() => {
  sent = [];
  responses = {
    "/api/me": dana,
    "/api/improvement": improvement({}),
    "/api/handlers": [{ handler_id: "HND-01", name: "Dana Whitfield" }],
  };
  signInForTest();
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  cleanup();
  fetchMock.mockClear();
  vi.unstubAllGlobals();
  window.location.hash = "";
});

const open = async () => {
  window.location.hash = "#/improvement";
  render(<App />);
  await screen.findByRole("link", { current: "page", name: "Improvement" });
};

it("with no round yet, starts one after confirming", async () => {
  await open();
  expect(await screen.findByText(/No rounds yet/)).toBeDefined();
  expect(screen.getByText(/The chart fills in/)).toBeDefined();
  expect(
    screen.getByRole("heading", { name: "The improver's recipe" }),
  ).toBeDefined();
  fireEvent.click(screen.getByRole("button", { name: "Start a round" }));
  const dialog = screen.getByRole("dialog", {
    name: "Start a round of improvement?",
  });
  expect(sent).toEqual([]);
  fireEvent.click(
    within(dialog).getByRole("button", { name: "Start the round" }),
  );
  await vi.waitFor(() => {
    expect(sent).toEqual([{ path: "/api/rounds", body: {} }]);
  });
  expect(await screen.findByText(/Started\. The first stage/)).toBeDefined();
});

it("shows the first evaluations as they happen, and stops the round", async () => {
  responses["/api/improvement"] = improvement({ round, rounds: [round] });
  await open();
  const shown = await screen.findByRole("region", { name: "Round 3" });
  expect(
    within(shown).getByText("Evaluating the current version"),
  ).toBeDefined();
  expect(within(shown).getByText(/, 2 of 3/)).toBeDefined();
  expect(within(shown).getByText("$0.12 of $0.50")).toBeDefined();
  fireEvent.click(screen.getByRole("button", { name: "Stop round 3" }));
  fireEvent.click(
    within(screen.getByRole("dialog")).getByRole("button", {
      name: "Stop the round",
    }),
  );
  await vi.waitFor(() => {
    expect(sent).toEqual([{ path: "/api/rounds/3/stop", body: {} }]);
  });
});

const waiting: Round = {
  ...round,
  stage: "change_waiting",
  progress: null,
  proposal: change,
};

it("shows a waiting change with its diff and model, and approves it", async () => {
  responses["/api/improvement"] = improvement({
    round: waiting,
    rounds: [waiting],
  });
  await open();
  expect(
    await screen.findByRole("heading", {
      name: "The improver proposes a new change",
    }),
  ).toBeDefined();
  expect(screen.getByText("openai/gpt-6-luna at low")).toBeDefined();
  expect(screen.getByText("openai/gpt-6-luna at medium")).toBeDefined();
  const proposal = screen.getByRole("region", {
    name: "The improver proposes a new change",
  });
  expect(within(proposal).getByTitle("Added").textContent).toContain(
    "Read manual 8 first.",
  );
  fireEvent.click(screen.getByRole("button", { name: "Approve the change" }));
  const dialog = screen.getByRole("dialog", { name: "Approve the change?" });
  fireEvent.click(
    within(dialog).getByRole("button", { name: "Approve the change" }),
  );
  await vi.waitFor(() => {
    expect(sent).toEqual([
      {
        path: "/api/rounds/3/review",
        body: { decision: "approve", reason: "" },
      },
    ]);
  });
});

it("rejects a waiting change only with a reason", async () => {
  responses["/api/improvement"] = improvement({
    round: waiting,
    rounds: [waiting],
  });
  await open();
  const reject = await screen.findByRole("button", {
    name: "Reject the change",
  });
  expect((reject as HTMLButtonElement).disabled).toBe(true);
  fireEvent.change(screen.getByLabelText(/Reason, for the improver/), {
    target: { value: "Name no claim" },
  });
  fireEvent.click(reject);
  await vi.waitFor(() => {
    expect(sent).toEqual([
      {
        path: "/api/rounds/3/review",
        body: { decision: "reject", reason: "Name no claim" },
      },
    ]);
  });
});

it("shows a finished round's scores, verdict and cost, and the chart", async () => {
  responses["/api/improvement"] = improvement({
    round: finished,
    rounds: [finished],
    chart: [
      { version: 1, accuracy: 0.7, grade: 1.8, kept: true },
      { version: 2, accuracy: 0.82, grade: 1.9, kept: true },
    ],
    current_version: 2,
  });
  await open();
  const table = await screen.findByRole("table", { name: "Rounds" });
  const row = within(table).getAllByRole("row")[1];
  expect(row.textContent).toContain("70%, 1.80 of 3");
  expect(row.textContent).toContain("82%, 1.90 of 3");
  expect(row.textContent).toContain("Kept");
  expect(row.textContent).toContain("$0.41");
  expect(
    screen.getByText("Kept, because accuracy improved by more than the noise"),
  ).toBeDefined();
  expect(
    screen.getByRole("img", {
      name: /version 2: 82% right, grade 1.90 of 3, kept/,
    }),
  ).toBeDefined();
  expect(screen.getByRole("button", { name: "Start a round" })).toBeDefined();
});

it("shows a stopped round and lets a new one start", async () => {
  const stopped: Round = {
    ...round,
    status: "stopped",
    stage: "stopped",
    stop_reason: "The agent stopped answering",
  };
  responses["/api/improvement"] = improvement({
    round: stopped,
    rounds: [stopped],
  });
  await open();
  const table = await screen.findByRole("table", { name: "Rounds" });
  expect(within(table).getByText("Stopped")).toBeDefined();
  expect(within(table).getByText("No version")).toBeDefined();
  expect(
    screen.getByText("Stopped: The agent stopped answering"),
  ).toBeDefined();
  expect(screen.getByRole("button", { name: "Start a round" })).toBeDefined();
});

it("tells a handler who can't review why, and shows the proposal", async () => {
  responses["/api/me"] = marcus;
  responses["/api/improvement"] = improvement({
    round: waiting,
    rounds: [waiting],
  });
  await open();
  expect(
    await screen.findByText(/You can see the proposal but not review it/),
  ).toBeDefined();
  expect(screen.getByText(/You can follow the rounds here/)).toBeDefined();
  expect(
    screen.queryByRole("button", { name: "Approve the change" }),
  ).toBeNull();
  expect(screen.queryByRole("button", { name: /Stop round/ })).toBeNull();
});

it("says when the rounds can't be loaded", async () => {
  delete responses["/api/improvement"];
  await open();
  expect(
    await screen.findByText(/The rounds couldn't be loaded/),
  ).toBeDefined();
});
