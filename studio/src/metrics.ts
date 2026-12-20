export function distribution(jobs: { status: string }[]): [string, number][] {
  const counts = new Map<string, number>();
  for (const job of jobs)
    counts.set(job.status, (counts.get(job.status) ?? 0) + 1);
  return [...counts];
}
export function histogram(
  values: number[],
): { label: string; count: number }[] {
  if (!values.length) return [];
  const width = Math.max(...values, 0.001) / 5;
  const bins = Array.from({ length: 5 }, (_, i) => ({
    label: `${(i * width).toFixed(2)}–${((i + 1) * width).toFixed(2)} s`,
    count: 0,
  }));
  for (const value of values)
    bins[Math.min(4, Math.floor(value / width))].count++;
  return bins;
}

export function throughput(
  attempts: { status: string; ended: number | null }[],
): { timestamp: number; value: number }[] {
  const times = attempts
    .filter((a) => a.status === "SUCCEEDED" && a.ended !== null)
    .map((a) => Math.floor(a.ended! / 60) * 60);
  if (!times.length) return [];
  const counts = new Map<number, number>();
  for (const time of times) counts.set(time, (counts.get(time) ?? 0) + 1);
  const first = Math.min(...times),
    last = Math.max(...times),
    points = [];
  for (let time = Math.max(first, last - 999 * 60); time <= last; time += 60)
    points.push({ timestamp: time, value: counts.get(time) ?? 0 });
  return points;
}
