export type ClaimStatus =
  | "waiting"
  | "in_progress"
  | "awaiting_signoff"
  | "sent_back"
  | "decided"
  | "handler";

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
  copy_of: string | null;
  evaluation_id: number | null;
  held_by_gateway: boolean;
  calculation: Calculation | null;
  decided_by: string | null;
  decided_at: string | null;
  manual_version: string | null;
}

export interface Calculation {
  calculation: { step: string; amount: number }[];
  payout: number;
  needs_sign_off: boolean;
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
  sent_back: SentBackDecision[];
}

export interface SentBackDecision {
  sent_back_id: number;
  decision: "approve" | "decline" | "refer";
  payout: number | null;
  reason: string | null;
  section: string | null;
  decided_by: string | null;
  decided_at: string | null;
  note: string;
  sent_back_by_name: string;
  sent_back_at: string;
}

export interface SourceFile {
  file: string;
  system: string;
  owner: string;
  reviewed: string;
}

export interface Step {
  step_id: number;
  kind:
    | "check"
    | "tool"
    | "lookup"
    | "memory_search"
    | "memory_save"
    | "note"
    | "refusal"
    | "reply"
    | "error";
  text: string;
  source: { looked_up: string; files: SourceFile[] } | null;
  created_at: string;
}

export interface RunClaim {
  claim_id: string;
  status: ClaimStatus;
  decision: Outcome["decision"];
  payout: number | null;
  paid: boolean;
  attempts: number;
  cost: number;
  seconds: number;
}

export interface RunSummary {
  approved: number;
  declined: number;
  referred: number;
  awaiting_signoff: { claim_id: string; payout: number }[];
  handler: string[];
  in_progress: string[];
}

export interface Run {
  run_id: number;
  kind: "dispatch" | "evaluation";
  concurrency: number;
  status: "running" | "finished" | "stopped";
  set_name: "evaluation" | "held_out" | null;
  tiny: boolean;
  model: string;
  reasoning_effort: string;
  started_at: string;
  finished_at: string | null;
  stop_reason: string | null;
  claims: RunClaim[];
  summary: RunSummary;
  cost: number;
  seconds: number;
  work_seconds: number;
}

export interface Measures {
  decision_accuracy: number;
  accuracy: number;
  cost_of_mistakes: number;
  straight_through: number;
  cost_per_claim: number;
  seconds_per_claim: number;
  grade: number | null;
  seconds: number;
  judge_cost: number;
}

export interface ScoredClaim {
  claim_id: string;
  copy_of: string;
  status: ClaimStatus;
  decision: Outcome["decision"];
  payout: number | null;
  reason: string | null;
  handler_decision: "approve" | "decline" | "refer";
  handler_payout: number;
  right: boolean;
  mistake_cost: number;
  cost: number;
  seconds: number;
  grade: number | null;
  letter: string | null;
  same_grounds: number | null;
  same_section: number | null;
  judge_cost: number;
}

// The judge's average grade from 0 (F) to 3 (A), or none when nothing was graded
export const gradeText = (grade: number | null) =>
  grade === null ? "Not graded" : `${grade.toFixed(2)} of 3`;

export const yesNo = (probability: number | null) => {
  if (probability === null) return "-";
  return probability >= 0.5 ? "Yes" : "No";
};

type RunFields = Omit<
  Run,
  "claims" | "summary" | "cost" | "seconds" | "work_seconds"
>;

export interface EvaluationRow extends RunFields {
  claims: number;
  measures: Measures;
}

export interface Evaluation extends RunFields {
  claims: ScoredClaim[];
  measures: Measures;
}

export const setLabels = {
  evaluation: "Evaluation set",
  held_out: "Held-out set",
} as const;

export const percent = (share: number) => `${String(Math.round(share * 100))}%`;

export interface DiffLine {
  kind: "added" | "removed" | "same";
  text: string;
}

export interface Configuration {
  version: number;
  instructions: string;
  model: string;
  reasoning_effort: string;
  reason: string;
  proposed_by: string;
  round_id: number | null;
  approved_by: string | null;
  approved_at: string | null;
  created_at: string;
  diff: DiffLine[];
  model_before: string | null;
  reasoning_effort_before: string | null;
  scores: HeldOutScores | null;
}

export interface HeldOutScores {
  runs: number;
  accuracy: number;
  grade: number | null;
  cost_per_claim: number;
  seconds_per_claim: number;
}

export type RoundStage =
  | "first_evaluations"
  | "improver_working"
  | "change_waiting"
  | "evaluations"
  | "verdict"
  | "recipe_waiting"
  | "finished"
  | "stopped";

