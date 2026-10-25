import { Check, GitBranch, X } from "lucide-react";
import { useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import LatencyChart from "../components/LatencyChart";
import { AgentTag, Badge, Bar, Card, Chip, cx, Dot, Offline, PageHeader, Pill, Spinner } from "../components/ui";
import { useAgentsHealth, useApi } from "../lib/api";
import { ago, fmt, HEALTH_LABEL, SEVERITY_LABEL, short, tone } from "../lib/format";

const ONLINE = ["prediction-api", "fraud-api", "ranking-api", "web-checkout", "feature-store", "model-registry"];
const TILE: Record<string, string> = { healthy: "bg-ok", degraded: "bg-warn", critical: "bg-bad" };

export default function Dashboard() {
  const ov = useApi("A6", "/api/overview", { interval: 20000 });
  const inc = useApi<any[]>("A2", "/api/incidents", { interval: 15000 });
  const rv = useApi("A2", "/api/review", { interval: 15000 });
  const health = useAgentsHealth();
  const [svc, setSvc] = useState("prediction-api");
  const detail = useApi("A6", `/api/services/${svc}`);
  const t6 = useApi<any[]>("A6", "/api/traces", { interval: 15000 });
  const t2 = useApi<any[]>("A2", "/api/traces", { interval: 15000 });
  const nav = useNavigate();

  const open = (inc.data ?? []).filter((i) => i.review !== "validated");
  const activity = useMemo(() => {
    const rows = [...(t6.data ?? []).map((t) => ({ ...t, aid: "A6" })), ...(t2.data ?? []).map((t) => ({ ...t, aid: "A2" }))];
    return rows.sort((a, b) => (a.mtime < b.mtime ? 1 : -1)).slice(0, 6);
  }, [t6.data, t2.data]);
  const counts = ov.data?.counts;

  return (
    <>
      <PageHeader title="Vue d'ensemble de la plateforme"
        sub={<>Surveillance en temps réel par les agents — <b className="text-ink">{ov.data?.services?.length ?? "…"}</b> services, <b className="text-ink">{inc.data ? open.length : "…"}</b> incidents ouverts, <b className="text-ink">{rv.data?.pending?.length ?? "…"}</b> diagnostics à valider</>}
        right={<div className="flex items-center gap-2">{["A2", "A6"].map((a) => (
          <span key={a} className="inline-flex items-center gap-1.5 rounded-lg border border-line bg-card px-2.5 py-1.5 text-[12px] font-medium">
            <Dot t={health[a]?.online ? "ok" : health[a] ? "bad" : "neutral"} pulse={health[a]?.online} />Agent {a} {health[a]?.online ? `· ${health[a].latency} ms` : health[a] ? "· hors ligne" : ""}
          </span>))}</div>} />

      <div className="grid gap-5 xl:grid-cols-12">
        <Card className="xl:col-span-8" title={`Latence p95 — ${svc} (3 h + prévision 15 min)`}
          sub="Série observée, prévision OLS/LSTM d'A6 et objectif de service (SLO)"
          right={<select className="input w-auto font-mono" value={svc} onChange={(e) => setSvc(e.target.value)}>{ONLINE.map((s) => <option key={s}>{s}</option>)}</select>}>
          {detail.error ? <Offline agent="A6" error={detail.error} onRetry={detail.reload} /> : !detail.data ? <Spinner /> : (
            <>
              <LatencyChart series={detail.data.latency_series} height={300} />
              {detail.data.signals?.latency && (
                <div className="mt-3 flex flex-wrap items-center gap-2 text-[12px] text-muted">
                  <Pill status={detail.data.signals.latency.status} /> {detail.data.signals.latency.headline}
                </div>
              )}
            </>
          )}
        </Card>

        <Card className="xl:col-span-4" title="État des services" sub={`Santé calculée par A6 sur ${ov.data?.services?.length ?? "…"} services`}>
          {ov.error ? <Offline agent="A6" error={ov.error} onRetry={ov.reload} /> : !ov.data ? <Spinner label="Calcul des signaux (drift, SLO…)" /> : (
            <>
              <div className="grid grid-cols-5 gap-x-3 gap-y-4">
                {ov.data.services.map((s: any) => (
                  <button key={s.service} onClick={() => nav(`/a6/services/${s.service}`)} className="group flex flex-col items-center gap-1.5" title={`${s.service} · ${HEALTH_LABEL[s.health]} · risque ${s.risk_floor}`}>
                    <span className={cx("h-8 w-8 rounded-md transition group-hover:scale-110", TILE[s.health])} />
                    <span className="w-full truncate text-center font-mono text-[10px] text-muted">{s.service}</span>
                  </button>
                ))}
              </div>
              <div className="mt-5 flex flex-wrap gap-4 text-[12px] text-muted">
                <span className="flex items-center gap-1.5"><Dot t="ok" />{counts.healthy} Sains</span>
                <span className="flex items-center gap-1.5"><Dot t="warn" />{counts.degraded} Dégradés</span>
                <span className="flex items-center gap-1.5"><Dot t="bad" />{counts.critical} Critiques</span>
              </div>
              <div className="mt-5 space-y-2 border-t border-line pt-4">
                {ov.data.services.filter((s: any) => s.health !== "healthy").slice(0, 4).map((s: any) => (
                  <Link key={s.service} to={`/a6/services/${s.service}`} className="flex items-center justify-between gap-2 text-[12px] hover:text-accent">
                    <span className="font-mono">{s.service}</span>
                    <span className="flex gap-1">{s.alerts.slice(0, 2).map((a: any) => <Pill key={a.kind} status={a.status} />)}</span>
                  </Link>
                ))}
              </div>
            </>
          )}
        </Card>

        <Card className="xl:col-span-6" title="Activité des agents" sub="Derniers épisodes A2 / A6 (traces d'audit)"
          right={<span className="flex items-center gap-1 text-[12px] text-muted"><GitBranch className="h-3.5 w-3.5" />{activity.length} récents</span>}>
          {activity.length === 0 ? (t6.error && t2.error ? <Offline agent="A2/A6" error={t6.error} /> : <Spinner />) : (
            <ol className="relative space-y-4 before:absolute before:bottom-3 before:left-[5px] before:top-3 before:w-px before:bg-line">
              {activity.map((t) => (
                <li key={t.aid + t.slug} className="relative pl-6">
                  <span className={cx("absolute left-0 top-5 h-[11px] w-[11px] rounded-full border-2 border-card", t.accepted ? "bg-ok" : "bg-warn")} />
                  <Link to={`/traces/${t.aid}/${encodeURIComponent(t.slug)}`} className="block rounded-xl border border-line px-4 py-3 transition hover:border-accent/50">
                    <div className="flex items-start justify-between gap-3">
                      <div className="flex min-w-0 items-center gap-2">
                        {t.accepted ? <Check className="h-4 w-4 shrink-0 text-ok" /> : <X className="h-4 w-4 shrink-0 text-warn" />}
                        <span className="truncate font-mono text-[13px] font-semibold">{short(t.task, 70)}</span>
                      </div>
                      <Badge t={t.accepted ? "ok" : "warn"}>{t.accepted ? "Success" : "Review"}</Badge>
                    </div>
                    <div className="mt-2 flex flex-wrap items-center gap-2 text-[12px] text-muted">
                      <AgentTag id={t.aid} /><Chip>{t.status}</Chip><span className="truncate">{short(t.brain ?? "", 46)}</span>
                      <span>· {t.tool_calls} outils{t.bus ? ` · ${t.bus} msg inter-agents` : ""}</span>
                      <span className="ml-auto">{t.mtime}</span>
                    </div>
                  </Link>
                </li>
              ))}
            </ol>
          )}
        </Card>

        <Card className="xl:col-span-3" title="Indicateurs clés" sub="Signaux de fiabilité les plus tendus">
          {ov.error ? <Offline agent="A6" error={ov.error} /> : !ov.data ? <Spinner /> : (
            <div className="space-y-4">
              {ov.data.kpis.map((k: any) => (
                <div key={k.label}>
                  <div className="flex items-baseline justify-between gap-2">
                    <span className="text-[13px] font-semibold">{k.label}</span>
                    <span className="font-mono text-[13px] font-bold">{fmt(k.value)}{k.unit ? ` ${k.unit}` : ""}</span>
                  </div>
                  <div className="mb-1.5 truncate text-[11px] text-muted">{k.service}</div>
                  <Bar ratio={k.ratio} t={tone(k.status) === "neutral" ? "ok" : tone(k.status)} />
                </div>
              ))}
            </div>
          )}
        </Card>

        <Card className="xl:col-span-3" title="Incidents actifs" sub={`${open.length} incident(s) en attente d'action`}>
          {inc.error ? <Offline agent="A2" error={inc.error} onRetry={inc.reload} /> : !inc.data ? <Spinner /> : (
            <div className="space-y-4">
              {open.slice(0, 6).map((i) => (
                <Link key={i.id} to={`/a2/incidents/${i.id}`} className="block">
                  <div className="flex items-start gap-2.5">
                    <span className="mt-1.5"><Dot status={i.severity === "SEV2" ? "HIGH" : i.severity === "SEV1" ? "CRITICAL" : "MEDIUM"} /></span>
                    <div className="min-w-0 flex-1">
                      <div className="font-mono text-[13px] font-semibold leading-snug hover:text-accent">{i.signal} sur {i.service}</div>
                      <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
                        <Badge status={i.severity === "SEV1" ? "CRITICAL" : i.severity === "SEV2" ? "HIGH" : "LOW"} t={i.severity === "SEV1" ? "bad" : i.severity === "SEV2" ? "warn" : "info"}>{SEVERITY_LABEL[i.severity] ?? i.severity}</Badge>
                        {i.diagnosis ? <Chip>{i.diagnosis.root_cause ?? i.diagnosis.status}</Chip> : <span className="text-[11px] text-muted">non diagnostiqué</span>}
                        <span className="ml-auto text-[11px] text-muted">{ago(i.detected_at)}</span>
                      </div>
                    </div>
                  </div>
                </Link>
              ))}
              {open.length === 0 && <p className="text-[13px] text-muted">Aucun incident ouvert.</p>}
            </div>
          )}
        </Card>
      </div>
    </>
  );
}
