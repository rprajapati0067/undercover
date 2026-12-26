import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { Configurations, Settings } from "./api";
import { App } from "./App";
import { dana, marcus, signInForTest } from "./testAuth";

vi.mock("./supabase", async () => ({
  supabase: (await import("./testAuth")).fakeSupabase,
}));

const margins = {
  accuracy: 0.1,
  grade: 0.15,
  cost_per_claim: 0.15,
  seconds_per_claim: 0.15,
};

const settings: Settings = {
  settings_id: 1,
  approval_limit: 1000,
  objectives: { accuracy: 0.6, grade: 1 },
  noise: margins,
  tolerance: { ...margins, cost_per_claim: 1 },
  spending_limit: 0.5,
  claim_agents: 25,
  changed_by: "seed",
  changed_at: "2026-12-26T10:00:00+00:00",
  models_allowed: [
    {
      model: "openai/gpt-6-luna",
      reasoning_efforts: ["none", "low", "medium"],
      input_price: 0.1,
      output_price: 0.5,
    },
  ],
};

const version = {
  reason: "The claim agent as built",
  proposed_by: "seed",
  round_id: null,
  approved_by: null,
  approved_at: null,
  created_at: "2026-12-26T10:00:00+00:00",
  model: "openai/gpt-6-luna",
  reasoning_effort: "low",
};

const configurations: Configurations = {
  current: 2,
  model_name: null,
  versions: [
    {
      ...version,
      version: 2,
      instructions: "Decide by the wording.\nRefer a missing receipt.",
      reason: "Fixes missed referrals",
      proposed_by: "improver",
      approved_by: "HND-01",
      approved_at: "2026-12-26T11:00:00+00:00",
      diff: [
        { kind: "same", text: "Decide by the wording." },
        { kind: "removed", text: "Approve when unsure." },
        { kind: "added", text: "Refer a missing receipt." },
      ],
      model_before: "openai/gpt-6-luna",
      reasoning_effort_before: "low",
      scores: {
        runs: 2,
        accuracy: 0.82,
        grade: 1.9,
        cost_per_claim: 0.0123,
        seconds_per_claim: 61.4,
      },
    },
    {
      ...version,
      version: 1,
      instructions: "Decide by the wording.\nApprove when unsure.",
      diff: [
        { kind: "added", text: "Decide by the wording." },
        { kind: "added", text: "Approve when unsure." },
      ],
      model_before: null,
      reasoning_effort_before: null,
      scores: null,
    },
  ],
};

let responses: Record<string, unknown>;
let sent: { method: string; path: string; body: unknown }[];
let answer: { status: number; detail?: string };
const fetchMock = vi.fn((path: string, init?: RequestInit) => {
  if (init?.method === "PUT" || init?.method === "POST") {
    sent.push({
      method: init.method,
      path,
      body: JSON.parse(init.body as string),
    });
    return Promise.resolve(
      new Response(JSON.stringify({ detail: answer.detail }), {
        status: answer.status,
      }),
    );
  }
  if (!(path in responses))
    return Promise.resolve(new Response("{}", { status: 404 }));
  return Promise.resolve(new Response(JSON.stringify(responses[path])));
});

beforeEach(() => {
  sent = [];
  answer = { status: 200 };
  responses = {
    "/api/me": dana,
    "/api/settings": settings,
    "/api/configurations": configurations,
    "/api/handlers": [{ handler_id: "HND-01", name: "Dana Whitfield" }],
  };
  signInForTest();
  vi.stubGlobal("fetch", fetchMock);
  localStorage.clear();
  delete document.documentElement.dataset.theme;
});

afterEach(() => {
  cleanup();
  fetchMock.mockClear();
  vi.unstubAllGlobals();
  window.location.hash = "";
});

const open = async (page: string) => {
  window.location.hash = page;
  render(<App />);
  await screen.findByRole("link", { current: "page" });
};

