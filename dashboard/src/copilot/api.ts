// The Copilot's conversations as the app keeps them, and the calls that start a turn
import { getJson, postJson, setAccessToken } from "../api";
import { supabase } from "../supabase";

export type StepKind =
  "claims" | "customers" | "context" | "work" | "memory" | "action";

export interface SourceFile {
  file: string;
  system?: string;
  owner?: string;
  reviewed?: string;
}

export interface CopilotStep {
  step_id: number;
  turn_id: number;
  tool: string;
  kind: StepKind;
  main_input: string;
  state: "working" | "done" | "refused" | "failed";
  asked: string;
  answer: string | null;
  source: { looked_up: string; files: SourceFile[] } | null;
  started_at: string;
  seconds: number | null;
}

export interface ConfirmationCard {
  claim_id: string;
  customer: string;
  amount: number;
  reason: string;
}

export type TurnStatus = "working" | "waiting" | "done" | "failed" | "stopped";

export interface CopilotTurn {
  turn_id: number;
  conversation_id: string;
  question: string;
  status: TurnStatus;
  answer: string | null;
  model_calls: number;
  cost: number;
  card: ConfirmationCard | null;
  confirmed: string | null;
  error: string | null;
  started_at: string;
  answered_at: string | null;
  ended_at: string | null;
  steps: CopilotStep[];
}

export interface Conversation {
  conversation_id: string;
  handler_id: string;
  title: string;
  started_at: string;
}

export interface ConversationDetail extends Conversation {
  turns: CopilotTurn[];
}

interface Started {
  conversation_id: string;
  turn_id: number;
}

const CONVERSATIONS = "/api/copilot/conversations";
const RENEW_WITHIN_MS = 20 * 60 * 1000; // a Supabase sign-in lasts an hour

// Renew the handler's sign-in when less than 20 minutes are left on it, so the
// Copilot's work on a turn never outlives it
export async function freshSignIn(): Promise<void> {
  const { data } = await supabase.auth.getSession();
  const expiresAt = data.session?.expires_at;
  if (
    expiresAt === undefined ||
    expiresAt * 1000 - Date.now() >= RENEW_WITHIN_MS
  )
    return;
  const renewed = await supabase.auth.refreshSession();
  const token = renewed.data.session?.access_token;
  if (token) setAccessToken(token);
}

export const listConversations = () => getJson<Conversation[]>(CONVERSATIONS);

export const getConversation = (conversationId: string) =>
  getJson<ConversationDetail>(`${CONVERSATIONS}/${conversationId}`);

export async function ask(
  conversationId: string | null,
  question: string,
): Promise<Started> {
  await freshSignIn();
  const path =
    conversationId === null
      ? CONVERSATIONS
      : `${CONVERSATIONS}/${conversationId}/messages`;
  return (await postJson(path, { question })) as Started;
}

export async function answerConfirmation(
  conversationId: string,
  answer: "sign_off" | "cancel",
): Promise<void> {
  await freshSignIn();
  await postJson(`${CONVERSATIONS}/${conversationId}/confirmation`, { answer });
}

// A tool's own name, without the Gateway's prefix for its target
export const toolName = (tool: string) => tool.replace(/^.*___/, "");

// Seconds between two instants, or until now
export const secondsBetween = (from: string, to?: string | null) =>
  Math.max(0, ((to ? Date.parse(to) : Date.now()) - Date.parse(from)) / 1000);

// Whether a turn is still in the Copilot's hands
export const isWorking = (turn: CopilotTurn | undefined) =>
  turn?.status === "working";

// Each claim id in an answer, as a link to the claim's page
const CLAIM_ID = /(?<![[\w/-])(CLM-\d{4,})(?![\w\]-])/g;

export const linkClaims = (text: string) =>
  text.replace(CLAIM_ID, "[$1](#/claims/$1)");

export const KIND_LABELS: Record<StepKind, string> = {
  claims: "Claims",
  customers: "Customers and policies",
  context: "Context layer",
  work: "The agent's work",
  memory: "Memory",
  action: "Action",
};

export const POLL_MS = 1000; // while a turn works

export const SUGGESTIONS = [
  "What needs me in the queue?",
  "Work the queue and tell me what needs me",
  "Are we meeting the success criteria we agreed?",
];
