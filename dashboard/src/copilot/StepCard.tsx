// One tool the Copilot called, as a compact card that opens to show what was asked
// and what came back
import { useState } from "react";
import { type CopilotStep, secondsBetween, toolName } from "./api";
import { KindIcon } from "./Icons";

const SHOWN = 600; // characters of an answer a card shows

const trimmed = (text: string) =>
  text.length > SHOWN ? `${text.slice(0, SHOWN)}…` : text;

// What was asked, set out readably when it's JSON
function readable(text: string) {
  try {
    return JSON.stringify(JSON.parse(text), null, 2);
  } catch {
    return text;
  }
}

function State({ step }: Readonly<{ step: CopilotStep }>) {
  if (step.state === "working")
    return (
      <span className="step-state">
        <span className="spinner" aria-hidden="true" />
        {secondsBetween(step.started_at).toFixed(0)}s
      </span>
    );
  if (step.state === "done")
    return (
      <span className="step-state muted">
        {(step.seconds ?? 0).toFixed(1)}s
      </span>
    );
  return (
    <span className={`step-state step-${step.state}`}>
      {step.state === "refused" ? "Refused" : "Failed"}
    </span>
  );
}

export function StepCard({ step }: Readonly<{ step: CopilotStep }>) {
  const [open, setOpen] = useState(false);
  const ended = step.state === "refused" || step.state === "failed";
  return (
    <li className={`step-card kind-${step.kind}`}>
      <button
        type="button"
        className="step-head"
        aria-expanded={open}
        onClick={() => {
          setOpen(!open);
        }}
      >
        <KindIcon kind={step.kind} />
        <span className="step-name mono">{toolName(step.tool)}</span>
        {step.main_input && (
          <span className="step-input mono">{step.main_input}</span>
        )}
        <State step={step} />
      </button>
      {ended && step.answer && <p className="step-reason">{step.answer}</p>}
      {open && (
        <div className="step-body">
          <p className="step-label">Asked</p>
          <pre>{readable(step.asked)}</pre>
          {step.answer !== null && (
            <>
              <p className="step-label">Came back</p>
              <pre>{trimmed(step.answer)}</pre>
            </>
          )}
          {step.source && (
            <ul className="step-sources">
              {step.source.files.map((file) => (
                <li key={file.file}>
                  <span className="mono">{file.file}</span>
                  {file.owner && <span className="muted"> · {file.owner}</span>}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </li>
  );
}