it("changes a setting after confirming it", async () => {
  await open("#/settings");
  const agents = await screen.findByLabelText(
    "Claim agents at once in a round's evaluations",
  );
  fireEvent.change(agents, { target: { value: "5" } });
  fireEvent.click(screen.getByRole("button", { name: "Save settings" }));
  const dialog = screen.getByRole("dialog", {
    name: "Save the new settings?",
  });
  expect(sent).toEqual([]);
  fireEvent.click(
    within(dialog).getByRole("button", { name: "Save settings" }),
  );
  await vi.waitFor(() => {
    expect(sent).toHaveLength(1);
  });
  const [{ method, path, body }] = sent;
  expect([method, path]).toEqual(["PUT", "/api/settings"]);
  expect(body).toMatchObject({ claim_agents: 5, approval_limit: 1000 });
  expect(
    await screen.findByText(/Saved. The new settings apply/),
  ).toBeDefined();
});

it("changes nothing when the confirmation is cancelled", async () => {
  await open("#/settings");
  fireEvent.change(await screen.findByLabelText("Approval limit"), {
    target: { value: "1500" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Save settings" }));
  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  expect(screen.queryByRole("dialog")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Save settings" }));
  fireEvent.keyDown(document, { key: "Escape" });
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(sent).toEqual([]);
});

it("says why a change wasn't saved", async () => {
  answer = { status: 403, detail: "Dana Whitfield can't do this" };
  await open("#/settings");
  fireEvent.change(await screen.findByLabelText("Accuracy noise"), {
    target: { value: "0.2" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Save settings" }));
  fireEvent.click(
    within(screen.getByRole("dialog")).getByRole("button", {
      name: "Save settings",
    }),
  );
  expect(
    await screen.findByText("Not saved: Dana Whitfield can't do this"),
  ).toBeDefined();
});

it("shows the settings read only to a handler who can't change them", async () => {
  responses["/api/me"] = marcus;
  await open("#/settings");
  expect(await screen.findByLabelText("Approval limit")).toHaveProperty(
    "disabled",
    true,
  );
  expect(
    screen.getByText(/You can see these settings but not change them/),
  ).toBeDefined();
  expect(screen.queryByRole("button", { name: "Save settings" })).toBeNull();
});

it("lists the models allowed with their prices", async () => {
  await open("#/settings");
  const table = await screen.findByRole("table", { name: "Models allowed" });
  expect(
    within(table)
      .getAllByRole("cell")
      .map((c) => c.textContent),
  ).toEqual(["openai/gpt-6-luna", "none, low, medium", "$0.10", "$0.50"]);
});

it("switches the appearance and remembers it in this browser", async () => {
  await open("#/settings");
  fireEvent.click(await screen.findByLabelText("Dark"));
  expect(document.documentElement.dataset.theme).toBe("dark");
  expect(localStorage.getItem("undercover-theme")).toBe("dark");
  fireEvent.click(screen.getByLabelText("Same as this computer"));
  expect(document.documentElement.dataset.theme).toBeUndefined();
  expect(localStorage.getItem("undercover-theme")).toBeNull();
});

it("shows the versions, the current one and what it changed", async () => {
  await open("#/configuration");
  const table = await screen.findByRole("table", { name: "Versions" });
  expect(within(table).getAllByRole("row")).toHaveLength(3);
  expect(within(table).getByText("Current")).toBeDefined();
  expect(screen.getByRole("heading", { name: "Version 2" })).toBeDefined();
  expect(
    screen.getByText("Changes from version 1: 1 line added, 1 removed"),
  ).toBeDefined();
  expect(screen.getByTitle("Removed").textContent).toContain(
    "Approve when unsure.",
  );
  expect(screen.getAllByText("The improver")).toHaveLength(2);
  expect(
    screen.getByText(
      "82% right, grade 1.90 of 3, $0.0123 and 61 seconds a claim, over 2 evaluations",
    ),
  ).toBeDefined();
  expect(within(table).getByText("Not evaluated by a round yet")).toBeDefined();
  fireEvent.click(screen.getByRole("button", { name: "Show version 1" }));
  expect(
    await screen.findByRole("heading", { name: "Version 1" }),
  ).toBeDefined();
  expect(screen.getByLabelText("The instructions").textContent).toBe(
    "Decide by the wording.\nApprove when unsure.",
  );
  expect(screen.getByText("The instructions")).toBeDefined();
});

it("says when the versions can't be loaded", async () => {
  delete responses["/api/configurations"];
  await open("#/configuration");
  expect(
    await screen.findByText(/The versions couldn't be loaded/),
  ).toBeDefined();
});
