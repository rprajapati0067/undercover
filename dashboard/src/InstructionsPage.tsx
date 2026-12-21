import { type Instructions } from "./api";
import { usePoll } from "./usePoll";

export function InstructionsPage() {
  const instructions = usePoll<Instructions>("/api/instructions");
  return (
    <div className="instructions">
      <h1>The agent&apos;s instructions</h1>
      <p className="muted">
        Read only. Written from the policy wording and the claims manual.
      </p>
      <section className="panel" aria-labelledby="queue-instructions">
        <h2 id="queue-instructions">Running the queue</h2>
        <pre>{instructions.data?.queue}</pre>
      </section>
      <section className="panel" aria-labelledby="claim-instructions">
        <h2 id="claim-instructions">Working a claim</h2>
        <pre>{instructions.data?.claim}</pre>
      </section>
    </div>
  );
}
