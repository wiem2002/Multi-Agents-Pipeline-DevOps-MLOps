import { Area, CartesianGrid, ComposedChart, Line, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

/** p95 observé (aire) + prévision A6 à +15 min (pointillé) + SLO (ligne rouge). */
export default function LatencyChart({ series, height = 300 }: { series: any; height?: number }) {
  if (!series) return null;
  const pts = series.points.map((p: any) => ({ t: p.t, p95: p.p95 }));
  const last = pts[pts.length - 1];
  if (series.forecast != null && last) {
    last.fc = last.p95;
    pts.push({ t: series.horizon_min, fc: series.forecast, up: series.upper95 });
  }
  const max = Math.max(series.slo * 1.15, ...pts.map((p: any) => p.up ?? p.fc ?? p.p95 ?? 0));
  const tick = (t: number) => (t === 0 ? "now" : t > 0 ? `+${t}m` : `${t}m`);
  return (
    <ResponsiveContainer width="100%" height={height}>
      <ComposedChart data={pts} margin={{ top: 8, right: 12, left: -8, bottom: 0 }}>
        <defs>
          <linearGradient id="latfill" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="rgb(var(--accent))" stopOpacity={0.35} />
            <stop offset="100%" stopColor="rgb(var(--accent))" stopOpacity={0.02} />
          </linearGradient>
        </defs>
        <CartesianGrid stroke="rgb(var(--line))" strokeDasharray="3 4" vertical={false} />
        <XAxis dataKey="t" type="number" domain={["dataMin", "dataMax"]} ticks={[-180, -150, -120, -90, -60, -30, 0, series.horizon_min]}
          tickFormatter={tick} tick={{ fill: "rgb(var(--muted))", fontSize: 11 }} axisLine={false} tickLine={false} />
        <YAxis domain={[0, Math.ceil(max / 50) * 50]} tick={{ fill: "rgb(var(--muted))", fontSize: 11 }} axisLine={false} tickLine={false} width={48} unit="" />
        <Tooltip contentStyle={{ background: "rgb(var(--card))", border: "1px solid rgb(var(--line))", borderRadius: 10, fontSize: 12 }}
          labelFormatter={(t: any) => (t > 0 ? `prévision à +${t} min` : `${t} min`)}
          formatter={(v: any, n: any) => [`${v} ms`, n === "p95" ? "p95 observé" : n === "fc" ? "prévision" : "borne haute 95 %"]} />
        <ReferenceLine y={series.slo} stroke="rgb(var(--bad))" strokeDasharray="5 4" label={{ value: `SLO ${series.slo} ms`, fill: "rgb(var(--bad))", fontSize: 11, position: "insideTopLeft" }} />
        <Area type="monotone" dataKey="p95" stroke="rgb(var(--accent))" strokeWidth={2} fill="url(#latfill)" dot={false} isAnimationActive={false} />
        <Line type="linear" dataKey="fc" stroke="rgb(var(--warn))" strokeWidth={2.5} strokeDasharray="6 4" dot={{ r: 4, fill: "rgb(var(--warn))" }} isAnimationActive={false} />
        <Line type="linear" dataKey="up" stroke="rgb(var(--bad))" strokeWidth={0} dot={{ r: 3, fill: "rgb(var(--bad))" }} isAnimationActive={false} />
      </ComposedChart>
    </ResponsiveContainer>
  );
}
