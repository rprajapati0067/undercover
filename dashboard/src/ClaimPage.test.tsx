import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { when } from "./api";
import { App } from "./App";
import { dana, marcus, signInForTest } from "./testAuth";
import { detail, steps } from "./testClaims";

vi.mock("./supabase", async () => ({
  supabase: (await import("./testAuth")).fakeSupabase,
}));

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

it("shows a claim with its decision, the context used and steps", async () => {
  window.location.hash = "#/claims/CLM-1003";
  render(<App />);
  expect(await screen.findByText("Covered delay.")).toBeDefined();
  expect(screen.getByText("Policy section: 3. Trip Delay")).toBeDefined();
  const used = await screen.findByRole("list", {
    name: "Looked up in policy_wording.md",
  });
  expect(
    within(used)
      .getAllByRole("listitem")
      .map((i) => i.textContent),
  ).toEqual([
    "Policy wording section 3: Trip Delay",
    'the documents for "delay": 2 sections',
  ]);
  expect(
    screen.getByText(
      "From Published policy documents, owned by Legal, reviewed 2026-09-01",
    ),
  ).toBeDefined();
  const recorded = screen.getByRole("list", { name: "Steps" });
  const items = within(recorded).getAllByRole("listitem");
  expect(items.map((item) => item.querySelector(".pill")?.textContent)).toEqual(
    [
      "Security check",
      "Tool",
      "Lookup",
      "Lookup",
      "Refused by the Gateway",
      "Refused",
      "Memory search",
      "Error",
      "Saved to memory",
      "Reply",
    ],
  );
  expect(items[4].className).toBe("refusal");
  expect(items[5].className).toBe("refusal");
  expect(within(items[0]).getByText(/No instruction found/)).toBeDefined();
  expect(screen.getByText(/Electronics plus/)).toBeDefined();
});

it("shows the full decision record, and a payment the Gateway held", async () => {
  responses["/api/claims/CLM-1003"] = detail("awaiting_signoff", {
    decision: "approve",
    payout: 1500,
    reason: "Covered delay.",
    section: "3. Trip Delay",
    held_by_gateway: true,
    decided_by: "UnderCover Agent, version 4",
    decided_at: "2026-12-24T10:00:00+00:00",
    manual_version: "2026-09",
    calculation: {
      calculation: [
        { step: "Hotel", amount: 1600 },
        { step: "Deductible", amount: -100 },
      ],
      payout: 1500,
      needs_sign_off: true,
    },
  });
  window.location.hash = "#/claims/CLM-1003";
  render(<App />);
  const table = await screen.findByRole("table", { name: "Calculation" });
  expect(within(table).getByText("Deductible")).toBeDefined();
  expect(within(table).getByText("-$100.00")).toBeDefined();
  expect(
    screen.getByText(/Decided by UnderCover Agent, version 4 on .*2026-09/),
  ).toBeDefined();
  expect(
    screen.getByText(
      "The Gateway refused this payment, so it waits for a handler's sign-off.",
    ),
  ).toBeDefined();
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
  expect(
    await screen.findByText(/no claim CLM-0000, or the backend/),
  ).toBeDefined();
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
