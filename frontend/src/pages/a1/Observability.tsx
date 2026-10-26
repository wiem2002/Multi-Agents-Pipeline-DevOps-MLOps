import { Activity, AlertTriangle, CheckCircle2, ChevronRight, Cpu, Layers, Play, RefreshCw, Send, ShieldAlert, Sparkles, Terminal } from "lucide-react";
import { useState } from "react";
import { AgentTag, Badge, Card, Chip, Dot, Empty, ErrorBox, Offline, PageHeader, Pill, Spinner } from "../../components/ui";
import { api, useApi } from "../../lib/api";

const PRESET_SCENARIOS = [
  {
    name: "Dérive Statistique PSI (MLOps)",
    desc: "Feature store en dérive progressive (PSI = 0.24, seuil = 0.20)",
    metrics: { p95_ms: 0.25, psi: 0.24, peak_mib: 2.1 },
    checks: {},
    expected: "AnomalyEvent PSI + EarlyWarning A6"
  },
  {
    name: "Saturation Mémoire OOM (Trainer)",
    desc: "Pic mémoire excessif (3.5 MiB, quota limite = 3.0 MiB)",
    metrics: { p95_ms: 0.30, psi: 0.05, peak_mib: 3.5 },
    checks: {},
    expected: "AnomalyEvent RULE_MEMORY_LIMIT"
  },
  {
    name: "Régression de Latence p95",
    desc: "Dégradation brutale du temps de réponse p95 (+80% à 0.48ms)",
    metrics: { p95_ms: 0.48, base_p95_ms: 0.16, psi: 0.04, peak_mib: 2.0 },
    checks: {},
    expected: "AnomalyEvent RULE_LATENCY_P95"
  },
  {
    name: "Tests CI/CD Flaky",
    desc: "Échec intermittent du pipeline pytest (2 échecs sur 10)",
    metrics: { p95_ms: 0.18, psi: 0.03, peak_mib: 1.8 },
    checks: { flaky_fails: 2, flaky_test_name: "test_inference_drift" },
    expected: "AnomalyEvent RULE_CI_FLAKY + EarlyWarning CI"
  },
  {
    name: "Télémétrie Nominale (Sain)",
    desc: "Système sain, tous les indicateurs sont au vert",
    metrics: { p95_ms: 0.16, psi: 0.04, peak_mib: 1.9 },
    checks: {},
    expected: "0 Anomalie bloquante"
  }
];

