import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  when,
  type ClaimDetail,
  type ClaimSummary,
  type Run,
  type Step,
} from "./api";
import { App } from "./App";

const outcome = {
  attempts: 0,
  decision: null,
  payout: null,
  reason: null,
  section: null,
  signed_off_by: null,
  signed_off_at: null,
  paid_at: null,
  thread_id: null,
  error: null,
  paid: false,
};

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

const run: Run = {
  run_id: 3,
  cap: 5,
  status: "running",
  summary: "Two approved, one left for a handler.",
  todos: [
    { claim_id: "CLM-1001", title: "Work CLM-1001", status: "done" },
    { claim_id: "CLM-1002", title: "Work CLM-1002", status: "in_progress" },
    { claim_id: "CLM-1004", title: "Work CLM-1004", status: "todo" },
    { claim_id: "CLM-1005", title: "Work CLM-1005", status: "handler" },
  ],
  claims_started: ["CLM-1001", "CLM-1002", "CLM-1005"],
  started_at: "2026-12-21 10:00:00",
  finished_at: null,
};

function detail(
  status: ClaimDetail["status"],
  extra: Partial<ClaimDetail> = {},
) {
  return {
    ...outcome,
    claim_id: "CLM-1003",
    status,
    claim: {
      claim_type: "trip_delay",
      summary: "Flight canceled",
      story: "My flight home was canceled.",
      incident_date: "2026-06-18",
      incident_location: "Rome, Italy",
      submitted_on: "2026-06-24",
      amount_claimed: 1500,
      items: [
        { description: "Hotel", category: "accommodation", amount: 1500 },
      ],
      documents: [
        {
          name: "Airline notice",
          type: "carrier_report",
          content: "Canceled.",
        },
      ],
    },
    policy: {
      policy_id: "POL-2001",
      plan: "premium",
      add_ons: ["electronics_plus"],
      trip: {
        destination: "Rome",
        departs_on: "2026-06-10",
        returns_on: "2026-06-18",
      },
    },
    customer: { name: "Maya Patel" },
    ...extra,
  } satisfies ClaimDetail;
}

const steps: Step[] = [
  { step_id: 1, kind: "tool", text: "get_claim {}", created_at: "" },
  {
    step_id: 2,
    kind: "read",
    text: "Policy wording section 3: Trip Delay",
    created_at: "",
  },
  { step_id: 3, kind: "reply", text: "Approved.", created_at: "" },
];

let responses: Record<string, unknown>;
const fetchMock = vi.fn((path: string, init?: RequestInit) => {
  if (init?.method === "POST") return Promise.resolve(new Response("{}"));
  if (!(path in responses))
    return Promise.resolve(new Response("{}", { status: 404 }));
  return Promise.resolve(new Response(JSON.stringify(responses[path])));
});

