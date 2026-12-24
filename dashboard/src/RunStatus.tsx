import { label, type Run } from "./api";

/** A run's status as a pill; a running run is in the button's green, with a pulse. */
export function RunStatus({ status }: Readonly<{ status: Run["status"] }>) {
  return (
    <span className={`pill run-status run-${status}`}>
      {status === "running" && <span className="pulse" aria-hidden="true" />}
      {label(status)}
    </span>
  );
}