export default function Observability() {
  const ov = useApi("A1", "/api/overview", { interval: 10000 });
  const traces = useApi<any[]>("A1", "/api/traces", { interval: 8000 });
  const [selectedScenario, setSelectedScenario] = useState(0);
  const [busy, setBusy] = useState(false);
  const [lastCycleResult, setLastCycleResult] = useState<any>(null);
  const [detectErr, setDetectErr] = useState<string | null>(null);

  // Exécution du cycle A1
  const runDetection = async () => {
    setBusy(true);
    setDetectErr(null);
    try {
      const sc = PRESET_SCENARIOS[selectedScenario];
      const res = await api<any>("A1", "/api/detect", {
        json: {
          service: "mlservice",
          metrics: sc.metrics,
          checks: sc.checks,
          deployed_commit: {
            sha: "a1c" + Math.floor(Math.random() * 90000 + 10000),
            author: "MLOps Engineer",
            message: `Scénario déclenché : ${sc.name}`,
            files: ["src/model.py", "configs/train.yaml"],
          },
          push_early_warning_to_a6: true,
          push_anomaly_to_orchestrator: true,
        },
      });
      setLastCycleResult(res);
      ov.reload();
      traces.reload();
    } catch (e: any) {
      setDetectErr(e.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <PageHeader
        title="Agent A1 · Observabilité OpenTelemetry & Détection"
        sub="Collecte temps réel, normalisation conforme aux conventions OTLP, moteur de seuils SLA et diffusion inter-agents (A2A) vers l'Orchestrateur et l'Agent A6."
      />

      {/* KPI Cards Header */}
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Card>
          <div className="flex items-center justify-between text-muted text-[12px]">
            <span>Traces OpenTelemetry</span>
            <Activity className="h-4 w-4 text-accent" />
          </div>
          <div className="mt-2 text-2xl font-bold text-ink">{ov.data?.traces_count ?? "…"}</div>
          <div className="mt-1 text-[11px] text-muted">Spans OTLP & propagation W3C</div>
        </Card>

        <Card>
          <div className="flex items-center justify-between text-muted text-[12px]">
            <span>AnomalyEvent Détectés</span>
            <AlertTriangle className="h-4 w-4 text-bad" />
          </div>
          <div className="mt-2 text-2xl font-bold text-bad">{ov.data?.anomalies_count ?? "…"}</div>
          <div className="mt-1 text-[11px] text-muted">Transmis à l'Orchestrateur</div>
        </Card>

        <Card>
          <div className="flex items-center justify-between text-muted text-[12px]">
            <span>EarlyWarning (Dérive)</span>
            <Sparkles className="h-4 w-4 text-warn" />
          </div>
          <div className="mt-2 text-2xl font-bold text-warn">{ov.data?.early_warnings_count ?? "…"}</div>
          <div className="mt-1 text-[11px] text-muted">Transmis à A6 (Reliability)</div>
        </Card>

        <Card>
          <div className="flex items-center justify-between text-muted text-[12px]">
            <span>Flux Multi-Sources</span>
            <Layers className="h-4 w-4 text-ok" />
          </div>
          <div className="mt-2 text-2xl font-bold text-ok">8 / 8</div>
          <div className="mt-1 text-[11px] text-muted">Logs, métriques, Git, traces...</div>
        </Card>
      </div>

      {/* Interactive Simulation & Trigger */}
      <div className="mt-6 rounded-2xl border border-accent/30 bg-card p-5 shadow-lg">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line pb-3">
          <div>
            <div className="flex items-center gap-2 text-base font-bold text-ink">
              <Cpu className="h-5 w-5 text-accent" />
              Générateur d'Événements Télémétriques (Injecteur A1)
            </div>
            <div className="text-[12px] text-muted">
              Injectez un scénario télémétrique pour observer la détection, la génération d'AnomalyEvent et la transmission A2A.
            </div>
          </div>
          <button
            onClick={runDetection}
            disabled={busy}
            className="btn-primary text-[13px] font-bold shadow-md shadow-accent/20"
          >
            {busy ? <RefreshCw className="h-4 w-4 animate-spin" /> : <Play className="h-4 w-4" />}
            Exécuter le cycle d'observabilité
          </button>
        </div>

        <div className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
          {PRESET_SCENARIOS.map((sc, idx) => (
            <button
              key={sc.name}
              onClick={() => setSelectedScenario(idx)}
              className={`rounded-xl border p-3 text-left transition ${
                selectedScenario === idx
                  ? "border-accent bg-accent/15 ring-2 ring-accent/30"
                  : "border-line bg-soft/20 hover:border-accent/40"
              }`}
            >
              <div className="font-bold text-[12px] text-ink">{sc.name}</div>
              <div className="mt-1 text-[11px] text-muted line-clamp-2">{sc.desc}</div>
              <div className="mt-2 text-[10px] font-mono text-accent font-semibold">{sc.expected}</div>
            </button>
          ))}
        </div>

        {detectErr && <div className="mt-3"><ErrorBox>{detectErr}</ErrorBox></div>}

        {/* Live Cycle Execution Result */}
        {lastCycleResult && (
          <div className="mt-4 rounded-xl border border-ok/40 bg-ok/5 p-4 animate-in fade-in duration-300">
            <div className="flex items-center justify-between">
              <span className="font-bold text-ok flex items-center gap-1.5 text-[13px]">
                <CheckCircle2 className="h-4 w-4" />
                Cycle d'observabilité terminé avec succès en {lastCycleResult.cycle_duration_ms} ms
              </span>
              <span className="font-mono text-[11px] text-muted">
                Trace ID : <b className="text-ink">{lastCycleResult.trace_id?.slice(0, 12)}...</b> · W3C: {lastCycleResult.w3c_traceparent?.slice(0, 20)}...
              </span>
            </div>

            <div className="mt-3 grid gap-3 sm:grid-cols-2">
              <div className="rounded-lg border border-line bg-card p-3">
                <div className="flex items-center justify-between text-[12px] font-bold text-bad">
                  <span>Sortie 1 : AnomalyEvent ({lastCycleResult.anomalies_count})</span>
                  <Badge t={lastCycleResult.anomalies_count > 0 ? "bad" : "ok"}>
                    {lastCycleResult.anomalies_count > 0 ? "Envoyé à Orchestrateur" : "Aucune anomalie"}
                  </Badge>
                </div>
                {lastCycleResult.anomalies?.map((a: any, i: number) => (
                  <div key={i} className="mt-2 text-[11px] border-t border-line/60 pt-1.5">
                    <span className="font-bold text-ink">{a.rule}</span> : {a.message}
                    {a.context?.git_context && (
                      <div className="text-[10px] text-muted font-mono mt-0.5">
                        Commit: {a.context.git_context.sha} ({a.context.git_context.message})
                      </div>
                    )}
                  </div>
                ))}
              </div>

              <div className="rounded-lg border border-line bg-card p-3">
                <div className="flex items-center justify-between text-[12px] font-bold text-warn">
                  <span>Sortie 2 : EarlyWarning ({lastCycleResult.early_warnings_count})</span>
                  <Badge t={lastCycleResult.early_warnings_count > 0 ? "warn" : "neutral"}>
                    {lastCycleResult.early_warnings_count > 0 ? "Transmis via A2A à A6" : "Aucun signal faible"}
                  </Badge>
                </div>
                {lastCycleResult.early_warnings?.map((w: any, i: number) => (
                  <div key={i} className="mt-2 text-[11px] border-t border-line/60 pt-1.5">
                    <span className="font-bold text-ink">{w.leading_indicator}</span>
                    <div className="text-[10px] text-muted mt-0.5">
                      Action recommandée : {w.recommended_action}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          </div>
        )}
      </div>

      {/* Thresholds & Recent Spans */}
      <div className="mt-6 grid gap-6 xl:grid-cols-12">
        {/* Rules & Threshold Engine */}
        <Card className="xl:col-span-5" title="Moteur de Règles & Seuils d'Alerting" sub="Évaluation déterministe SLA">
          {ov.data?.thresholds ? (
            <div className="space-y-3 text-[12px]">
              <div className="flex items-center justify-between rounded-lg border border-line p-2.5">
                <div>
                  <div className="font-bold text-ink">Pic Mémoire Maximum (OOM)</div>
                  <div className="text-[11px] text-muted">Conteneur trainer / GPU</div>
                </div>
                <div className="font-mono font-bold text-accent">{ov.data.thresholds.memory_limit_mib} MiB</div>
              </div>

              <div className="flex items-center justify-between rounded-lg border border-line p-2.5">
                <div>
                  <div className="font-bold text-ink">Dérive de Données (PSI)</div>
                  <div className="text-[11px] text-muted">Population Stability Index</div>
                </div>
                <div className="font-mono font-bold text-accent">{ov.data.thresholds.psi_drift_limit} PSI</div>
              </div>

              <div className="flex items-center justify-between rounded-lg border border-line p-2.5">
                <div>
                  <div className="font-bold text-ink">Facteur de Latence p95</div>
                  <div className="text-[11px] text-muted">Tolérance max vs baseline (+50%)</div>
                </div>
                <div className="font-mono font-bold text-accent">× {ov.data.thresholds.latency_factor_limit}</div>
              </div>

              <div className="flex items-center justify-between rounded-lg border border-line p-2.5">
                <div>
                  <div className="font-bold text-ink">Tolérance Tests CI Flaky</div>
                  <div className="text-[11px] text-muted">Échecs intermittents tolérés</div>
                </div>
                <div className="font-mono font-bold text-accent">{ov.data.thresholds.flaky_failure_threshold} / 10</div>
              </div>
            </div>
          ) : (
            <Spinner />
          )}
        </Card>

        {/* Live OpenTelemetry Spans */}
        <Card
          className="xl:col-span-7"
          title="Traces & Spans OpenTelemetry (OTLP)"
          sub="Événements télémétriques persistés dans SQLite (observability_detection.db)"
        >
          {traces.loading && !traces.data ? (
            <Spinner />
          ) : !traces.data?.length ? (
            <Empty>Aucune trace enregistrée. Lancez un cycle ci-dessus.</Empty>
          ) : (
            <div className="scroll-thin max-h-[380px] space-y-2 overflow-y-auto">
              {traces.data.map((span: any, i: number) => {
                const isErr = span.status === "ERROR";
                return (
                  <div
                    key={span.span_id || i}
                    className={`rounded-xl border p-3 text-[12px] transition ${
                      isErr ? "border-bad/40 bg-bad/5" : "border-line bg-soft/20"
                    }`}
                  >
                    <div className="flex items-center justify-between">
                      <span className="font-mono font-bold text-ink flex items-center gap-2">
                        <Dot t={isErr ? "bad" : "ok"} />
                        {span.name}
                      </span>
                      <span className="font-mono text-[11px] text-muted">{span.duration_ms} ms</span>
                    </div>
                    <div className="mt-1 flex flex-wrap items-center gap-3 text-[11px] text-muted">
                      <span>Service : <b className="text-ink">{span.service}</b></span>
                      <span>Trace : <b className="font-mono">{span.trace_id?.slice(0, 10)}...</b></span>
                      <span>Span : <b className="font-mono">{span.span_id?.slice(0, 8)}...</b></span>
                    </div>
                    {span.status_description && (
                      <div className="mt-1.5 text-[11px] font-semibold text-bad">
                        {span.status_description}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </Card>
      </div>
    </>
  );
}
