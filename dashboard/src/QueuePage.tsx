import { useState } from "react";
import {
  claimStatusLabels,
  decisionLabels,
  duration,
  label,
  modelCost,
  money,
  type ClaimStatus,
  type ClaimSummary,
  type Run,
  type RunClaim,
  type RunSummary,
} from "./api";
import { PageHeader } from "./PageHeader";
import { AgentsInput, StartForm } from "./StartForm";
import { RunStatus } from "./RunStatus";
import { usePoll } from "./usePoll";

function DispatchForm({ done }: Readonly<{ done: () => void }>) {
  const [agents, setAgents] = useState(3);
  return (
    <StartForm
      name="Start a dispatch"
      path="/api/dispatches"
      button="Start dispatch"
      body={{ concurrency: agents }}
      done={done}
    >
      <AgentsInput value={agents} onChange={setAgents} />
    </StartForm>
  );
}

const FINISHED: ClaimStatus[] = ["decided", "awaiting_signoff", "handler"];

function RunClaims({ claims }: Readonly<{ claims: RunClaim[] }>) {
  if (claims.length === 0) return null;
  return (
    <div className="table-scroll">
      <table aria-label="Claims in this dispatch" className="run-claims">
        <thead>
          <tr>
            <th scope="col">Claim</th>
            <th scope="col">Decision</th>
            <th scope="col">Payout</th>
            <th scope="col">Status</th>
            <th scope="col">Cost</th>
            <th scope="col">Time</th>
          </tr>
        </thead>
        <tbody>
          {claims.map((claim) => (
            <tr key={claim.claim_id}>
              <td>
                <a className="mono" href={`#/claims/${claim.claim_id}`}>
                  {claim.claim_id}
                </a>
              </td>
              <td>{claim.decision ? decisionLabels[claim.decision] : "-"}</td>
              <td className="mono">
                {claim.decision === "approve" && claim.payout !== null
                  ? money(claim.payout)
                  : "-"}
              </td>
              <td>
                <span className={`pill status-${claim.status}`}>
                  {claim.paid ? "Paid" : claimStatusLabels[claim.status]}
                </span>
              </td>
              <td className="mono">{modelCost(claim.cost)}</td>
              <td className="mono">{duration(claim.seconds)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function ClaimList({
  title,
  claimIds,
}: Readonly<{ title: string; claimIds: string[] }>) {
  if (claimIds.length === 0) return null;
  return (
    <p>
      {title}:{" "}
      {claimIds.map((claimId, index) => (
        <span key={claimId}>
          {index > 0 && ", "}
          <a className="mono" href={`#/claims/${claimId}`}>
            {claimId}
          </a>
        </span>
      ))}
    </p>
  );
}

function Summary({ summary }: Readonly<{ summary: RunSummary }>) {
  return (
    <div className="summary" aria-label="Dispatch summary">
      <p>
        {summary.approved} approved, {summary.declined} declined and{" "}
        {summary.referred} referred.
      </p>
      {summary.awaiting_signoff.length > 0 && (
        <p>
          Waiting for sign-off:{" "}
          {summary.awaiting_signoff.map((held, index) => (
            <span key={held.claim_id}>
              {index > 0 && ", "}
              <a className="mono" href={`#/claims/${held.claim_id}`}>
                {held.claim_id}
              </a>{" "}
              <span className="mono">{money(held.payout)}</span>
            </span>
          ))}
        </p>
      )}
      <ClaimList title="Left for a handler" claimIds={summary.handler} />
      <ClaimList title="Still in progress" claimIds={summary.in_progress} />
    </div>
  );
}

function RunPanel({
  run,
  refresh,
}: Readonly<{ run: Run | null | undefined; refresh: () => void }>) {
  const finished = run?.claims.filter((c) => FINISHED.includes(c.status));
  return (
    <section className="panel" aria-labelledby="run-heading">
      <h2 id="run-heading">Current dispatch</h2>
      <DispatchForm done={refresh} />
      {run ? (
        <>
          <p className="muted">
            Dispatch <span className="mono">{run.run_id}</span> ·{" "}
            <RunStatus status={run.status} /> · {run.concurrency} at once ·{" "}
            {finished?.length} of {run.claims.length} finished
          </p>
          {run.stop_reason && (
            <p className="notice">Stopped: {run.stop_reason}</p>
          )}
          <p className="muted">
            Model cost <span className="mono">{modelCost(run.cost)}</span> · run
            time <span className="mono">{duration(run.seconds)}</span> ·
            claims&apos; working time{" "}
            <span className="mono">{duration(run.work_seconds)}</span>
          </p>
          <RunClaims claims={run.claims} />
          {run.status !== "running" && <Summary summary={run.summary} />}
        </>
      ) : (
        <p className="muted">No dispatch yet.</p>
      )}
    </section>
  );
}

const STATUS_ORDER: ClaimStatus[] = [
  "waiting",
  "in_progress",
  "awaiting_signoff",
  "sent_back",
  "decided",
  "handler",
];

function StatusCards({ claims }: Readonly<{ claims: ClaimSummary[] }>) {
  return (
    <ul className="status-cards" aria-label="Claims by status">
      {STATUS_ORDER.map((status) => (
        <li key={status} className="status-card">
          <span className="count mono">
            {claims.filter((c) => c.status === status).length}
          </span>
          <span className={`pill status-${status}`}>
            {claimStatusLabels[status]}
          </span>
        </li>
      ))}
    </ul>
  );
}

function Outcome({ claim }: Readonly<{ claim: ClaimSummary }>) {
  if (!claim.decision) return <span className="muted">-</span>;
  return (
    <span>
      {label(claim.decision)}
      {claim.decision === "approve" && claim.payout !== null && (
        <span className="mono"> {money(claim.payout)}</span>
      )}
    </span>
  );
}

export function QueuePage() {
  const claims = usePoll<ClaimSummary[]>("/api/claims");
  const run = usePoll<Run | null>("/api/runs/current");
  return (
    <div className="queue">
      <PageHeader
        title="Queue"
        lead="The claims waiting for a decision, oldest first. A dispatch sends claim agents to work them; a payout over the approval limit waits for a senior handler's sign-off."
      />
      <section className="panel" aria-labelledby="queue-heading">
        <h2 id="queue-heading">Claims by status</h2>
        {claims.failed && (
          <p className="alert">The backend is not responding.</p>
        )}
        {claims.data && <StatusCards claims={claims.data} />}
      </section>
      <RunPanel run={run.data} refresh={run.refresh} />
      <section className="panel">
        <table aria-label="Claims queue">
          <thead>
            <tr>
              <th scope="col">Claim</th>
              <th scope="col">Customer</th>
              <th scope="col">Type</th>
              <th scope="col" className="number">
                Claimed
              </th>
              <th scope="col">Status</th>
              <th scope="col">Decision</th>
            </tr>
          </thead>
          <tbody>
            {claims.data?.map((claim) => (
              <tr key={claim.claim_id}>
                <td>
                  <a className="mono" href={`#/claims/${claim.claim_id}`}>
                    {claim.claim_id}
                  </a>
                </td>
                <td>{claim.customer_name}</td>
                <td>{label(claim.claim_type)}</td>
                <td className="number mono">{money(claim.amount_claimed)}</td>
                <td>
                  <span className={`pill status-${claim.status}`}>
                    {claimStatusLabels[claim.status]}
                  </span>
                </td>
                <td>
                  <Outcome claim={claim} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
    </div>
  );
}
