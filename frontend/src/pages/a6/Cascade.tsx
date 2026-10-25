import { Zap } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Card, Chip, Empty, ErrorBox, Offline, PageHeader, Pill, Spinner } from "../../components/ui";
import { api, useApi } from "../../lib/api";

const LAYER: Record<string, number> = { infra: 0, platform: 1, online: 2, batch: 4 };
const LAYER_NAME = ["Infrastructure", "Plateforme", "Services ML", "Front métier", "Batch"];
const colOf = (n: any) => (n.criticality === "business-critical" ? 3 : LAYER[n.tier] ?? 2);

/** Graphe de dépendances en couches + propagation noisy-OR calculée par A6 (S05). */
export default function Cascade() {
  const g = useApi("A6", "/api/graph");
  const [svc, setSvc] = useState("feature-store");
  const [mode, setMode] = useState("failure");
  const [res, setRes] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const run = async () => {
    setErr(null);
    try { setRes(await api("A6", "/api/cascade", { json: { service: svc, mode } })); } catch (e: any) { setErr(e.message); }
  };
  useEffect(() => { if (g.data) run(); }, [g.data]); // eslint-disable-line

  const layout = useMemo(() => {
    if (!g.data) return null;
    const cols: Record<number, string[]> = {};
    g.data.nodes.forEach((n: any) => { (cols[colOf(n)] ||= []).push(n.id); });
    const W = 960, H = 440, pos: Record<string, { x: number; y: number }> = {};
    Object.entries(cols).forEach(([c, ids]) => {
      ids.forEach((id, i) => { pos[id] = { x: 80 + Number(c) * ((W - 160) / 4), y: (H / (ids.length + 1)) * (i + 1) }; });
    });
    return { W, H, pos };
  }, [g.data]);

  const risk: Record<string, number> = {};
  (res?.at_risk_services ?? []).forEach((d: any) => { risk[d.service] = d.risk; });
  const color = (id: string) => (id === svc ? "rgb(var(--bad))" : risk[id] > 0.5 ? "rgb(var(--warn))" : risk[id] > 0 ? "rgb(var(--info))" : "rgb(var(--muted))");

  return (
    <>
      <PageHeader title="Cascade de panne · A6" sub="Si un service tombe (ou avant un déploiement : et s'il tombait ?), quels services en aval sont exposés ? Propagation noisy-OR sur le graphe NetworkX." />
      <Card className="mb-5">
        <div className="flex flex-wrap items-end gap-3">
          <select className="input w-auto font-mono" value={svc} onChange={(e) => setSvc(e.target.value)}>
            {(g.data?.nodes ?? []).map((n: any) => <option key={n.id}>{n.id}</option>)}
          </select>
          <select className="input w-auto" value={mode} onChange={(e) => setMode(e.target.value)}>
            <option value="failure">en panne maintenant</option><option value="blast_radius">et s'il tombait ? (avant déploiement)</option>
          </select>
          <button className="btn-primary" onClick={run}><Zap className="h-4 w-4" />Simuler</button>
          {res?.status && <Pill status={res.status} />}
        </div>
        {err && <div className="mt-3"><ErrorBox>{err}</ErrorBox></div>}
      </Card>
      <div className="grid gap-5 xl:grid-cols-12">
        <Card className="xl:col-span-8" title="Graphe de dépendances" sub="Rouge : service en panne · orange : risque > 0,5 · bleu : exposé">
          {g.error ? <Offline agent="A6" error={g.error} onRetry={g.reload} /> : !layout ? <Spinner /> : (
            <svg viewBox={`0 0 ${layout.W} ${layout.H + 30}`} className="w-full">
              <defs><marker id="arr" viewBox="0 0 10 10" refX="10" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0L10 5L0 10z" fill="rgb(var(--muted))" /></marker></defs>
              {LAYER_NAME.map((n, i) => <text key={n} x={80 + i * ((layout.W - 160) / 4)} y={layout.H + 22} textAnchor="middle" fontSize="12" fill="rgb(var(--muted))">{n}</text>)}
              {g.data.edges.map((e: any, i: number) => {
                const a = layout.pos[e.source], b = layout.pos[e.target];
                if (!a || !b) return null;
                const hot = (e.source === svc || risk[e.source] > 0) && risk[e.target] > 0;
                return <line key={i} x1={a.x + 14} y1={a.y} x2={b.x - 16} y2={b.y} stroke={hot ? "rgb(var(--bad))" : "rgb(var(--line))"} strokeWidth={hot ? 2.2 : 1.4} markerEnd="url(#arr)" opacity={hot ? 0.9 : 1} />;
              })}
              {g.data.nodes.map((n: any) => {
                const p = layout.pos[n.id];
                return (
                  <g key={n.id} onClick={() => setSvc(n.id)} style={{ cursor: "pointer" }}>
                    <circle cx={p.x} cy={p.y} r={14} fill={color(n.id)} opacity={0.9} />
                    <text x={p.x} y={p.y - 21} textAnchor="middle" fontSize="12" fontFamily="JetBrains Mono" fill="rgb(var(--ink))" stroke="rgb(var(--card))" strokeWidth={4} paintOrder="stroke">{n.id}</text>
                    {risk[n.id] > 0 && <text stroke="rgb(var(--card))" strokeWidth={4} paintOrder="stroke" x={p.x} y={p.y + 30} textAnchor="middle" fontSize="11" fontWeight="700" fill={color(n.id)}>{Math.round(risk[n.id] * 100)} %</text>}
                  </g>
                );
              })}
            </svg>
          )}
        </Card>
        <Card className="xl:col-span-4" title="Services exposés" sub={res?.headline}>
          {!res ? <Spinner /> : res.at_risk_services?.length ? (
            <div className="space-y-3">
              {res.at_risk_services.map((d: any) => (
                <div key={d.service} className="rounded-lg border border-line p-3">
                  <div className="flex items-center justify-between"><span className="font-mono font-semibold">{d.service}</span><span className="font-mono font-bold">{Math.round(d.risk * 100)} %</span></div>
                  <div className="mt-1 flex flex-wrap items-center gap-1 text-[11px] text-muted">{d.criticality} · {(Array.isArray(d.path) ? d.path : String(d.path).split(" → ")).map((x: string, i: number) => <Chip key={i}>{x}</Chip>)}</div>
                </div>
              ))}
              {res.business_critical_exposed?.length > 0 && <p className="text-[12px] text-bad">Business-critical exposé : {res.business_critical_exposed.join(", ")}</p>}
            </div>
          ) : <Empty>Aucun service en aval exposé.</Empty>}
        </Card>
      </div>
    </>
  );
}
