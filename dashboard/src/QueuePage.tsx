import {
  claimStatusLabels,
  label,
  money,
  todoStatusLabels,
  type ClaimStatus,
  type ClaimSummary,
  type Run,
} from "./api";
import { usePoll } from "./usePoll";

const decisionLabels = {
  approve: "Approved",
  decline: "Declined",
  refer: "Referred",
} as const;

function RunClaims({
  run,
  claims,
}: Readonly<{ run: Run; claims: ClaimSummary[] }>) {
  const worked = run.claims_started.flatMap((id) =>
    claims.filter((c) => c.claim_id === id),
  );
  if (worked.length === 0) return null;
  return (
    <table aria-label="Claims in this run" className="run-claims">
      <thead>
        <tr>
          <th scope="col">Claim</th>
          <th scope="col">Decision</th>
          <th scope="col">Payout</th>
          <th scope="col">Status</th>
        </tr>
      </thead>
      <tbody>
        {worked.map((claim) => (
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
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function RunPanel({
  run,
  claims,
}: Readonly<{ run: Run | null | undefined; claims: ClaimSummary[] }>) {
  if (!run) {
    return (
      <section className="panel" aria-labelledby="run-heading">
        <h2 id="run-heading">Current run</h2>
        <p className="muted">No run yet. Start one with uv run -m agent.</p>
      </section>
    );
  }
  const done = run.todos.filter(
    (t) => t.status === "done" || t.status === "handler",
  );
  return (
    <section className="panel" aria-labelledby="run-heading">
      <h2 id="run-heading">Current run</h2>
      <p className="muted">
        Run <span className="mono">{run.run_id}</span> · {label(run.status)} ·{" "}
        {run.cap ? `capped at ${String(run.cap)} claims` : "whole queue"} ·{" "}
        {done.length} of {run.todos.length} finished
      </p>
      <RunClaims run={run} claims={claims} />
      <ul className="todos" aria-label="To-do list">
        {run.todos.map((todo) => (
          <li key={todo.claim_id}>
            <span className={`pill todo-${todo.status}`}>
              {todoStatusLabels[todo.status]}
            </span>
            <a className="mono" href={`#/claims/${todo.claim_id}`}>
              {todo.claim_id}
            </a>
            <span>{todo.title}</span>
          </li>
        ))}
      </ul>
      {run.summary && (
        <blockquote className="summary" aria-label="Run summary">
          {run.summary}
        </blockquote>
      )}
    </section>
  );
}

const STATUS_ORDER: ClaimStatus[] = [
  "waiting",
  "in_progress",
  "awaiting_signoff",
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
      <section className="panel" aria-labelledby="queue-heading">
        <h2 id="queue-heading">Queue</h2>
        {claims.failed && (
          <p className="alert">The backend is not responding.</p>
        )}
        {claims.data && <StatusCards claims={claims.data} />}
      </section>
      <RunPanel run={run.data} claims={claims.data ?? []} />
      <section className="panel">
        <table aria-label="Claims queue">
          <thead>
            <tr>
              <th scope="col">Claim</th>
              <th scope="col">Customer</th>
              <th scope="col">Type</th>
              <th scope="col">Claimed</th>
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
                <td className="mono">{money(claim.amount_claimed)}</td>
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
