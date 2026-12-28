import { useState } from "react";
import {
  gradeText,
  type HeldOutScores,
  type Improvement,
  money,
  percent,
  postJson,
  type Proposal,
  type Recipe,
  type Round,
  type RoundStage,
  when,
} from "./api";
import { ConfirmDialog } from "./ConfirmDialog";
import { Chart } from "./Chart";
import { DiffView, TextView } from "./DiffView";
import { useNames } from "./names";
import { OVER_LIMIT_ONLY, useHandler } from "./handler";
import { PageHeader } from "./PageHeader";
import { usePoll } from "./usePoll";

const STAGES: Record<RoundStage, string> = {
  first_evaluations: "Evaluating the current version",
  improver_working: "The improver is working",
  change_waiting: "A change is waiting for review",
  evaluations: "Evaluating the new version",
  verdict: "Keeping or rolling back the new version",
  recipe_waiting: "A new recipe is waiting for review",
  finished: "Finished",
  stopped: "Stopped",
};

const errorText = (error: unknown) =>
  error instanceof Error ? error.message : "Try again";

function scoresText(scores: HeldOutScores | null) {
  if (scores === null) return "-";
  return `${percent(scores.accuracy)}, ${gradeText(scores.grade)}`;
}

function verdict(round: Round) {
  if (round.kept === null) return round.status === "open" ? "-" : "No version";
  return round.kept ? "Kept" : "Rolled back";
}

const TITLE = "Improvement";
const LEAD =
  "The improver proposes changes to the claim agent. A senior handler reviews each one, and our rule keeps a version only if it does better on claims the improver never sees.";

// The page's header with Start or Stop on the right, for a senior handler
function Controls({
  improvement,
  refresh,
}: Readonly<{ improvement: Improvement; refresh: () => void }>) {
  const handler = useHandler();
  const [confirming, setConfirming] = useState<"start" | "stop">();
  const [message, setMessage] = useState("");
  const open = improvement.round?.status === "open" ? improvement.round : null;
  const modelName = !improvement.can_run && (
    <p className="notice">
      MODEL_NAME is set, so the judge grades nothing and every version a round
      tries is rolled back.
    </p>
  );
  if (!handler.can_approve_over_limit)
    return (
      <>
        <PageHeader title={TITLE} lead={LEAD} />
        {modelName}
        <p className="notice">
          You can follow the rounds here but not start, stop or review them.{" "}
          {OVER_LIMIT_ONLY}
        </p>
      </>
    );
  const act = () => {
    const path = open
      ? `/api/rounds/${String(open.round_id)}/stop`
      : "/api/rounds";
    setConfirming(undefined);
    postJson(path, {})
      .then(() => {
        setMessage(open ? "Stopped." : "Started. The first stage shows below.");
        refresh();
      })
      .catch((error: unknown) => {
        setMessage(
          `${open ? "Not stopped" : "Not started"}: ${errorText(error)}`,
        );
      });
  };
  return (
    <>
      <PageHeader title={TITLE} lead={LEAD}>
        {open ? (
          <button
            type="button"
            className="secondary"
            onClick={() => {
              setConfirming("stop");
            }}
          >
            Stop round {open.round_id}
          </button>
        ) : (
          <button
            type="button"
            onClick={() => {
              setConfirming("start");
            }}
          >
            Start a round
          </button>
        )}
      </PageHeader>
      {modelName}
      {message && <p role="status">{message}</p>}
      {confirming === "start" && (
        <ConfirmDialog
          title="Start a round of improvement?"
          confirm="Start the round"
          onConfirm={act}
          onCancel={() => {
            setConfirming(undefined);
          }}
        >
          <p>
            The improver evaluates the current version if it needs to, then
            proposes a change for you to review. A round can spend up to its
            spending limit, set on the Settings page.
          </p>
        </ConfirmDialog>
      )}
      {confirming === "stop" && open && (
        <ConfirmDialog
          title={`Stop round ${String(open.round_id)}?`}
          confirm="Stop the round"
          onConfirm={act}
          onCancel={() => {
            setConfirming(undefined);
          }}
        >
          <p>
            Its evaluations stop before their next claim. The current version
            stays as it is.
          </p>
        </ConfirmDialog>
      )}
    </>
  );
}

