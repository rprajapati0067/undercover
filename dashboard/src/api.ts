export type ClaimStatus =
  "waiting" | "in_progress" | "awaiting_signoff" | "decided" | "handler";

export type TodoStatus = "todo" | "in_progress" | "done" | "handler";

export interface Outcome {
  claim_id: string;
  status: ClaimStatus;
  attempts: number;
  decision: "approve" | "decline" | "refer" | null;
  payout: number | null;
  reason: string | null;
  section: string | null;
  signed_off_by: string | null;
  signed_off_at: string | null;
  paid_at: string | null;
  thread_id: string | null;
  error: string | null;
  paid: boolean;
}

export interface ClaimSummary extends Outcome {
  claim_type: string;
  customer_name: string;
  summary: string;
  amount_claimed: number;
}

export interface Item {
  description: string;
  category: string;
  amount: number;
}

export interface ClaimDocument {
  name: string;
  type: string;
  content: string;
}

export interface ClaimDetail extends Outcome {
  claim: {
    claim_type: string;
    summary: string;
    story: string;
    incident_date: string;
    incident_location: string;
    submitted_on: string;
    amount_claimed: number;
    items: Item[];
    documents: ClaimDocument[];
  };
  policy: {
    policy_id: string;
    plan: string;
    add_ons: string[];
    trip: { destination: string; departs_on: string; returns_on: string };
  };
  customer: { name: string };
}

export interface Step {
  step_id: number;
  kind: "tool" | "read" | "reply" | "error";
  text: string;
  created_at: string;
}

export interface Todo {
  claim_id: string;
  title: string;
  status: TodoStatus;
}

export interface Run {
  run_id: number;
  cap: number;
  status: "running" | "finished" | "stopped";
  summary: string | null;
  todos: Todo[];
  claims_started: string[];
  started_at: string;
  finished_at: string | null;
}

export interface Instructions {
  queue: string;
  claim: string;
}

export interface Handler {
  handler_id: string;
  name: string;
}

export async function getJson<T>(path: string): Promise<T> {
  const response = await fetch(path);
  if (!response.ok)
    throw new Error(`${path} returned ${String(response.status)}`);
  return (await response.json()) as T;
}

export async function postJson(path: string, body: object): Promise<void> {
  const response = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!response.ok)
    throw new Error(`${path} returned ${String(response.status)}`);
}

export const when = (iso: string) =>
  new Date(iso).toLocaleString("en-US", {
    dateStyle: "medium",
    timeStyle: "short",
  });

export const money = (amount: number) =>
  amount.toLocaleString("en-US", { style: "currency", currency: "USD" });

export const claimStatusLabels: Record<ClaimStatus, string> = {
  waiting: "Waiting",
  in_progress: "In progress",
  awaiting_signoff: "Waiting for sign-off",
  decided: "Decided",
  handler: "Left for a handler",
};

export const todoStatusLabels: Record<TodoStatus, string> = {
  todo: "To do",
  in_progress: "In progress",
  done: "Done",
  handler: "Left for a handler",
};

export const label = (text: string) => {
  const words = text.replaceAll("_", " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
};