beforeEach(() => {
  responses = {
    "/api/claims": claims,
    "/api/runs/current": run,
    "/api/instructions": { queue: "Plan the queue.", claim: "Work the claim." },
    "/api/claims/CLM-1003": detail("awaiting_signoff", {
      decision: "approve",
      payout: 1500,
      reason: "Covered delay.",
      section: "3. Trip Delay",
    }),
    "/api/claims/CLM-1003/steps": steps,
    "/api/handlers": [{ handler_id: "HND-01", name: "Dana Whitfield" }],
  };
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

it("lists the claims in the current run with their outcomes", async () => {
  render(<App />);
  const table = await screen.findByRole("table", {
    name: "Claims in this run",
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
    ["CLM-1001", "Approved", "$420.00", "Paid"],
    ["CLM-1002", "-", "-", "In progress"],
    ["CLM-1005", "-", "-", "Left for a handler"],
  ]);
});

it("counts the claims in each status", async () => {
  responses["/api/claims"] = [...claims, summary("CLM-1006", "waiting")];
  render(<App />);
  const cards = await screen.findByRole("list", { name: "Claims by status" });
  const counts = within(cards)
    .getAllByRole("listitem")
    .map((card) => card.textContent);
  expect(counts).toEqual([
    "2Waiting",
    "1In progress",
    "1Waiting for sign-off",
    "1Decided",
    "1Left for a handler",
  ]);
});

it("shows the run's to-do list and summary", async () => {
  render(<App />);
  const list = await screen.findByRole("list", { name: "To-do list" });
  for (const status of ["Done", "In progress", "To do", "Left for a handler"]) {
    expect(within(list).getByText(status)).toBeDefined();
  }
  expect(screen.getByText(/2 of 4 finished/)).toBeDefined();
  expect(
    screen.getByText("Two approved, one left for a handler."),
  ).toBeDefined();
});

it("shows that there is no run yet", async () => {
  responses["/api/runs/current"] = null;
  render(<App />);
  expect(await screen.findByText(/No run yet/)).toBeDefined();
});

it("shows when the backend is down", async () => {
  delete responses["/api/claims"];
  render(<App />);
  expect(
    await screen.findByText("The backend is not responding."),
  ).toBeDefined();
});

it("shows a claim with its decision, sections read and steps", async () => {
  window.location.hash = "#/claims/CLM-1003";
  render(<App />);
  expect(await screen.findByText("Covered delay.")).toBeDefined();
  expect(screen.getByText("Policy section: 3. Trip Delay")).toBeDefined();
  const reads = await screen.findByRole("list", { name: "Sections read" });
  expect(
    within(reads).getByText("Policy wording section 3: Trip Delay"),
  ).toBeDefined();
  const recorded = screen.getByRole("list", { name: "Steps" });
  expect(within(recorded).getAllByRole("listitem")).toHaveLength(3);
  expect(screen.getByText(/Electronics plus/)).toBeDefined();
});

it("signs off a payout over the limit", async () => {
  window.location.hash = "#/claims/CLM-1003";
  render(<App />);
  const button = await screen.findByRole("button", {
    name: "Sign off payment",
  });
  expect(button).toHaveProperty("disabled", true);
  await screen.findByRole("option", { name: "Dana Whitfield" });
  fireEvent.change(screen.getByRole("combobox"), {
    target: { value: "HND-01" },
  });
  fireEvent.click(button);
  await vi.waitFor(() => {
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/claims/CLM-1003/signoff",
      expect.objectContaining({
        body: JSON.stringify({ handler_id: "HND-01" }),
      }),
    );
  });
});

it("shows who signed off and when, and when it was paid", async () => {
  responses["/api/claims/CLM-1003"] = detail("decided", {
    decision: "approve",
    payout: 1500,
    paid: true,
    signed_off_by: "HND-01",
    signed_off_at: "2026-12-22T13:14:00+00:00",
    paid_at: "2026-12-22T13:14:03+00:00",
  });
  window.location.hash = "#/claims/CLM-1003";
  render(<App />);
  const signed = `Signed off by Dana Whitfield on ${when("2026-12-22T13:14:00+00:00")}`;
  expect(await screen.findByText(signed)).toBeDefined();
  const paid = `Paid on ${when("2026-12-22T13:14:03+00:00")}`;
  expect(screen.getByText(paid)).toBeDefined();
  expect(screen.queryByRole("button")).toBeNull();
});

it("shows a signed-off claim in progress until it is paid", async () => {
  responses["/api/claims/CLM-1003"] = detail("in_progress", {
    decision: "approve",
    payout: 1500,
    signed_off_by: "HND-01",
    signed_off_at: "2026-12-22T13:14:00+00:00",
  });
  window.location.hash = "#/claims/CLM-1003";
  render(<App />);
  expect(await screen.findByText("Not paid yet")).toBeDefined();
  expect(screen.getByText("In progress")).toBeDefined();
  expect(screen.queryByRole("button")).toBeNull();
});

it("shows a claim with no decision yet", async () => {
  responses["/api/claims/CLM-1003"] = detail("waiting", {
    error: "timeout",
    attempts: 1,
  });
  responses["/api/claims/CLM-1003/steps"] = [];
  window.location.hash = "#/claims/CLM-1003";
  render(<App />);
  expect(
    await screen.findByText(/No decision yet. Last attempt failed: timeout/),
  ).toBeDefined();
  expect(screen.getAllByText("None yet.")).toHaveLength(2);
});

it("shows an unknown claim", async () => {
  window.location.hash = "#/claims/CLM-0000";
  render(<App />);
  expect(await screen.findByText("No claim CLM-0000.")).toBeDefined();
});

it("shows the instructions, read only", async () => {
  window.location.hash = "#/instructions";
  render(<App />);
  expect(await screen.findByText("Plan the queue.")).toBeDefined();
  expect(screen.getByText("Work the claim.")).toBeDefined();
  expect(screen.queryByRole("textbox")).toBeNull();
  expect(screen.queryByRole("button")).toBeNull();
});

it("follows the links between pages", async () => {
  render(<App />);
  await screen.findByRole("table", { name: "Claims queue" });
  window.location.hash = "#/instructions";
  window.dispatchEvent(new HashChangeEvent("hashchange"));
  expect(await screen.findByText("Plan the queue.")).toBeDefined();
});
