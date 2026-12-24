import { type Instructions } from "./api";
import { usePoll } from "./usePoll";

export function InstructionsPage() {
  const instructions = usePoll<Instructions>("/api/instructions");
  return (
    <div className="instructions">
      <h1>The claim agent&apos;s instructions</h1>
      <p className="muted">
        Read only. Written from the policy wording and the claims manual.
      </p>
      <section className="panel" aria-labelledby="claim-instructions">
        <h2 id="claim-instructions">Working a claim</h2>
        <pre>{instructions.data?.claim}</pre>
      </section>
    </div>
  );
}
