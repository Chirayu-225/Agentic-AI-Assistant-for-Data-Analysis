/** The last periods of a figure as a small line. A missing value is a gap. The figures themselves stand beside it, so it is only a picture. */
export default function SmallLine({ values, target }: { values: (number | null)[]; target: number | null }) {
  const all = [...values, target].filter((v): v is number => typeof v === "number");
  if (values.filter((v) => v !== null).length < 2) return null;
  const [low, high] = [Math.min(...all), Math.max(...all)];
  const x = (i: number) => 5 + (i / (values.length - 1)) * 150;
  const y = (v: number) => 5 + (high === low ? 0.5 : 1 - (v - low) / (high - low)) * 34;
  let down = false;
  const path = values
    .map((v, i) => {
      const part = v === null ? "" : `${down ? "L" : "M"}${x(i).toFixed(1)} ${y(v).toFixed(1)}`;
      down = v !== null;
      return part;
    })
    .join("");
  const end = values[values.length - 1];
  return (
    <svg viewBox="0 0 160 44" aria-hidden className="w-40 h-11 text-accent">
      {target !== null && <line x1={5} x2={155} y1={y(target)} y2={y(target)} className="stroke-muted" strokeWidth={1.5} strokeDasharray="4 3" />}
      <path d={path} fill="none" stroke="currentColor" strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
      {end !== null && <circle cx={x(values.length - 1)} cy={y(end)} r={4} fill="currentColor" className="stroke-panel" strokeWidth={2} />}
    </svg>
  );
}
