import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { type ClaimSummary, type Run, type RunClaim } from "./api";
import { App } from "./App";
import { dana, signInForTest } from "./testAuth";
import { outcome } from "./testClaims";

vi.mock("./supabase", async () => ({
  supabase: (await import("./testAuth")).fakeSupabase,
}));

function summary(
  claim_id: string,
  status: ClaimSummary["status"],
  extra: Partial<ClaimSummary> = {},
): ClaimSummary {
  return {
    ...outcome,
    claim_id,
    status,
    claim_type: "trip_delay",
    customer_name: "Maya Patel",
    summary: "Flight canceled",
    amount_claimed: 420,
    ...extra,
  };
}

const claims: ClaimSummary[] = [
  summary("CLM-1001", "decided", {
    decision: "approve",
    payout: 420,
    paid: true,
  }),
  summary("CLM-1002", "in_progress"),
  summary("CLM-1003", "awaiting_signoff", {
    decision: "approve",
    payout: 1500,
  }),
  summary("CLM-1004", "waiting"),
  summary("CLM-1005", "handler", { decision: null }),
];

function runClaim(
  claim_id: string,
  status: RunClaim["status"],
  extra: Partial<RunClaim> = {},
): RunClaim {
  return {
    claim_id,
    status,
    decision: null,
    payout: null,
    paid: false,
    attempts: 0,
    cost: 0,
    seconds: 0,
    ...extra,
  };
}

const run: Run = {
  run_id: 3,
  kind: "dispatch",
  concurrency: 5,
  status: "running",
  set_name: null,
  tiny: false,
  model: "openai/gpt-6-luna",
  reasoning_effort: "low",
  started_at: "2026-12-24T10:00:00+00:00",
  finished_at: null,
  stop_reason: null,
  claims: [
    runClaim("CLM-1001", "decided", {
      decision: "approve",
      payout: 420,
      paid: true,
      cost: 0.0123,
      seconds: 42,
    }),
    runClaim("CLM-1002", "in_progress", { cost: 0.004, seconds: 75 }),
    runClaim("CLM-1005", "handler"),
  ],
  summary: {
    approved: 2,
    declined: 1,
    referred: 0,
    awaiting_signoff: [{ claim_id: "CLM-1003", payout: 1500 }],
    handler: ["CLM-1005"],
    in_progress: ["CLM-1002"],
  },
  cost: 0.0163,
  seconds: 130,
  work_seconds: 117,
};

let responses: Record<string, unknown>;
let posted: { path: string; body: unknown }[];
let postAnswer: { status: number; detail?: string };
const fetchMock = vi.fn((path: string, init?: RequestInit) => {
  if (init?.method === "POST") {
    posted.push({ path, body: JSON.parse(init.body as string) });
    const { status, detail } = postAnswer;
    return Promise.resolve(
      new Response(JSON.stringify({ detail }), { status }),
    );
  }
  if (!(path in responses))
    return Promise.resolve(new Response("{}", { status: 404 }));
  return Promise.resolve(new Response(JSON.stringify(responses[path])));
});

