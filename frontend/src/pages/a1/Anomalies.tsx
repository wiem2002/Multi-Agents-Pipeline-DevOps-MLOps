import { AlertTriangle, CheckCircle2, ChevronDown, ChevronUp, Clock, Eye, GitCommit, Layers, RefreshCw, Sparkles } from "lucide-react";
import { useState } from "react";
import { AgentTag, Badge, Card, Chip, Dot, Empty, ErrorBox, Offline, PageHeader, Pill, Spinner } from "../../components/ui";
import { useApi } from "../../lib/api";

export default function Anomalies() {
  const anomalies = useApi<any[]>("A1", "/api/anomalies", { interval: 10000 });
  const warnings = useApi<any[]>("A1", "/api/early-warnings", { interval: 10000 });
  const [tab, setTab] = useState<"anomalies" | "warnings">("anomalies");
  const [expandedId, setExpandedId] = useState<string | null>(null);

  return (
    <>
      <PageHeader
        title="Sorties A1 · AnomalyEvent & EarlyWarning"
        sub="Détail des anomalies critiques enrichies pour l'Orchestrateur (Sortie 1) et des alertes précoces prédictives de dérive pour A6 (Sortie 2)."
        right={
          <div className="flex rounded-lg border border-line bg-card p-1 text-[12px]">
            <button
              onClick={() => setTab("anomalies")}
              className={`rounded px-3 py-1 font-bold transition ${
                tab === "anomalies" ? "bg-accent text-white" : "text-muted hover:text-ink"
              }`}
            >
              Sortie 1 : AnomalyEvent ({anomalies.data?.length ?? 0})
            </button>
            <button
              onClick={() => setTab("warnings")}
              className={`rounded px-3 py-1 font-bold transition ${
                tab === "warnings" ? "bg-accent text-white" : "text-muted hover:text-ink"
              }`}
            >
              Sortie 2 : EarlyWarning ({warnings.data?.length ?? 0})
            </button>
          </div>
        }
      />

      {/* Tab 1 : AnomalyEvent */}
      {tab === "anomalies" && (
        <Card
          title="Événements d'Anomalies Critiques (AnomalyEvent)"
          sub="Événements OTLP normalisés enrichis avec contexte Git, diff, RAG mémoire et base StackExchange"
        >
          {anomalies.loading && !anomalies.data ? (
            <Spinner />
          ) : !anomalies.data?.length ? (
            <Empty>Aucune anomalie détectée pour le moment.</Empty>
          ) : (
            <div className="space-y-3">
              {anomalies.data.map((a: any) => {
                const isOpen = expandedId === a.anomaly_id;
                const ctx = a.context || {};
                return (
                  <div
                    key={a.anomaly_id || a.id}
                    className="rounded-xl border border-line bg-card p-4 transition hover:border-line"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <Badge t={a.severity === "ERROR" ? "bad" : "warn"}>{a.severity}</Badge>
                        <span className="font-mono font-bold text-[13px] text-ink">{a.rule}</span>
                        <span className="text-[12px] text-muted">sur <b className="text-ink">{a.service}</b></span>
                      </div>
                      <div className="flex items-center gap-3">
                        <span className="font-mono text-[11px] text-muted">{a.timestamp?.slice(0, 19)}</span>
                        <button
                          onClick={() => setExpandedId(isOpen ? null : a.anomaly_id)}
                          className="btn-ghost text-[11px] text-accent font-semibold flex items-center gap-1"
                        >
                          {isOpen ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
                          {isOpen ? "Masquer contexte" : "Voir contexte enrichi"}
                        </button>
                      </div>
                    </div>

                    <div className="mt-2 text-[13px] text-ink font-medium">
                      {a.message}
                    </div>

                    <div className="mt-2 flex flex-wrap items-center gap-4 text-[11px] text-muted">
                      <span>Valeur observée : <b className="font-mono text-accent">{a.observed_value} {a.unit}</b></span>
                      <span>Seuil limite : <b className="font-mono">{a.threshold_value} {a.unit}</b></span>
                      <span>Trace ID : <b className="font-mono">{a.trace_id?.slice(0, 10)}...</b></span>
                    </div>

                    {/* Contexte enrichi déployable */}
                    {isOpen && (
                      <div className="mt-4 rounded-xl border border-line bg-soft/30 p-3 text-[12px] space-y-3 animate-in fade-in duration-200">
                        {/* 1. Contexte Git */}
                        {ctx.git_context && (
                          <div>
                            <div className="font-bold text-ink flex items-center gap-1 text-[11px] uppercase tracking-wider text-muted">
                              <GitCommit className="h-3.5 w-3.5 text-accent" />
                              Contexte Git VCS
                            </div>
                            <div className="mt-1 rounded border border-line bg-card p-2 font-mono text-[11px]">
                              <div>SHA : <b>{ctx.git_context.sha}</b> · Auteur : {ctx.git_context.author}</div>
                              <div className="text-muted">Message : {ctx.git_context.message}</div>
                              {ctx.git_context.diff_summary && (
                                <div className="mt-1 text-accent text-[10px] truncate">
                                  Diff : {ctx.git_context.diff_summary}
                                </div>
                              )}
                            </div>
                          </div>
                        )}

                        {/* 2. RAG Mémoire incidents passés */}
                        {ctx.rag_memory_past_incidents?.length > 0 && (
                          <div>
                            <div className="font-bold text-ink flex items-center gap-1 text-[11px] uppercase tracking-wider text-muted">
                              <Clock className="h-3.5 w-3.5 text-ok" />
                              RAG Mémoire (Incidents Similaires Résolus)
                            </div>
                            <div className="mt-1 space-y-1">
                              {ctx.rag_memory_past_incidents.map((p: any, idx: number) => (
                                <div key={idx} className="rounded border border-line bg-card p-2 text-[11px]">
                                  <div className="font-bold text-ink">{p.incident_id} · {p.failure_type}</div>
                                  <div className="text-muted">{p.root_cause}</div>
                                </div>
                              ))}
                            </div>
                          </div>
                        )}

                        {/* 3. RAG StackExchange */}
                        {ctx.rag_kb_technical_solutions?.length > 0 && (
                          <div>
                            <div className="font-bold text-ink flex items-center gap-1 text-[11px] uppercase tracking-wider text-muted">
                              <Layers className="h-3.5 w-3.5 text-info" />
                              Base Technique RAG Externe (StackExchange)
                            </div>
                            <div className="mt-1 space-y-1">
                              {ctx.rag_kb_technical_solutions.map((k: any, idx: number) => (
                                <div key={idx} className="rounded border border-line bg-card p-2 text-[11px]">
                                  <div className="font-bold text-ink">{k.question}</div>
                                  <div className="text-muted text-[10px] line-clamp-2">{k.explanation_and_fix}</div>
                                </div>
                              ))}
                            </div>
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </Card>
      )}

      {/* Tab 2 : EarlyWarning */}
      {tab === "warnings" && (
        <Card
          title="Alertes Précoces de Dérive (EarlyWarning pour Agent A6)"
          sub="Signaux faibles prédictifs (dérive PSI progressive, latence creep, saturation mémoire imminente)"
        >
          {warnings.loading && !warnings.data ? (
            <Spinner />
          ) : !warnings.data?.length ? (
            <Empty>Aucune alerte précoce enregistrée.</Empty>
          ) : (
            <div className="space-y-3">
              {warnings.data.map((w: any) => (
                <div
                  key={w.warning_id || w.id}
                  className="rounded-xl border border-warn/30 bg-warn/5 p-4"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <Badge t={w.risk_level === "HIGH" ? "warn" : "neutral"}>Risque {w.risk_level}</Badge>
                      <span className="font-mono font-bold text-[13px] text-ink">{w.trend_category}</span>
                      <span className="text-[12px] text-muted">sur <b className="text-ink">{w.service}</b></span>
                    </div>
                    <span className="font-mono text-[11px] text-muted">{w.timestamp?.slice(0, 19)}</span>
                  </div>

                  <div className="mt-2 text-[13px] font-semibold text-ink">
                    {w.leading_indicator}
                  </div>

                  <div className="mt-2 text-[12px] text-muted">
                    <b className="text-ink">Action préventive recommandée : </b>
                    {w.recommended_action}
                  </div>

                  <div className="mt-2 flex flex-wrap items-center gap-4 text-[11px] text-muted">
                    <span>Métrique observée : <b className="font-mono text-warn">{w.observed_metric}</b></span>
                    <span>Seuil critique : <b className="font-mono">{w.threshold_limit}</b></span>
                    <span>Pente de tendance : <b className="font-mono">{w.trend_slope}</b></span>
                    <span className="text-ok font-semibold">✓ Transmis à A6 via protocole A2A</span>
                  </div>
                </div>
              ))}
            </div>
          )}
        </Card>
      )}
    </>
  );
}