function ProposalView({ proposal }: Readonly<{ proposal: Proposal }>) {
  const { args } = proposal;
  if (proposal.kind === "recipe")
    return (
      <>
        <p>{args.reason}</p>
        <DiffView lines={proposal.diff} label="Changes to the recipe" />
      </>
    );
  const before = `${String(proposal.model_before)} at ${String(proposal.reasoning_effort_before)}`;
  const after = `${args.model} at ${args.reasoning_effort}`;
  return (
    <>
      <p>{args.reason}</p>
      <dl className="facts">
        <dt>Model before</dt>
        <dd className="mono">{before}</dd>
        <dt>Model after</dt>
        <dd className="mono">
          {after}
          {before === after && " (unchanged)"}
        </dd>
      </dl>
      <DiffView lines={proposal.diff} label="Changes to the instructions" />
    </>
  );
}

// The review's outcome is said by the round, since the proposal goes once reviewed
function Review({
  round,
  proposal,
  refresh,
  say,
}: Readonly<{
  round: Round;
  proposal: Proposal;
  refresh: () => void;
  say: (message: string) => void;
}>) {
  const handler = useHandler();
  const [reason, setReason] = useState("");
  const [confirming, setConfirming] = useState(false);
  const what = proposal.kind === "change" ? "change" : "recipe";
  const send = (decision: "approve" | "reject") => {
    setConfirming(false);
    postJson(`/api/rounds/${String(round.round_id)}/review`, {
      decision,
      reason,
    })
      .then(() => {
        say(decision === "approve" ? "Approved." : "Rejected.");
        refresh();
      })
      .catch((error: unknown) => {
        say(`Not sent: ${errorText(error)}`);
      });
  };
  return (
    <section className="panel" aria-labelledby="proposal-heading">
      <h2 id="proposal-heading">The improver proposes a new {what}</h2>
      <ProposalView proposal={proposal} />
      {handler.can_approve_over_limit ? (
        <form
          className="review"
          onSubmit={(event) => {
            event.preventDefault();
            send("reject");
          }}
        >
          <label className="field">
            <span>Reason, for the improver (needed to reject)</span>
            <textarea
              value={reason}
              rows={3}
              onChange={(event) => {
                setReason(event.target.value);
              }}
            />
          </label>
          <div className="form-actions">
            <button
              type="button"
              onClick={() => {
                setConfirming(true);
              }}
            >
              Approve the {what}
            </button>
            <button
              type="submit"
              className="secondary"
              disabled={!reason.trim()}
            >
              Reject the {what}
            </button>
          </div>
        </form>
      ) : (
        <p className="notice">
          You can see the proposal but not review it. {OVER_LIMIT_ONLY}
        </p>
      )}
      {confirming && (
        <ConfirmDialog
          title={`Approve the ${what}?`}
          confirm={`Approve the ${what}`}
          onConfirm={() => {
            send("approve");
          }}
          onCancel={() => {
            setConfirming(false);
          }}
        >
          <p>
            {proposal.kind === "change"
              ? "It's saved as a new version and evaluated. It becomes current only if it passes our rule on the held-out claims."
              : "The next round follows the new recipe."}
          </p>
        </ConfirmDialog>
      )}
    </section>
  );
}

function CurrentRound({
  round,
  refresh,
}: Readonly<{ round: Round; refresh: () => void }>) {
  const name = useNames();
  const [message, setMessage] = useState("");
  const working = round.status === "open" && !round.stage.endsWith("_waiting");
  return (
    <>
      <section className="panel" aria-labelledby="round-heading">
        <h2 id="round-heading">Round {round.round_id}</h2>
        <p className="round-stage">
          {working && <span className="pulse" aria-hidden="true" />}
          <strong>{STAGES[round.stage]}</strong>
          {round.progress && `, ${round.progress}`}
        </p>
        {round.stop_reason && (
          <p className="notice">Stopped: {round.stop_reason}</p>
        )}
        <dl className="facts">
          <dt>Started</dt>
          <dd>
            by {name(round.started_by)} on {when(round.started_at)}
          </dd>
          <dt>Spent</dt>
          <dd className="mono">
            {money(round.cost)} of {money(round.spending_limit)}
          </dd>
          <dt>Recipe</dt>
          <dd>version {round.recipe_version}</dd>
          {round.version_tried !== null && (
            <>
              <dt>Version tried</dt>
              <dd>
                {round.version_tried}: {round.reason}
              </dd>
            </>
          )}
          {round.kept !== null && (
            <>
              <dt>Verdict</dt>
              <dd>
                {verdict(round)}, because {round.why}
              </dd>
            </>
          )}
        </dl>
      </section>
      {round.status === "open" && round.proposal && (
        <Review
          key={`${String(round.round_id)}-${String(round.reviews.length)}`}
          round={round}
          proposal={round.proposal}
          refresh={refresh}
          say={setMessage}
        />
      )}
      {message && <p role="status">{message}</p>}
    </>
  );
}

