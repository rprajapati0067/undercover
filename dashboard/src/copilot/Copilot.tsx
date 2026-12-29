// The UnderCover Copilot, in a sidebar on every signed-in page: the handler's
// conversations, each turn's steps as they happen, the confirmation before a
// sign-off, and the answers
import { useCallback, useEffect, useState } from "react";
import { modelCost, money } from "../api";
import type { SignedInHandler } from "../handler";
import { Answer } from "./Answer";
import {
  answerConfirmation,
  ask,
  type ConfirmationCard,
  type Conversation,
  type ConversationDetail,
  type CopilotTurn,
  getConversation,
  isWorking,
  listConversations,
  POLL_MS,
  SUGGESTIONS,
  secondsBetween,
} from "./api";
import { CloseIcon, CopilotIcon } from "./Icons";
import { StepCard } from "./StepCard";

const conversationKey = (handlerId: string) =>
  `undercover-copilot-conversation-${handlerId}`;

function useConversation(conversationId: string | null, busy: boolean) {
  const [detail, setDetail] = useState<ConversationDetail>();
  const [failed, setFailed] = useState(false);
  const [tick, setTick] = useState(0);
  const reload = useCallback(() => {
    setTick((n) => n + 1);
  }, []);
  useEffect(() => {
    if (conversationId === null) return;
    let live = true;
    const load = () => {
      getConversation(conversationId)
        .then((value) => {
          if (live) {
            setDetail(value);
            setFailed(false);
          }
        })
        .catch(() => {
          if (live) setFailed(true);
        });
    };
    load();
    const timer = busy ? setInterval(load, POLL_MS) : undefined;
    return () => {
      live = false;
      clearInterval(timer);
    };
  }, [conversationId, busy, tick]);
  const shown =
    conversationId !== null && detail?.conversation_id === conversationId
      ? detail
      : undefined;
  return { detail: shown, failed, reload };
}

