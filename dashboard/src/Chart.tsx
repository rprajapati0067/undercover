import { type ChartPoint, gradeText, percent } from "./api";

const WIDTH = 560;
const HEIGHT = 220;
const PAD = 36;

// Held-out accuracy (0 to 100%) and grade (0 to 3) on one scale, by version
export function Chart({ points }: Readonly<{ points: ChartPoint[] }>) {
  if (points.length === 0)
    return (
      <p className="muted">
        The chart fills in once a round has evaluated a version.
      </p>
    );
  const step = (WIDTH - 2 * PAD) / Math.max(points.length - 1, 1);
  const x = (i: number) => PAD + i * step;
  const y = (share: number) => HEIGHT - PAD - share * (HEIGHT - 2 * PAD);
  const line = (values: (number | null)[]) =>
    values
      .map((v, i) => (v === null ? null : `${String(x(i))},${String(y(v))}`))
      .filter((p) => p !== null)
      .join(" ");
  const accuracy = points.map((p) => p.accuracy);
  const grade = points.map((p) => (p.grade === null ? null : p.grade / 3));
  const summary = points
    .map(
      (p) =>
        `version ${String(p.version)}: ${percent(p.accuracy)} right, grade ${gradeText(p.grade)}, ${p.kept ? "kept" : "rolled back"}`,
    )
    .join("; ");
  return (
    <figure className="chart">
      <svg
        viewBox={`0 0 ${String(WIDTH)} ${String(HEIGHT)}`}
        role="img"
        aria-label={`Held-out scores by version: ${summary}`}
      >
        {[0, 0.5, 1].map((share) => (
          <g key={share}>
            <line
              className="chart-grid"
              x1={PAD}
              x2={WIDTH - PAD}
              y1={y(share)}
              y2={y(share)}
            />
            <text className="chart-label" x={4} y={y(share) + 4}>
              {percent(share)}
            </text>
            <text className="chart-label" x={WIDTH - PAD + 6} y={y(share) + 4}>
              {(share * 3).toFixed(1)}
            </text>
          </g>
        ))}
        <polyline className="chart-accuracy" points={line(accuracy)} />
        <polyline className="chart-grade" points={line(grade)} />
        {points.map((p, i) => (
          <g key={p.version}>
            <circle
              className={p.kept ? "chart-kept" : "chart-rolled-back"}
              cx={x(i)}
              cy={y(p.accuracy)}
              r={5}
            />
            <text
              className="chart-label"
              x={x(i)}
              y={HEIGHT - 10}
              textAnchor="middle"
            >
              v{p.version}
            </text>
          </g>
        ))}
      </svg>
      <figcaption className="chart-key muted">
        <span className="key-accuracy">Accuracy</span> (left scale),{" "}
        <span className="key-grade">grade</span> (right scale). A filled point
        was kept; a hollow one was rolled back.
      </figcaption>
    </figure>
  );
}
