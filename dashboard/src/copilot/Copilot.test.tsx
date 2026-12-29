import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { App } from "../App";
import { dana, renewals, signInForTest } from "../testAuth";
import type { ConversationDetail, CopilotStep, CopilotTurn } from "./api";
import { linkClaims } from "./api";

vi.mock("../supabase", async () => ({
  supabase: (await import("../testAuth")).fakeSupabase,
}));

const ID = "conversation-11111111-1111-1111-1111-111111111111";
const PATH = `/api/copilot/conversations/${ID}`;
const STARTED = "2026-12-29T10:00:00.000+00:00";

function step(extra: Partial<CopilotStep>): CopilotStep {
  return {
    step_id: 1,
    turn_id: 1,
    tool: "get_claim",
    kind: "claims",
    main_input: "CLM-1012",
    state: "done",
    asked: '{"claim_id": "CLM-1012"}',
    answer: '{"claim_id": "CLM-1012", "status": "awaiting_signoff"}',
    source: null,
    started_at: STARTED,
    seconds: 0.42,
    ...extra,
  };
}

function turn(extra: Partial<CopilotTurn>): CopilotTurn {
  return {
    turn_id: 1,
    conversation_id: ID,
    question: "What needs me?",
    status: "done",
    answer: "Nothing needs you.",
    model_calls: 2,
    cost: 0.0123,
    card: null,
    confirmed: null,
    error: null,
    started_at: STARTED,
    answered_at: null,
    ended_at: "2026-12-29T10:00:03.000+00:00",
    steps: [],
    ...extra,
  };
}

const conversation = (...turns: CopilotTurn[]): ConversationDetail => ({
  conversation_id: ID,
  handler_id: "HND-01",
  title: "What needs me?",
  started_at: STARTED,
  turns,
});

let responses: Record<string, unknown>;
let posted: { path: string; body: unknown; token: string | null }[];
let gets: string[];
let refusal: string | undefined; // the app's answer to the next post, if it refuses
const fetchMock = vi.fn((path: string, init?: RequestInit) => {
  const sent = new Headers(init?.headers);
  if (init?.method === "POST") {
    posted.push({
      path,
      body: JSON.parse(init.body as string),
      token: sent.get("Authorization"),
    });
    if (refusal)
      return Promise.resolve(
        new Response(JSON.stringify({ detail: refusal }), { status: 409 }),
      );
    return Promise.resolve(
      new Response(JSON.stringify({ conversation_id: ID, turn_id: 2 }), {
        status: 202,
      }),
    );
  }
  gets.push(path);
  if (!(path in responses))
    return Promise.resolve(new Response("{}", { status: 404 }));
  return Promise.resolve(new Response(JSON.stringify(responses[path])));
});

beforeEach(() => {
  posted = [];
  gets = [];
  refusal = undefined;
  responses = {
    "/api/me": dana,
    "/api/claims": [],
    "/api/runs/current": null,
    "/api/copilot/conversations": [],
  };
  signInForTest();
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  cleanup();
  fetchMock.mockClear();
  vi.unstubAllGlobals();
  vi.useRealTimers();
  localStorage.clear();
  window.location.hash = "";
});

function inConversation(detail: ConversationDetail) {
  localStorage.setItem("undercover-copilot-conversation-HND-01", ID);
  responses[PATH] = detail;
  responses["/api/copilot/conversations"] = [detail];
}

const sidebar = () => screen.findByRole("complementary", { name: "Copilot" });

it("opens the first time, and collapses and opens again as remembered", async () => {
  const { unmount } = render(<App />);
  fireEvent.click(
    within(await sidebar()).getByRole("button", {
      name: "Collapse the Copilot",
    }),
  );
  expect(screen.queryByRole("complementary", { name: "Copilot" })).toBeNull();
  unmount();
  render(<App />);
  const tab = await screen.findByRole("button", { name: "Open the Copilot" });
  expect(screen.queryByRole("complementary", { name: "Copilot" })).toBeNull();
  fireEvent.click(tab);
  expect(await sidebar()).toBeTruthy();
});

it("greets the handler by first name and asks a suggestion", async () => {
  render(<App />);
  const panel = await sidebar();
  expect(
    within(panel).getByText("Hello, Dana. What can I help with?"),
  ).toBeTruthy();
  expect(within(panel).getByText(`Signed in as ${dana.name}`)).toBeTruthy();
  fireEvent.click(
    within(panel).getByRole("button", { name: "What needs me in the queue?" }),
  );
  await vi.waitFor(() => {
    expect(posted).toEqual([
      {
        path: "/api/copilot/conversations",
        body: { question: "What needs me in the queue?" },
        token: "Bearer token-for-tests",
      },
    ]);
  });
  expect(localStorage.getItem("undercover-copilot-conversation-HND-01")).toBe(
    ID,
  );
});

