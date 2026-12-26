import type { DiffLine } from "./api";

const MARKS = { added: "+", removed: "−", same: " " } as const;
const NAMES = {
  added: "Added",
  removed: "Removed",
  same: "Unchanged",
} as const;

// Every line of a text, with what changed marked in color and with a sign
export function DiffView({
  lines,
  label,
}: Readonly<{ lines: DiffLine[]; label: string }>) {
  const added = lines.filter((l) => l.kind === "added").length;
  const removed = lines.filter((l) => l.kind === "removed").length;
  return (
    <figure className="diff">
      <figcaption className="muted">
        {label}: {added} {added === 1 ? "line" : "lines"} added, {removed}{" "}
        removed
      </figcaption>
      <pre aria-label={label}>
        {lines.map((line, index) => (
          <span
            key={index}
            className={`diff-line diff-${line.kind}`}
            title={NAMES[line.kind]}
          >
            <span className="diff-mark" aria-hidden="true">
              {MARKS[line.kind]}
            </span>
            {line.text || " "}
            {"\n"}
          </span>
        ))}
      </pre>
    </figure>
  );
}

// A text with nothing before it to compare against, such as a first version
export function TextView({
  text,
  label,
}: Readonly<{ text: string; label: string }>) {
  return (
    <figure className="diff">
      <figcaption className="muted">{label}</figcaption>
      <pre className="plain-text" aria-label={label}>
        {text}
      </pre>
    </figure>
  );
}
