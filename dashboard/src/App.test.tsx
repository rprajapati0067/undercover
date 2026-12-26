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
  type RunClaim,
  type Step,
} from "./api";
import { App } from "./App";
import { dana, marcus, signInForTest } from "./testAuth";

vi.mock("./supabase", async () => ({
  supabase: (await import("./testAuth")).fakeSupabase,
}));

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
  copy_of: null,
  evaluation_id: null,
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
    "/api/instructions": { claim: "Work the claim." },
    "/api/claims/CLM-1003": detail("awaiting_signoff", {
      decision: "approve",
      payout: 1500,
      reason: "Covered delay.",
      section: "3. Trip Delay",
    }),
    "/api/claims/CLM-1003/steps": steps,
    "/api/handlers": [{ handler_id: "HND-01", name: "Dana Whitfield" }],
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
  for (const detail of [
    "A dispatch or evaluation is already running",
    "The agent's service is not running",
  ]) {
    postAnswer = { status: detail.startsWith("A") ? 409 : 503, detail };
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

it("signs off a payout over the limit as the signed-in handler", async () => {
  window.location.hash = "#/claims/CLM-1003";
  render(<App />);
  const button = await screen.findByRole("button", {
    name: "Sign off payment as Dana Whitfield",
  });
  fireEvent.click(button);
  await vi.waitFor(() => {
    expect(posted).toEqual([
      { path: "/api/claims/CLM-1003/signoff", body: {} },
    ]);
  });
  expect(fetchMock).toHaveBeenCalledWith(
    "/api/claims/CLM-1003/signoff",
    expect.objectContaining({
      headers: expect.objectContaining({
        Authorization: "Bearer token-for-tests",
      }) as unknown,
    }),
  );
});

it("tells a handler who can't sign off why", async () => {
  responses["/api/me"] = marcus;
  window.location.hash = "#/claims/CLM-1003";
  render(<App />);
  expect(
    await screen.findByText(/You can't sign it off: only a handler/),
  ).toBeDefined();
  expect(screen.queryByRole("button", { name: /Sign off payment/ })).toBeNull();
});

it("says why a sign-off was refused", async () => {
  postAnswer = { status: 409, detail: "CLM-1003 is decided" };
  window.location.hash = "#/claims/CLM-1003";
  render(<App />);
  fireEvent.click(
    await screen.findByRole("button", { name: /Sign off payment/ }),
  );
  expect(
    await screen.findByText(
      "The sign-off was not accepted: CLM-1003 is decided",
    ),
  ).toBeDefined();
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
  expect(screen.queryByRole("button", { name: /Sign off/ })).toBeNull();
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
  expect(screen.queryByRole("button", { name: /Sign off/ })).toBeNull();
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
  expect(await screen.findByText("Work the claim.")).toBeDefined();
  expect(screen.queryByRole("textbox")).toBeNull();
  expect(screen.queryByRole("button", { name: /Sign off/ })).toBeNull();
});

it("follows the links between pages", async () => {
  render(<App />);
  await screen.findByRole("table", { name: "Claims queue" });
  window.location.hash = "#/instructions";
  window.dispatchEvent(new HashChangeEvent("hashchange"));
  expect(await screen.findByText("Work the claim.")).toBeDefined();
});

it("shows an evaluation's copy with no sign-off", async () => {
  responses["/api/claims/CLM-1003-E7"] = detail("awaiting_signoff", {
    claim_id: "CLM-1003-E7",
    decision: "approve",
    payout: 1500,
    copy_of: "CLM-1003",
    evaluation_id: 7,
  });
  responses["/api/claims/CLM-1003-E7/steps"] = [];
  window.location.hash = "#/claims/CLM-1003-E7";
  render(<App />);
  expect(await screen.findByText(/A copy of/)).toBeDefined();
  expect(screen.queryByRole("button", { name: /Sign off payment/ })).toBeNull();
  expect(
    screen.getByRole("link", { name: "Back to evaluation 7" }),
  ).toBeDefined();
});
