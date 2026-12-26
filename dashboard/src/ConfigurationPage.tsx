import { useState } from "react";
import {
  type Configuration,
  type Configurations,
  type Handler,
  type HeldOutScores,
  gradeText,
  percent,
  when,
} from "./api";
import { DiffView } from "./DiffView";
import { PageHeader } from "./PageHeader";
import { usePoll } from "./usePoll";

function useNames() {
  const handlers = usePoll<Handler[]>("/api/handlers");
  return (id: string | null) => {
    if (id === null) return "-";
    if (id === "seed") return "Our team";
    if (id === "improver") return "The improver";
    return handlers.data?.find((h) => h.handler_id === id)?.name ?? id;
  };
}

function ModelChange({ version }: Readonly<{ version: Configuration }>) {
  const now = `${version.model} at ${version.reasoning_effort}`;
  if (version.model_before === null) return <p className="mono">{now}</p>;
  const before = `${version.model_before} at ${String(version.reasoning_effort_before)}`;
  return (
    <p>
      Model: <span className="mono">{before}</span>
      {before === now ? (
        " (unchanged)"
      ) : (
        <>
          {" "}
          changed to <span className="mono">{now}</span>
        </>
      )}
    </p>
  );
}

function heldOut(scores: HeldOutScores | null) {
  if (scores === null) return "Not evaluated by a round yet";
  return `${percent(scores.accuracy)} right, grade ${gradeText(scores.grade)}`;
}

function heldOutInFull(scores: HeldOutScores | null) {
  if (scores === null) return heldOut(scores);
  const cost = `$${scores.cost_per_claim.toFixed(4)}`;
  const seconds = scores.seconds_per_claim.toFixed(0);
  return `${heldOut(scores)}, ${cost} and ${seconds} seconds a claim, over ${String(scores.runs)} evaluations`;
}

function VersionDetail({ version }: Readonly<{ version: Configuration }>) {
  const name = useNames();
  return (
    <section className="panel" aria-labelledby="version-heading">
      <h2 id="version-heading">Version {version.version}</h2>
      <dl className="facts">
        <dt>Reason</dt>
        <dd>{version.reason}</dd>
        <dt>Proposed by</dt>
        <dd>{name(version.proposed_by)}</dd>
        <dt>Approved by</dt>
        <dd>
          {name(version.approved_by)}
          {version.approved_at && ` on ${when(version.approved_at)}`}
        </dd>
        <dt>Held-out scores</dt>
        <dd>{heldOutInFull(version.scores)}</dd>
      </dl>
      <ModelChange version={version} />
      <DiffView
        lines={version.diff}
        label={
          version.version === 1
            ? "The instructions"
            : `Changes from version ${String(version.version - 1)}`
        }
      />
    </section>
  );
}

export function ConfigurationPage() {
  const list = usePoll<Configurations>("/api/configurations");
  const name = useNames();
  const [chosen, setChosen] = useState<number>();
  const header = (
    <PageHeader
      title="Configuration"
      lead="The claim agent's instructions, model and reasoning effort, in versions. Every dispatch uses the current version."
    />
  );
  if (list.failed && !list.data)
    return (
      <>
        {header}
        <p className="alert">
          The versions couldn't be loaded. Check that the backend is running,
          then refresh the page.
        </p>
      </>
    );
  if (!list.data)
    return (
      <>
        {header}
        <p className="muted">Loading the versions…</p>
      </>
    );
  const { versions, current, model_name } = list.data;
  const shown =
    versions.find((v) => v.version === (chosen ?? current)) ?? versions[0];
  return (
    <>
      {header}
      {model_name && (
        <p className="notice">
          Every version runs on <span className="mono">{model_name}</span>, set
          in MODEL_NAME.
        </p>
      )}
      <section className="panel" aria-labelledby="versions-heading">
        <h2 id="versions-heading">Versions</h2>
        <table aria-labelledby="versions-heading">
          <thead>
            <tr>
              <th scope="col">Version</th>
              <th scope="col">Model</th>
              <th scope="col">Proposed by</th>
              <th scope="col">Approved by</th>
              <th scope="col">Held-out</th>
              <th scope="col">Created</th>
              <th scope="col">
                <span className="visually-hidden">Show</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {versions.map((v) => (
              <tr
                key={v.version}
                aria-current={v.version === shown.version ? "true" : undefined}
              >
                <td>
                  {v.version}{" "}
                  {v.version === current && (
                    <span className="pill status-decided">Current</span>
                  )}
                </td>
                <td className="mono">
                  {v.model} {v.reasoning_effort}
                </td>
                <td>{name(v.proposed_by)}</td>
                <td>{name(v.approved_by)}</td>
                <td>{heldOut(v.scores)}</td>
                <td>{when(v.created_at)}</td>
                <td>
                  <button
                    type="button"
                    className="secondary"
                    onClick={() => {
                      setChosen(v.version);
                    }}
                  >
                    Show version {v.version}
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
      <VersionDetail version={shown} />
    </>
  );
}