export interface Proposal {
  kind: "change" | "recipe";
  args: Record<string, string>;
  diff: DiffLine[];
  model_before?: string;
  reasoning_effort_before?: string;
}

export interface Review {
  decision: "approve" | "reject";
  reason: string;
  handler_id: string;
  kind: "change" | "recipe";
  at: string;
}

export interface Round {
  round_id: number;
  status: "open" | "finished" | "stopped";
  stage: RoundStage;
  progress: string | null;
  recipe_version: number;
  version_tried: number | null;
  reason: string | null;
  before: HeldOutScores | null;
  after: HeldOutScores | null;
  kept: boolean | null;
  why: string | null;
  proposal: Proposal | null;
  reviews: Review[];
  started_by: string;
  started_at: string;
  finished_at: string | null;
  stop_reason: string | null;
  cost: number;
  spending_limit: number;
}

export interface ChartPoint {
  version: number;
  accuracy: number;
  grade: number | null;
  kept: boolean;
}

export interface Recipe {
  version: number;
  recipe: string;
  reason: string;
  proposed_by: string;
  approved_by: string | null;
  approved_at: string | null;
  created_at: string;
  diff: DiffLine[];
}

export interface Improvement {
  round: Round | null;
  rounds: Round[];
  chart: ChartPoint[];
  recipes: Recipe[];
  current_version: number;
  can_run: boolean;
}

export interface Configurations {
  current: number;
  model_name: string | null;
  versions: Configuration[];
}

export interface Margins {
  accuracy: number;
  grade: number;
  cost_per_claim: number;
  seconds_per_claim: number;
}

export interface SettingsValues {
  approval_limit: number;
  objectives: { accuracy: number; grade: number };
  noise: Margins;
  tolerance: Margins;
  spending_limit: number;
  claim_agents: number;
}

export interface ModelAllowed {
  model: string;
  reasoning_efforts: string[];
  input_price: number;
  output_price: number;
}

export interface Settings extends SettingsValues {
  settings_id: number;
  changed_by: string;
  changed_at: string;
  models_allowed: ModelAllowed[];
}

export interface Handler {
  handler_id: string;
  name: string;
}

let accessToken: string | null = null;

// The signed-in handler's token, sent with every request
export function setAccessToken(token: string | null) {
  accessToken = token;
}

function headers(): Record<string, string> {
  const sent: Record<string, string> = { "Content-Type": "application/json" };
  if (accessToken) sent.Authorization = `Bearer ${accessToken}`;
  return sent;
}

export async function getJson<T>(path: string): Promise<T> {
  const response = await fetch(path, { headers: headers() });
  if (!response.ok)
    throw new Error(`${path} returned ${String(response.status)}`);
  return (await response.json()) as T;
}

// Send a change, and give back the app's answer
export async function sendJson(
  method: "POST" | "PUT",
  path: string,
  body: object,
): Promise<unknown> {
  const response = await fetch(path, {
    method,
    headers: headers(),
    body: JSON.stringify(body),
  });
  if (!response.ok) {
    const answer = (await response.json()) as { detail?: unknown };
    throw new Error(
      typeof answer.detail === "string"
        ? answer.detail
        : `${path} returned ${String(response.status)}`,
    );
  }
  return response.json();
}

export const postJson = (path: string, body: object) =>
  sendJson("POST", path, body);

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
  sent_back: "Sent back",
  decided: "Decided",
  handler: "Left for a handler",
};

export const modelCost = (amount: number) =>
  amount.toLocaleString("en-US", {
    style: "currency",
    currency: "USD",
    minimumFractionDigits: 2,
    maximumFractionDigits: 4,
  });

export const duration = (seconds: number) => {
  const whole = Math.round(seconds);
  const minutes = Math.floor(whole / 60);
  return minutes
    ? `${String(minutes)}m ${String(whole % 60)}s`
    : `${String(whole)}s`;
};

export const decisionLabels = {
  approve: "Approved",
  decline: "Declined",
  refer: "Referred",
} as const;

export const stepLabels = {
  check: "Security check",
  tool: "Tool",
  lookup: "Lookup",
  memory_search: "Memory search",
  memory_save: "Saved to memory",
  note: "Handler's note",
  refusal: "Refused",
  reply: "Reply",
  error: "Error",
} as const;

// A refusal by the Gateway itself, rather than by the app or the context layer
export const GATEWAY_REFUSED = "The Gateway refused";

export const stepLabel = (step: Step) =>
  step.kind === "refusal" && step.text.startsWith(GATEWAY_REFUSED)
    ? "Refused by the Gateway"
    : stepLabels[step.kind];

export const label = (text: string) => {
  const words = text.replaceAll("_", " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
};
