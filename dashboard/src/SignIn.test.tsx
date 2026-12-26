import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { App } from "./App";
import { dana, PASSWORD, signInForTest } from "./testAuth";

vi.mock("./supabase", async () => ({
  supabase: (await import("./testAuth")).fakeSupabase,
}));

let me: { status: number; body: unknown };
const fetchMock = vi.fn((path: string) => {
  if (path === "/api/me")
    return Promise.resolve(
      new Response(JSON.stringify(me.body), { status: me.status }),
    );
  return Promise.resolve(new Response("{}", { status: 404 }));
});

beforeEach(() => {
  me = { status: 200, body: dana };
  signInForTest(false);
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  cleanup();
  fetchMock.mockClear();
  vi.unstubAllGlobals();
});

const signIn = (password: string) => {
  fireEvent.change(screen.getByLabelText("Email address"), {
    target: { value: dana.email },
  });
  fireEvent.change(screen.getByLabelText("Password"), {
    target: { value: password },
  });
  fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
};

it("asks for a sign-in before any page", async () => {
  render(<App />);
  expect(await screen.findByRole("heading", { name: "Sign in" })).toBeDefined();
  expect(screen.queryByRole("navigation")).toBeNull();
  expect(fetchMock).not.toHaveBeenCalled();
});

it("signs in, shows who is signed in, and signs out", async () => {
  render(<App />);
  await screen.findByRole("heading", { name: "Sign in" });
  signIn(PASSWORD);
  expect(await screen.findByText("Dana Whitfield")).toBeDefined();
  expect(screen.getByText("· Senior Claims Handler")).toBeDefined();
  expect(screen.getByRole("navigation", { name: "Main" })).toBeDefined();
  fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
  expect(await screen.findByRole("heading", { name: "Sign in" })).toBeDefined();
});

it("says when the details are wrong", async () => {
  render(<App />);
  await screen.findByRole("heading", { name: "Sign in" });
  signIn("wrong");
  expect(await screen.findByRole("alert")).toHaveProperty(
    "textContent",
    expect.stringContaining("Those details didn't work") as unknown,
  );
});

it("turns away a sign-in that isn't one of our handlers", async () => {
  me = {
    status: 401,
    body: { detail: "You aren't one of our claims handlers" },
  };
  signInForTest();
  render(<App />);
  expect(
    await screen.findByText(/not as one of our claims handlers/),
  ).toBeDefined();
  fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
  expect(await screen.findByRole("heading", { name: "Sign in" })).toBeDefined();
});