it("shows each card's state with its icon, time and what it holds", async () => {
  inConversation(
    conversation(
      turn({
        status: "working",
        answer: null,
        ended_at: null,
        steps: [
          step({ step_id: 1 }),
          step({
            step_id: 2,
            tool: "undercover-context___lookup_term",
            kind: "context",
            main_input: "baggage",
            source: {
              looked_up: 'the term "baggage"',
              files: [{ file: "glossary.yaml", owner: "Legal" }],
            },
          }),
          step({
            step_id: 3,
            tool: "send_back",
            kind: "action",
            state: "refused",
            answer: "Only a senior handler can send this back",
          }),
          step({
            step_id: 4,
            tool: "get_policy",
            kind: "customers",
            state: "failed",
            answer: "ConnectError: no route",
          }),
          step({ step_id: 5, state: "working", seconds: null, answer: null }),
        ],
      }),
    ),
  );
  render(<App />);
  const steps = await within(await sidebar()).findByRole("list", {
    name: "Steps",
  });
  const cards = within(steps).getAllByRole("listitem");
  expect(cards).toHaveLength(5);
  expect(within(cards[0]).getByRole("img", { name: "Claims" })).toBeTruthy();
  expect(within(cards[0]).getByText("get_claim")).toBeTruthy();
  expect(within(cards[0]).getByText("CLM-1012")).toBeTruthy();
  expect(within(cards[0]).getByText("0.4s")).toBeTruthy();
  expect(within(cards[1]).getByText("lookup_term")).toBeTruthy(); // no Gateway prefix
  expect(
    within(cards[1]).getByRole("img", { name: "Context layer" }),
  ).toBeTruthy();
  expect(cards[2].className).toContain("kind-action"); // stands out
  expect(cards[0].className).not.toContain("kind-action");
  expect(within(cards[2]).getByText("Refused")).toBeTruthy();
  expect(
    within(cards[2]).getByText("Only a senior handler can send this back"),
  ).toBeTruthy();
  expect(within(cards[3]).getByText("Failed")).toBeTruthy();
  expect(within(cards[3]).getByText("ConnectError: no route")).toBeTruthy();
  expect(within(cards[4]).getByText(/^\d+s$/)).toBeTruthy(); // the seconds so far
  expect(within(await sidebar()).getByRole("status").textContent).toContain(
    "Working…",
  );

  const head = within(cards[1]).getByRole("button");
  expect(head.getAttribute("aria-expanded")).toBe("false");
  fireEvent.click(head);
  expect(head.getAttribute("aria-expanded")).toBe("true");
  expect(within(cards[1]).getByText("Asked")).toBeTruthy();
  expect(within(cards[1]).getByText("Came back")).toBeTruthy();
  expect(within(cards[1]).getByText("glossary.yaml")).toBeTruthy();
  expect(within(cards[1]).getByText("· Legal")).toBeTruthy();
});

it("shows the confirmation card and asks for an answer to it first", async () => {
  inConversation(
    conversation(
      turn({
        status: "waiting",
        answer: null,
        ended_at: null,
        card: {
          claim_id: "CLM-1003",
          customer: "Maya Patel",
          amount: 1500,
          reason: "Covered in full.",
        },
      }),
    ),
  );
  render(<App />);
  const card = await within(await sidebar()).findByRole("region", {
    name: "Confirm the sign-off",
  });
  expect(within(card).getByRole("link", { name: "CLM-1003" })).toBeTruthy();
  expect(within(card).getByText("Maya Patel")).toBeTruthy();
  expect(within(card).getByText("$1,500.00")).toBeTruthy();
  expect(within(card).getByText("Covered in full.")).toBeTruthy();
  const box = screen.getByRole("textbox", { name: "Ask the Copilot" });
  expect((box as HTMLTextAreaElement).disabled).toBe(true);
  expect(box.getAttribute("placeholder")).toBe("Answer the confirmation first");
  fireEvent.click(
    within(card).getByRole("button", { name: "Sign off and pay" }),
  );
  await vi.waitFor(() => {
    expect(posted.map((p) => [p.path, p.body])).toEqual([
      [`${PATH}/confirmation`, { answer: "sign_off" }],
    ]);
  });
});

it("cancels a confirmation", async () => {
  inConversation(
    conversation(
      turn({
        status: "waiting",
        answer: null,
        card: { claim_id: "CLM-1003", customer: "M", amount: 1, reason: "-" },
      }),
    ),
  );
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: "Cancel" }));
  await vi.waitFor(() => {
    expect(posted[0].body).toEqual({ answer: "cancel" });
  });
});

it("shows an answer in markdown with a table and a linked claim", async () => {
  inConversation(
    conversation(
      turn({
        answer:
          "Two need you:\n\n| Claim | Payout |\n|---|---|\n| CLM-1003 | $1,500.00 |\n\n- See [CLM-1007](#/claims/CLM-1007)",
      }),
    ),
  );
  render(<App />);
  const panel = await sidebar();
  const table = await within(panel).findByRole("table");
  const link = within(table).getByRole("link", { name: "CLM-1003" });
  expect(link.getAttribute("href")).toBe("#/claims/CLM-1003");
  expect(
    within(panel).getByRole("link", { name: "CLM-1007" }).getAttribute("href"),
  ).toBe("#/claims/CLM-1007");
  expect(within(panel).getByText("2 model calls · $0.0123 · 3s")).toBeTruthy();
  const mine = within(panel)
    .getAllByText("What needs me?")
    .filter((e) => e.className.includes("mine"));
  expect(mine).toHaveLength(1); // the handler's message, on the right
});