function Rounds({ rounds }: Readonly<{ rounds: Round[] }>) {
  return (
    <section className="panel" aria-labelledby="rounds-heading">
      <h2 id="rounds-heading">Rounds</h2>
      {rounds.length === 0 ? (
        <p className="muted">
          No rounds yet. A senior handler starts the first one above.
        </p>
      ) : (
        <div className="table-scroll">
          <table aria-labelledby="rounds-heading">
            <thead>
              <tr>
                <th scope="col" className="number">
                  Round
                </th>
                <th scope="col">Started</th>
                <th scope="col">Stage</th>
                <th scope="col">Version tried</th>
                <th scope="col" className="number">
                  Held-out before
                </th>
                <th scope="col" className="number">
                  Held-out after
                </th>
                <th scope="col">Verdict</th>
                <th scope="col" className="number">
                  Cost
                </th>
              </tr>
            </thead>
            <tbody>
              {rounds.map((r) => (
                <tr key={r.round_id}>
                  <td className="number mono">{r.round_id}</td>
                  <td>{when(r.started_at)}</td>
                  <td>{STAGES[r.stage]}</td>
                  <td>{r.version_tried ?? "-"}</td>
                  <td className="number">{scoresText(r.before)}</td>
                  <td className="number">{scoresText(r.after)}</td>
                  <td title={r.why ?? undefined}>{verdict(r)}</td>
                  <td className="number mono">{money(r.cost)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

function Recipes({ recipes }: Readonly<{ recipes: Recipe[] }>) {
  const name = useNames();
  const [chosen, setChosen] = useState<number>();
  if (recipes.length === 0) return null;
  const shown = recipes.find((r) => r.version === chosen) ?? recipes[0];
  return (
    <section className="panel" aria-labelledby="recipes-heading">
      <h2 id="recipes-heading">The improver's recipe</h2>
      <div className="choices" role="group" aria-label="Recipe versions">
        {recipes.map((r) => (
          <button
            key={r.version}
            type="button"
            className="secondary"
            aria-pressed={r.version === shown.version}
            onClick={() => {
              setChosen(r.version);
            }}
          >
            Recipe {r.version}
          </button>
        ))}
      </div>
      <dl className="facts">
        <dt>Reason</dt>
        <dd>{shown.reason}</dd>
        <dt>Proposed by</dt>
        <dd>{name(shown.proposed_by)}</dd>
        <dt>Approved by</dt>
        <dd>{name(shown.approved_by)}</dd>
      </dl>
      {shown.version === 1 ? (
        <TextView text={shown.recipe} label="The recipe" />
      ) : (
        <DiffView
          lines={shown.diff}
          label={`Changes from recipe ${String(shown.version - 1)}`}
        />
      )}
    </section>
  );
}

export function ImprovementPage() {
  const improvement = usePoll<Improvement>("/api/improvement");
  const header = <PageHeader title={TITLE} lead={LEAD} />;
  if (improvement.failed && !improvement.data)
    return (
      <>
        {header}
        <p className="alert">
          The rounds couldn't be loaded. Check that the backend is running, then
          refresh the page.
        </p>
      </>
    );
  if (!improvement.data)
    return (
      <>
        {header}
        <p className="muted">Loading the rounds…</p>
      </>
    );
  const data = improvement.data;
  return (
    <>
      <Controls improvement={data} refresh={improvement.refresh} />
      {data.round && (
        <CurrentRound round={data.round} refresh={improvement.refresh} />
      )}
      <section className="panel" aria-labelledby="chart-heading">
        <h2 id="chart-heading">Held-out scores by version</h2>
        <Chart points={data.chart} />
      </section>
      <Rounds rounds={data.rounds} />
      <Recipes recipes={data.recipes} />
    </>
  );
}
