type Point = { timestamp: number; value: number };
export function TimeChart({
  title,
  unit,
  points,
}: {
  title: string;
  unit: string;
  points: Point[];
}) {
  if (!points.length)
    return (
      <section className="panel">
        <h2>{title}</h2>
        <p className="empty">No recorded samples available.</p>
      </section>
    );
  const start = points[0].timestamp,
    end = points[points.length - 1].timestamp;
  const maximum = Math.max(1, ...points.map((p) => p.value));
  const x = (p: Point) =>
    35 + ((p.timestamp - start) / Math.max(1, end - start)) * 425;
  const y = (p: Point) => 145 - (p.value / maximum) * 115;
  return (
    <section className="panel">
      <h2>{title}</h2>
      <svg
        viewBox="0 0 490 185"
        role="img"
        aria-label={`${title}, ${points.length} measured samples, unit ${unit}`}
      >
        <line x1="35" x2="460" y1="145" y2="145" stroke="var(--line)" />
        <text x="0" y="25" fill="var(--muted)" fontSize="10">
          {maximum.toFixed(1)} {unit}
        </text>
        <polyline
          points={points.map((p) => `${x(p)},${y(p)}`).join(" ")}
          fill="none"
          stroke="var(--accent)"
          strokeWidth="2"
        />
        {points.map((p, i) => (
          <circle
            key={i}
            tabIndex={0}
            cx={x(p)}
            cy={y(p)}
            r="3"
            fill="var(--accent)"
          >
            <title>
              {new Date(p.timestamp * 1000).toLocaleString()}:{" "}
              {p.value.toFixed(2)} {unit}
            </title>
          </circle>
        ))}
        <text x="35" y="175" fill="var(--muted)" fontSize="10">
          {new Date(start * 1000).toLocaleTimeString()}
        </text>
        <text
          x="460"
          y="175"
          textAnchor="end"
          fill="var(--muted)"
          fontSize="10"
        >
          {new Date(end * 1000).toLocaleTimeString()}
        </text>
      </svg>
      <small>
        Persisted samples · local wall clock · hover or focus a point
      </small>
    </section>
  );
}
