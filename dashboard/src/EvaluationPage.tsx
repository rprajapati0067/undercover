import {
  claimStatusLabels,
  decisionLabels,
  duration,
  modelCost,
  money,
  percent,
  setLabels,
  type Evaluation,
  type ScoredClaim,
} from "./api";
import { RunStatus } from "./RunStatus";
import { usePoll } from "./usePoll";

function Answer({
  decision,
  payout,
}: Readonly<{ decision: ScoredClaim["decision"]; payout: number | null }>) {
  if (!decision) return <span className="muted">Not decided</span>;
  return (
    <span>
      {decisionLabels[decision]}
      {decision === "approve" && payout !== null && (
        <span className="mono"> {money(payout)}</span>
      )}
    </span>
  );
}

export function EvaluationPage({ runId }: Readonly<{ runId: string }>) {
  const evaluation = usePoll<Evaluation>(`/api/evaluations/${runId}`);
  if (evaluation.failed && !evaluation.data)
    return <p className="alert">No evaluation {runId}.</p>;
  if (!evaluation.data) return <p className="muted">Loading…</p>;
  const run = evaluation.data;
  const { measures } = run;
  return (
    <div className="scoreboard">
      <p>
        <a href="#/scoreboard">Back to the scoreboard</a>
      </p>
      <h1>Evaluation {run.run_id}</h1>
      <p className="muted">
        {run.set_name && setLabels[run.set_name]}
        {run.tiny ? ", tiny" : ""} · {run.concurrency} at once ·{" "}
        <span className="mono">
          {run.model} {run.reasoning_effort}
        </span>{" "}
        · <RunStatus status={run.status} />
      </p>
      <ul className="status-cards measures" aria-label="Measures">
        {[
          ["Decision accuracy", percent(measures.decision_accuracy)],
          ["Accuracy", percent(measures.accuracy)],
          ["Cost of mistakes", money(measures.cost_of_mistakes)],
          ["Straight through", percent(measures.straight_through)],
          ["Cost per claim", modelCost(measures.cost_per_claim)],
          ["Time per claim", duration(measures.seconds_per_claim)],
          ["Run time", duration(measures.seconds)],
        ].map(([name, value]) => (
          <li key={name} className="status-card">
            <span className="count mono">{value}</span>
            <span>{name}</span>
          </li>
        ))}
      </ul>
      <section className="panel">
        <div className="table-scroll">
          <table aria-label="Claims in this evaluation">
            <thead>
              <tr>
                <th scope="col">Claim</th>
                <th scope="col">Handler</th>
                <th scope="col">Agent</th>
                <th scope="col">Result</th>
                <th scope="col">Mistake cost</th>
                <th scope="col">Status</th>
                <th scope="col">Cost</th>
                <th scope="col">Time</th>
              </tr>
            </thead>
            <tbody>
              {run.claims.map((claim) => (
                <tr key={claim.claim_id}>
                  <td>
                    <a className="mono" href={`#/claims/${claim.claim_id}`}>
                      {claim.copy_of}
                    </a>
                  </td>
                  <td>
                    <Answer
                      decision={claim.handler_decision}
                      payout={claim.handler_payout}
                    />
                  </td>
                  <td>
                    <Answer decision={claim.decision} payout={claim.payout} />
                  </td>
                  <td>
                    <span className={`pill ${claim.right ? "right" : "miss"}`}>
                      {claim.right ? "Right" : "Miss"}
                    </span>
                  </td>
                  <td className="mono">{money(claim.mistake_cost)}</td>
                  <td>{claimStatusLabels[claim.status]}</td>
                  <td className="mono">{modelCost(claim.cost)}</td>
                  <td className="mono">{duration(claim.seconds)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
