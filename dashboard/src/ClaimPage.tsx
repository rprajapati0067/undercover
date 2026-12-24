import { useState } from "react";
import {
  claimStatusLabels,
  label,
  money,
  postJson,
  type ClaimDetail,
  type Handler,
  type Step,
  when,
} from "./api";
import { usePoll } from "./usePoll";

function SignOff({
  claimId,
  onDone,
}: Readonly<{ claimId: string; onDone: () => void }>) {
  const handlers = usePoll<Handler[]>("/api/handlers");
  const [handlerId, setHandlerId] = useState("");
  const [failed, setFailed] = useState(false);
  const signOff = () => {
    postJson(`/api/claims/${claimId}/signoff`, { handler_id: handlerId })
      .then(onDone)
      .catch(() => {
        setFailed(true);
      });
  };
  return (
    <div className="signoff">
      <label>
        Handler{" "}
        <select
          value={handlerId}
          onChange={(event) => {
            setHandlerId(event.target.value);
          }}
        >
          <option value="">Choose a handler</option>
          {handlers.data?.map((h) => (
            <option key={h.handler_id} value={h.handler_id}>
              {h.name}
            </option>
          ))}
        </select>
      </label>
      <button type="button" disabled={!handlerId} onClick={signOff}>
        Sign off payment
      </button>
      {failed && <p className="alert">The sign-off was not accepted.</p>}
    </div>
  );
}

function Payment({ claim }: Readonly<{ claim: ClaimDetail }>) {
  const handlers = usePoll<Handler[]>("/api/handlers");
  const handler =
    handlers.data?.find((h) => h.handler_id === claim.signed_off_by)?.name ??
    claim.signed_off_by;
  return (
    <>
      {claim.signed_off_at && (
        <p className="muted">
          Signed off by {handler} on {when(claim.signed_off_at)}
        </p>
      )}
      <p className="muted">
        {claim.paid_at ? `Paid on ${when(claim.paid_at)}` : "Not paid yet"}
      </p>
    </>
  );
}

function Decision({
  claim,
  onSignedOff,
}: Readonly<{
  claim: ClaimDetail;
  onSignedOff: () => void;
}>) {
  if (!claim.decision) {
    return (
      <p className="muted">
        No decision yet.
        {claim.error && ` Last attempt failed: ${claim.error}`}
      </p>
    );
  }
  return (
    <>
      <p className="decision">
        {label(claim.decision)}
        {claim.decision === "approve" && claim.payout !== null && (
          <span className="mono"> {money(claim.payout)}</span>
        )}
      </p>
      <p>{claim.reason}</p>
      <p className="muted">Policy section: {claim.section}</p>
      {claim.decision === "approve" && <Payment claim={claim} />}
      {claim.status === "awaiting_signoff" && claim.evaluation_id === null && (
        <SignOff claimId={claim.claim_id} onDone={onSignedOff} />
      )}
    </>
  );
}

function ClaimFacts({ claim }: Readonly<{ claim: ClaimDetail }>) {
  const { claim: details, policy } = claim;
  return (
    <section className="panel" aria-labelledby="facts-heading">
      <h2 id="facts-heading">The claim</h2>
      <p className="muted">
        {claim.customer.name} · {label(details.claim_type)} ·{" "}
        {details.incident_location} on {details.incident_date} · policy{" "}
        <span className="mono">{policy.policy_id}</span>, {label(policy.plan)}{" "}
        plan
        {policy.add_ons.length > 0 &&
          ` with ${policy.add_ons.map(label).join(", ")}`}
      </p>
      <p>{details.story}</p>
      <table>
        <tbody>
          {details.items.map((item) => (
            <tr key={item.description}>
              <td>{item.description}</td>
              <td className="mono">{money(item.amount)}</td>
            </tr>
          ))}
          <tr>
            <th scope="row">Claimed</th>
            <td className="mono">{money(details.amount_claimed)}</td>
          </tr>
        </tbody>
      </table>
      <h3>Documents</h3>
      {details.documents.map((document) => (
        <details key={document.name}>
          <summary>{document.name}</summary>
          <p>{document.content}</p>
        </details>
      ))}
    </section>
  );
}

export function ClaimPage({ claimId }: Readonly<{ claimId: string }>) {
  const claim = usePoll<ClaimDetail>(`/api/claims/${claimId}`);
  const steps = usePoll<Step[]>(`/api/claims/${claimId}/steps`);
  if (claim.failed && !claim.data)
    return <p className="alert">No claim {claimId}.</p>;
  if (!claim.data) return <p className="muted">Loading {claimId}…</p>;
  const reads = steps.data?.filter((s) => s.kind === "read") ?? [];
  return (
    <div className="claim">
      <p>
        {claim.data.evaluation_id === null ? (
          <a href="#/">Back to the queue</a>
        ) : (
          <a href={`#/scoreboard/${String(claim.data.evaluation_id)}`}>
            Back to evaluation {claim.data.evaluation_id}
          </a>
        )}
      </p>
      <h1>
        <span className="mono">{claimId}</span>{" "}
        <span className={`pill status-${claim.data.status}`}>
          {claimStatusLabels[claim.data.status]}
        </span>
      </h1>
      {claim.data.copy_of && (
        <p className="muted">
          A copy of <span className="mono">{claim.data.copy_of}</span> for
          evaluation {claim.data.evaluation_id}. Nobody signs off a copy; a
          payout held for sign-off counts as finished.
        </p>
      )}
      <div className="columns">
        <div>
          <section className="panel" aria-labelledby="decision-heading">
            <h2 id="decision-heading">Decision</h2>
            <Decision claim={claim.data} onSignedOff={claim.refresh} />
          </section>
          <ClaimFacts claim={claim.data} />
        </div>
        <div>
          <section className="panel" aria-labelledby="reads-heading">
            <h2 id="reads-heading">Sections read</h2>
            {reads.length === 0 && <p className="muted">None yet.</p>}
            <ul aria-labelledby="reads-heading">
              {reads.map((s) => (
                <li key={s.step_id}>{s.text}</li>
              ))}
            </ul>
          </section>
          <section className="panel" aria-labelledby="steps-heading">
            <h2 id="steps-heading">Steps</h2>
            {steps.data?.length === 0 && <p className="muted">None yet.</p>}
            <ol className="steps" aria-labelledby="steps-heading">
              {steps.data?.map((s) => (
                <li key={s.step_id}>
                  <span className={`pill step-${s.kind}`}>{label(s.kind)}</span>
                  <span className="step-text">{s.text}</span>
                </li>
              ))}
            </ol>
          </section>
        </div>
      </div>
    </div>
  );
}
