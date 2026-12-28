import {
  claimStatusLabels,
  decisionLabels,
  duration,
  gradeText,
  modelCost,
  money,
  percent,
  setLabels,
  yesNo,
  type Evaluation,
  type ScoredClaim,
} from "./api";
import { PageHeader } from "./PageHeader";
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
  const back = { href: "#/scoreboard", label: "Back to the scoreboard" };
  if (evaluation.failed && !evaluation.data)
    return (
      <>
        <PageHeader title={`Evaluation ${runId}`} back={back} />
        <p className="alert">
          There&apos;s no evaluation {runId}, or the backend isn&apos;t running.
          Go back to the scoreboard and choose one from the list.
        </p>
      </>
    );
  if (!evaluation.data)
    return (
      <>
        <PageHeader title={`Evaluation ${runId}`} back={back} />
        <p className="muted">Loading the evaluation…</p>
      </>
    );
  const run = evaluation.data;
  const { measures } = run;
  return (
    <div className="scoreboard">
      <PageHeader
        title={`Evaluation ${String(run.run_id)}`}
        back={back}
        lead={
          <>
            {run.set_name && setLabels[run.set_name]}
            {run.tiny ? ", tiny" : ""} · {run.concurrency} at once ·{" "}
            <span className="mono">
              {run.model} {run.reasoning_effort}
            </span>{" "}
            · <RunStatus status={run.status} />
          </>
        }
      />
      {run.stop_reason && <p className="notice">Stopped: {run.stop_reason}</p>}
      <section className="panel">
        <ul className="status-cards measures" aria-label="Measures">
          {[
            ["Decision accuracy", percent(measures.decision_accuracy)],
            ["Accuracy", percent(measures.accuracy)],
            ["Grade", gradeText(measures.grade)],
            ["Cost of mistakes", money(measures.cost_of_mistakes)],
            ["Straight through", percent(measures.straight_through)],
            ["Cost per claim", modelCost(measures.cost_per_claim)],
            ["Time per claim", duration(measures.seconds_per_claim)],
            ["Run time", duration(measures.seconds)],
            ["Judge's cost", modelCost(measures.judge_cost)],
          ].map(([name, value]) => (
            <li key={name} className="status-card">
              <span className="count mono">{value}</span>
              <span>{name}</span>
            </li>
          ))}
        </ul>
      </section>
      <section className="panel">
        <div className="table-scroll">
          <table aria-label="Claims in this evaluation">
            <thead>
              <tr>
                <th scope="col">Claim</th>
                <th scope="col">Handler</th>
                <th scope="col">Agent</th>
                <th scope="col">Result</th>
                <th scope="col" className="number">
                  Grade
                </th>
                <th scope="col">Same grounds</th>
                <th scope="col">Same section</th>
                <th scope="col" className="number">
                  Mistake cost
                </th>
                <th scope="col">Status</th>
                <th scope="col" className="number">
                  Cost
                </th>
                <th scope="col" className="number">
                  Time
                </th>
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
                  <td className="number mono">
                    {claim.letter === null || claim.grade === null
                      ? "Not graded"
                      : `${claim.letter} (${claim.grade.toFixed(1)})`}
                  </td>
                  <td>{yesNo(claim.same_grounds)}</td>
                  <td>{yesNo(claim.same_section)}</td>
                  <td className="number mono">{money(claim.mistake_cost)}</td>
                  <td>
                    <span className={`pill status-${claim.status}`}>
                      {claimStatusLabels[claim.status]}
                    </span>
                  </td>
                  <td className="number mono">{modelCost(claim.cost)}</td>
                  <td className="number mono">{duration(claim.seconds)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