it("links claim ids that aren't links already", () => {
  expect(linkClaims("CLM-1003 and [CLM-1004](#/claims/CLM-1004)")).toBe(
    "[CLM-1003](#/claims/CLM-1003) and [CLM-1004](#/claims/CLM-1004)",
  );
});

it("sends on Enter and starts a new line on Shift+Enter", async () => {
  inConversation(conversation(turn({})));
  render(<App />);
  await within(await sidebar()).findByText("Nothing needs you.");
  const box = screen.getByRole("textbox", { name: "Ask the Copilot" });
  fireEvent.change(box, { target: { value: "And CLM-1003?" } });
  fireEvent.keyDown(box, { key: "Enter", shiftKey: true });
  expect(posted).toEqual([]);
  fireEvent.keyDown(box, { key: "Enter" });
  await vi.waitFor(() => {
    expect(posted.map((p) => [p.path, p.body])).toEqual([
      [`${PATH}/messages`, { question: "And CLM-1003?" }],
    ]);
  });
});

it("shows the app's refusal of a message", async () => {
  inConversation(conversation(turn({})));
  render(<App />);
  await within(await sidebar()).findByText("Nothing needs you.");
  refusal = "Answer the confirmation first";

  const box = screen.getByRole("textbox", { name: "Ask the Copilot" });
  fireEvent.change(box, { target: { value: "Hi" } });
  fireEvent.keyDown(box, { key: "Enter" });
  expect((await screen.findByRole("alert")).textContent).toBe(
    "Answer the confirmation first",
  );
});

it("polls only while a turn works", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  inConversation(conversation(turn({ status: "working", answer: null })));
  render(<App />);
  await within(await sidebar()).findByRole("status");
  const before = gets.filter((p) => p === PATH).length;
  await act(() => vi.advanceTimersByTimeAsync(3000));
  const working = gets.filter((p) => p === PATH).length;
  expect(working - before).toBeGreaterThanOrEqual(2);
  responses[PATH] = conversation(turn({}));
  await act(() => vi.advanceTimersByTimeAsync(1100));
  await screen.findByText("Nothing needs you.");
  const done = gets.filter((p) => p === PATH).length;
  await act(() => vi.advanceTimersByTimeAsync(5000));
  expect(gets.filter((p) => p === PATH)).toHaveLength(done); // idle: no polling
});

it("says what went wrong in a failed turn, and that a stopped one stopped", async () => {
  inConversation(
    conversation(
      turn({
        status: "failed",
        answer: null,
        error: "The Copilot's work failed",
      }),
      turn({ turn_id: 2, status: "stopped", answer: null }),
    ),
  );
  render(<App />);
  const alerts = await within(await sidebar()).findAllByRole("alert");
  expect(alerts.map((a) => a.textContent)).toEqual([
    "Something went wrong: The Copilot's work failed",
    "This turn stopped before it finished. Send a new message to carry on.",
  ]);
  const box = screen.getByRole("textbox", { name: "Ask the Copilot" });
  expect((box as HTMLTextAreaElement).disabled).toBe(false);
});

it("renews the sign-in before sending when less than 20 minutes are left", async () => {
  signInForTest(true, 15);
  render(<App />);
  fireEvent.click(
    within(await sidebar()).getByRole("button", {
      name: "What needs me in the queue?",
    }),
  );
  await vi.waitFor(() => {
    expect(posted).toHaveLength(1);
  });
  expect(renewals).toEqual(["renewed-token-1"]);
  expect(posted[0].token).toBe("Bearer renewed-token-1");
});

it("keeps the sign-in when more than 20 minutes are left", async () => {
  signInForTest(true, 45);
  render(<App />);
  fireEvent.click(
    within(await sidebar()).getByRole("button", {
      name: "What needs me in the queue?",
    }),
  );
  await vi.waitFor(() => {
    expect(posted).toHaveLength(1);
  });
  expect(renewals).toEqual([]);
});

it("lists earlier conversations and opens one, or starts a new one", async () => {
  responses["/api/copilot/conversations"] = [
    {
      conversation_id: ID,
      handler_id: "HND-01",
      title: "What needs me?",
      started_at: STARTED,
    },
  ];
  responses[PATH] = conversation(turn({}));
  render(<App />);
  const panel = await sidebar();
  fireEvent.click(await within(panel).findByText("Earlier conversations"));
  fireEvent.click(
    within(panel).getByRole("button", { name: "What needs me?" }),
  );
  expect(await within(panel).findByText("Nothing needs you.")).toBeTruthy();
  fireEvent.click(
    within(panel).getByRole("button", { name: "New conversation" }),
  );
  expect(
    await within(panel).findByText("Hello, Dana. What can I help with?"),
  ).toBeTruthy();
});
