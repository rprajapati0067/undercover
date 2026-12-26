import { useState } from "react";
import {
  duration,
  gradeText,
  modelCost,
  money,
  percent,
  setLabels,
  when,
  type EvaluationRow,
} from "./api";
import { AgentsInput, StartForm } from "./StartForm";
import { RunStatus } from "./RunStatus";
import { usePoll } from "./usePoll";

function EvaluationForm({ done }: Readonly<{ done: () => void }>) {
  const [setName, setSetName] = useState<"evaluation" | "held_out">(
    "evaluation",
  );
  const [tiny, setTiny] = useState(false);
  const [agents, setAgents] = useState(3);
  return (
    <StartForm
      name="Start an evaluation"
      path="/api/evaluations"
      button="Start evaluation"
      body={{ concurrency: agents, set_name: setName, tiny }}
      done={done}
    >
      <label className="field">
        Set
        <select
          value={setName}
          onChange={(event) => {
            setSetName(event.target.value as "evaluation" | "held_out");
          }}
        >
          <option value="evaluation">{setLabels.evaluation}</option>
          <option value="held_out">{setLabels.held_out}</option>
        </select>
      </label>
      <label className="field">
        <input
          type="checkbox"
          checked={tiny}
          onChange={(event) => {
            setTiny(event.target.checked);
          }}
        />
        Only the five tiny claims
      </label>
      <AgentsInput value={agents} onChange={setAgents} />
    </StartForm>
  );
}

export function ScoreboardPage() {
  const evaluations = usePoll<EvaluationRow[]>("/api/evaluations");
  return (
    <div className="scoreboard">
      <h1>Scoreboard</h1>
      <section className="panel" aria-labelledby="start-heading">
        <h2 id="start-heading">Start an evaluation</h2>
        <p className="muted">
          Works copies of a labelled set&apos;s claims and scores them against
          our handlers&apos; decisions. The queue is left as it is.
        </p>
        <EvaluationForm done={evaluations.refresh} />
      </section>
      <section className="panel">
        {evaluations.data?.length === 0 && (
          <p className="muted">No evaluations yet.</p>
        )}
        <div className="table-scroll">
          <table aria-label="Evaluations">
            <thead>
              <tr>
                <th scope="col">Evaluation</th>
                <th scope="col">Status</th>
                <th scope="col">Decision accuracy</th>
                <th scope="col">Accuracy</th>
                <th scope="col">Grade</th>
                <th scope="col">Cost of mistakes</th>
                <th scope="col">Straight through</th>
                <th scope="col">Cost per claim</th>
                <th scope="col">Time per claim</th>
                <th scope="col">Run time</th>
              </tr>
            </thead>
            <tbody>
              {evaluations.data?.map((run) => (
                <tr key={run.run_id}>
                  <td>
                    <div className="evaluation-cell">
                      <a href={`#/scoreboard/${String(run.run_id)}`}>
                        Evaluation #{run.run_id}
                      </a>
                      <span className="muted">{when(run.started_at)}</span>
                      <span>
                        {run.set_name && setLabels[run.set_name]}
                        {run.tiny ? ", tiny" : ""} · {run.claims} claims
                      </span>
                      <span>
                        {run.concurrency} claim{" "}
                        {run.concurrency === 1 ? "agent" : "agents"} at once
                      </span>
                      <span className="mono">
                        {run.model} {run.reasoning_effort}
                      </span>
                    </div>
                  </td>
                  <td>
                    <RunStatus status={run.status} />
                  </td>
                  <td className="mono">
                    {percent(run.measures.decision_accuracy)}
                  </td>
                  <td className="mono">{percent(run.measures.accuracy)}</td>
                  <td className="mono">{gradeText(run.measures.grade)}</td>
                  <td className="mono">
                    {money(run.measures.cost_of_mistakes)}
                  </td>
                  <td className="mono">
                    {percent(run.measures.straight_through)}
                  </td>
                  <td className="mono">
                    {modelCost(run.measures.cost_per_claim)}
                  </td>
                  <td className="mono">
                    {duration(run.measures.seconds_per_claim)}
                  </td>
                  <td className="mono">{duration(run.measures.seconds)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
