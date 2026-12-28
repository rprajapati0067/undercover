import { useState } from "react";
import {
  label,
  money,
  postJson,
  type ClaimDetail,
  type SentBackDecision,
  when,
} from "./api";
import { useHandler } from "./handler";

export const NOTE_LENGTH = 1000;

const reasonOf = (error: unknown) =>
  error instanceof Error ? error.message : "Not accepted";

// A senior handler's answer to a large approval: sign it off, which pays it, or
// send it back to the agent with a note saying what to look at again.
export function Review({
  claimId,
  onDone,
}: Readonly<{ claimId: string; onDone: () => void }>) {
  const handler = useHandler();
  const [note, setNote] = useState("");
  const [failed, setFailed] = useState("");
  if (!handler.can_approve_over_limit)
    return (
      <p className="notice">
        This payout waits for a sign-off. You can't sign it off or send it back:
        only a handler who can approve payouts over the limit can.
      </p>
    );
  const answer = (path: string, body: object, what: string) => {
    postJson(`/api/claims/${claimId}/${path}`, body)
      .then(onDone)
      .catch((error: unknown) => {
        setFailed(`The ${what} was not accepted: ${reasonOf(error)}`);
      });
  };
  return (
    <form
      className="review"
      onSubmit={(event) => {
        event.preventDefault();
        answer("sendback", { note: note.trim() }, "send back");
      }}
    >
      <div className="signoff">
        <button
          type="button"
          onClick={() => {
            answer("signoff", {}, "sign-off");
          }}
        >
          Sign off payment as {handler.name}
        </button>
      </div>
      <label className="field">
        <span>Or send it back to the agent: what should it look at again?</span>
        <textarea
          value={note}
          rows={3}
          maxLength={NOTE_LENGTH}
          onChange={(event) => {
            setNote(event.target.value);
          }}
        />
      </label>
      <p className="muted">
        {note.length} of {NOTE_LENGTH.toLocaleString("en-US")} characters
      </p>
      <button type="submit" className="secondary" disabled={!note.trim()}>
        Send back
      </button>
      {failed && <p className="alert">{failed}</p>}
    </form>
  );
}

function SentBackItem({ sent }: Readonly<{ sent: SentBackDecision }>) {
  return (
    <li>
      <p>
        <strong>{label(sent.decision)}</strong>
        {sent.payout !== null && sent.decision === "approve" && (
          <span className="mono"> {money(sent.payout)}</span>
        )}
        , decided by {sent.decided_by}
        {sent.decided_at && ` on ${when(sent.decided_at)}`}
      </p>
      <p>{sent.reason}</p>
      <p className="muted">
        Sent back by {sent.sent_back_by_name} on {when(sent.sent_back_at)}
      </p>
      <blockquote>{sent.note}</blockquote>
    </li>
  );
}

// The decisions a senior handler sent back, oldest first, each with its note
export function SentBack({ claim }: Readonly<{ claim: ClaimDetail }>) {
  if (claim.sent_back.length === 0) return null;
  return (
    <section className="panel" aria-labelledby="sent-back-heading">
      <h2 id="sent-back-heading">Sent back</h2>
      {claim.status === "sent_back" && (
        <p className="notice">
          Sent back to the agent. It decides the claim again as soon as it takes
          it, or the next dispatch does.
        </p>
      )}
      <ol className="sent-back" aria-labelledby="sent-back-heading">
        {claim.sent_back.map((sent) => (
          <SentBackItem key={sent.sent_back_id} sent={sent} />
        ))}
      </ol>
    </section>
  );
}
