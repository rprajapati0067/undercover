import { useState } from "react";
import {
  claimStatusLabels,
  label,
  money,
  postJson,
  stepLabels,
  type ClaimDetail,
  type Handler,
  type Step,
  when,
} from "./api";
import { useHandler } from "./handler";
import { PageHeader } from "./PageHeader";
import { usePoll } from "./usePoll";

function SignOff({
  claimId,
  onDone,
}: Readonly<{ claimId: string; onDone: () => void }>) {
  const handler = useHandler();
  const [failed, setFailed] = useState("");
  if (!handler.can_approve_over_limit)
    return (
      <p className="notice">
        This payout waits for a sign-off. You can't sign it off: only a handler
        who can approve payouts over the limit can.
      </p>
    );
  const signOff = () => {
    postJson(`/api/claims/${claimId}/signoff`, {})
      .then(onDone)
      .catch((error: unknown) => {
        setFailed(error instanceof Error ? error.message : "Not accepted");
      });
  };
  return (
    <div className="signoff">
      <button type="button" onClick={signOff}>
        Sign off payment as {handler.name}
      </button>
      {failed && (
        <p className="alert">The sign-off was not accepted: {failed}</p>
      )}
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
              <td className="number mono">{money(item.amount)}</td>
            </tr>
          ))}
          <tr>
            <th scope="row">Claimed</th>
            <td className="number mono">{money(details.amount_claimed)}</td>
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
  const toQueue = { href: "#/", label: "Back to the queue" };
  if (claim.failed && !claim.data)
    return (
      <>
        <PageHeader title={claimId} back={toQueue} />
        <p className="alert">
          There&apos;s no claim {claimId}, or the backend isn&apos;t running. Go
          back to the queue and choose one from the list.
        </p>
      </>
    );
  if (!claim.data)
    return (
      <>
        <PageHeader title={claimId} back={toQueue} />
        <p className="muted">Loading {claimId}…</p>
      </>
    );
  const reads = steps.data?.filter((s) => s.kind === "read") ?? [];
  return (
    <div className="claim">
      <PageHeader
        back={
          claim.data.evaluation_id === null
            ? toQueue
            : {
                href: `#/scoreboard/${String(claim.data.evaluation_id)}`,
                label: `Back to evaluation ${String(claim.data.evaluation_id)}`,
              }
        }
        title={
          <>
            <span className="mono">{claimId}</span>{" "}
            <span className={`pill status-${claim.data.status}`}>
              {claimStatusLabels[claim.data.status]}
            </span>
          </>
        }
        lead={
          claim.data.copy_of ? (
            <>
              A copy of <span className="mono">{claim.data.copy_of}</span> for
              evaluation {claim.data.evaluation_id}. Nobody signs off a copy; a
              payout held for sign-off counts as finished.
            </>
          ) : (
            "The claim as the customer sent it, the agent's decision and every step it took."
          )
        }
      />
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
                  <span className={`pill step-${s.kind}`}>
                    {stepLabels[s.kind]}
                  </span>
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