function Greeting({
  handler,
  onPick,
}: Readonly<{ handler: SignedInHandler; onPick: (question: string) => void }>) {
  const firstName = handler.name.split(" ")[0];
  return (
    <div className="greeting">
      <p className="greeting-hello">
        Hello, {firstName}. What can I help with?
      </p>
      <ul className="suggestions">
        {SUGGESTIONS.map((question) => (
          <li key={question}>
            <button
              type="button"
              className="secondary"
              onClick={() => {
                onPick(question);
              }}
            >
              {question}
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

function Confirmation({
  card,
  onAnswer,
}: Readonly<{
  card: ConfirmationCard;
  onAnswer: (answer: "sign_off" | "cancel") => void;
}>) {
  return (
    <section className="confirmation" aria-label="Confirm the sign-off">
      <h3>Sign off and pay this claim?</h3>
      <dl>
        <dt>Claim</dt>
        <dd>
          <a className="mono" href={`#/claims/${card.claim_id}`}>
            {card.claim_id}
          </a>
        </dd>
        <dt>Customer</dt>
        <dd>{card.customer}</dd>
        <dt>Amount</dt>
        <dd className="mono">{money(card.amount)}</dd>
        <dt>Agent's reason</dt>
        <dd>{card.reason}</dd>
      </dl>
      <div className="actions">
        <button
          type="button"
          onClick={() => {
            onAnswer("sign_off");
          }}
        >
          Sign off and pay
        </button>
        <button
          type="button"
          className="secondary"
          onClick={() => {
            onAnswer("cancel");
          }}
        >
          Cancel
        </button>
      </div>
    </section>
  );
}

const STOPPED =
  "This turn stopped before it finished. Send a new message to carry on.";

function Turn({
  turn,
  onAnswer,
}: Readonly<{
  turn: CopilotTurn;
  onAnswer: (answer: "sign_off" | "cancel") => void;
}>) {
  const plural = turn.model_calls === 1 ? "" : "s";
  return (
    <li className="turn">
      <p className="message mine">{turn.question}</p>
      {turn.steps.length > 0 && (
        <ol className="copilot-steps" aria-label="Steps">
          {turn.steps.map((step) => (
            <StepCard key={step.step_id} step={step} />
          ))}
        </ol>
      )}
      {turn.status === "working" && (
        <p className="working" role="status">
          <span className="spinner" aria-hidden="true" /> Working…
        </p>
      )}
      {turn.status === "waiting" && turn.card && (
        <Confirmation card={turn.card} onAnswer={onAnswer} />
      )}
      {turn.status === "done" && turn.answer !== null && (
        <div className="message theirs">
          <Answer text={turn.answer} />
          <p className="small-print">
            {turn.model_calls} model call{plural} · {modelCost(turn.cost)} ·{" "}
            {secondsBetween(turn.started_at, turn.ended_at).toFixed(0)}s
          </p>
        </div>
      )}
      {turn.status === "failed" && (
        <p className="message theirs turn-failed" role="alert">
          Something went wrong: {turn.error}
        </p>
      )}
      {turn.status === "stopped" && (
        <p className="message theirs turn-failed" role="alert">
          {STOPPED}
        </p>
      )}
    </li>
  );
}

function Earlier({
  conversations,
  onOpen,
}: Readonly<{
  conversations: Conversation[];
  onOpen: (conversationId: string) => void;
}>) {
  if (conversations.length === 0) return null;
  return (
    <details className="earlier">
      <summary>Earlier conversations</summary>
      <ul>
        {conversations.map((c) => (
          <li key={c.conversation_id}>
            <button
              type="button"
              className="link"
              onClick={() => {
                onOpen(c.conversation_id);
              }}
            >
              {c.title}
            </button>
          </li>
        ))}
      </ul>
    </details>
  );
}

function placeholder(waiting: boolean, working: boolean) {
  if (waiting) return "Answer the confirmation first";
  if (working) return "The Copilot is working…";
  return "Ask the Copilot";
}

export function Copilot({
  handler,
  onClose,
}: Readonly<{ handler: SignedInHandler; onClose: () => void }>) {
  const key = conversationKey(handler.handler_id);
  const [conversationId, setConversationId] = useState<string | null>(() =>
    localStorage.getItem(key),
  );
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [draft, setDraft] = useState("");
  const [sending, setSending] = useState(false);
  const [problem, setProblem] = useState<string>();
  const [lastTurn, setLastTurn] = useState<CopilotTurn>();
  const busy = sending || isWorking(lastTurn);
  const { detail, reload } = useConversation(conversationId, busy);
  const turns = detail?.turns ?? [];
  const latest = turns.at(-1);
  if (latest !== lastTurn) setLastTurn(latest);
  const waiting = latest?.status === "waiting";

  const refreshList = useCallback(() => {
    listConversations()
      .then(setConversations)
      .catch(() => {
        setConversations([]);
      });
  }, []);
  useEffect(refreshList, [refreshList]);

  const open = (id: string | null) => {
    if (id === null) localStorage.removeItem(key);
    else localStorage.setItem(key, id);
    setConversationId(id);
    setProblem(undefined);
  };

  const send = (question: string) => {
    const text = question.trim();
    if (!text || busy || waiting) return;
    setSending(true);
    setProblem(undefined);
    ask(conversationId, text)
      .then((started) => {
        setDraft("");
        if (started.conversation_id !== conversationId) {
          open(started.conversation_id);
          refreshList();
        } else reload();
      })
      .catch((error: unknown) => {
        setProblem(error instanceof Error ? error.message : String(error));
      })
      .finally(() => {
        setSending(false);
      });
  };

  const answer = (choice: "sign_off" | "cancel") => {
    if (conversationId === null) return;
    setSending(true);
    answerConfirmation(conversationId, choice)
      .then(reload)
      .catch((error: unknown) => {
        setProblem(error instanceof Error ? error.message : String(error));
      })
      .finally(() => {
        setSending(false);
      });
  };

  return (
    <aside className="copilot" aria-label="Copilot">
      <header className="copilot-top">
        <h2>
          <CopilotIcon /> Copilot
        </h2>
        <button
          type="button"
          className="secondary"
          onClick={() => {
            open(null);
          }}
        >
          New conversation
        </button>
        <button
          type="button"
          className="icon-button"
          aria-label="Collapse the Copilot"
          onClick={onClose}
        >
          <CloseIcon />
        </button>
      </header>
      <Earlier conversations={conversations} onOpen={open} />
      <div className="copilot-body">
        {turns.length === 0 ? (
          <Greeting handler={handler} onPick={send} />
        ) : (
          <ol className="turns">
            {turns.map((turn) => (
              <Turn key={turn.turn_id} turn={turn} onAnswer={answer} />
            ))}
          </ol>
        )}
      </div>
      <footer className="copilot-foot">
        {problem && (
          <p className="alert" role="alert">
            {problem}
          </p>
        )}
        <textarea
          aria-label="Ask the Copilot"
          placeholder={placeholder(waiting, busy)}
          value={draft}
          rows={2}
          disabled={busy || waiting}
          onChange={(event) => {
            setDraft(event.target.value);
          }}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey) {
              event.preventDefault();
              send(draft);
            }
          }}
        />
        <p className="muted signed-in-as">Signed in as {handler.name}</p>
      </footer>
    </aside>
  );
}

export function CopilotTab({ onOpen }: Readonly<{ onOpen: () => void }>) {
  return (
    <button
      type="button"
      className="copilot-tab"
      aria-label="Open the Copilot"
      onClick={onOpen}
    >
      <CopilotIcon />
    </button>
  );
}