beforeEach(() => {
  posted = [];
  postAnswer = { status: 202 };
  responses = {
    "/api/claims": claims,
    "/api/runs/current": run,
    "/api/me": dana,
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

it("shows the queue with every status", async () => {
  render(<App />);
  const table = await screen.findByRole("table", { name: "Claims queue" });
  await within(table).findAllByText("Decided");
  for (const status of [
    "Decided",
    "In progress",
    "Waiting for sign-off",
    "Waiting",
    "Left for a handler",
  ]) {
    expect(within(table).getAllByText(status).length).toBeGreaterThan(0);
  }
  expect(within(table).getByText("$1,500.00")).toBeDefined();
});

it("lists the claims in the current dispatch with their outcomes", async () => {
  render(<App />);
  const table = await screen.findByRole("table", {
    name: "Claims in this dispatch",
  });
  const rows = within(table)
    .getAllByRole("row")
    .slice(1)
    .map((row) =>
      within(row)
        .getAllByRole("cell")
        .map((cell) => cell.textContent),
    );
  expect(rows).toEqual([
    ["CLM-1001", "Approved", "$420.00", "Paid", "$0.0123", "42s"],
    ["CLM-1002", "-", "-", "In progress", "$0.004", "1m 15s"],
    ["CLM-1005", "-", "-", "Left for a handler", "$0.00", "0s"],
  ]);
  expect(screen.getByText(/2 of 3 finished/)).toBeDefined();
  expect(screen.getByText("$0.0163")).toBeDefined();
  expect(screen.getByText("2m 10s")).toBeDefined();
  expect(screen.queryByLabelText("Dispatch summary")).toBeNull();
});

it("counts the claims in each status", async () => {
  responses["/api/claims"] = [
    ...claims,
    summary("CLM-1006", "waiting"),
    summary("CLM-1007", "sent_back"),
  ];
  render(<App />);
  const cards = await screen.findByRole("list", { name: "Claims by status" });
  const counts = within(cards)
    .getAllByRole("listitem")
    .map((card) => card.textContent);
  expect(counts).toEqual([
    "2Waiting",
    "1In progress",
    "1Waiting for sign-off",
    "1Sent back",
    "1Decided",
    "1Left for a handler",
  ]);
});

it("shows the summary of a finished dispatch", async () => {
  responses["/api/runs/current"] = { ...run, status: "finished" };
  render(<App />);
  const summary = await screen.findByLabelText("Dispatch summary");
  expect(summary.textContent).toContain(
    "2 approved, 1 declined and 0 referred.",
  );
  expect(summary.textContent).toContain(
    "Waiting for sign-off: CLM-1003 $1,500.00",
  );
  expect(summary.textContent).toContain("Left for a handler: CLM-1005");
  expect(summary.textContent).toContain("Still in progress: CLM-1002");
});

it("says why a dispatch stopped", async () => {
  responses["/api/runs/current"] = {
    ...run,
    status: "stopped",
    stop_reason: "The agent stopped answering",
  };
  render(<App />);
  expect(
    await screen.findByText("Stopped: The agent stopped answering"),
  ).toBeDefined();
});

it("shows that there is no dispatch yet", async () => {
  responses["/api/runs/current"] = null;
  render(<App />);
  expect(await screen.findByText("No dispatch yet.")).toBeDefined();
});

it("starts a dispatch with the number of claim agents chosen", async () => {
  render(<App />);
  const agents = await screen.findByLabelText("Claim agents at once");
  expect((agents as HTMLInputElement).value).toBe("3");
  fireEvent.change(agents, { target: { value: "25" } });
  fireEvent.click(screen.getByRole("button", { name: "Start dispatch" }));
  expect(await screen.findByText("Started.")).toBeDefined();
  expect(posted).toEqual([
    { path: "/api/dispatches", body: { concurrency: 25 } },
  ]);
});

it("says why a dispatch could not start", async () => {
  for (const [status, detail] of [
    [409, "A dispatch, evaluation or round is already running: dispatch 3"],
    [503, "The agent didn't take the work: the agent isn't running"],
    [504, "The agent may or may not have taken the work (ReadTimeout). Reload"],
  ] as const) {
    postAnswer = { status, detail };
    render(<App />);
    fireEvent.click(
      await screen.findByRole("button", { name: "Start dispatch" }),
    );
    expect((await screen.findByRole("alert")).textContent).toBe(detail);
    cleanup();
  }
});

it("shows when the backend is down", async () => {
  delete responses["/api/claims"];
  render(<App />);
  expect(
    await screen.findByText("The backend is not responding."),
  ).toBeDefined();
});

it("follows the links between pages", async () => {
  render(<App />);
  await screen.findByRole("table", { name: "Claims queue" });
  window.location.hash = "#/scoreboard";
  window.dispatchEvent(new HashChangeEvent("hashchange"));
  expect(
    await screen.findByRole("link", { name: "Scoreboard", current: "page" }),
  ).toBeDefined();
});
