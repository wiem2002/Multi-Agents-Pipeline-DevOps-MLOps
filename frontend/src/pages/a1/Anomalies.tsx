import {
  Activity,
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Clock,
  Cpu,
  Filter,
  GitCommit,
  Layers,
  Play,
  RefreshCw,
  Search,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Sliders,
  Terminal,
} from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import {
  Badge,
  Card,
  Empty,
  ErrorBox,
  PageHeader,
  Pill,
  Spinner,
} from "../../components/ui";
import { api, useApi } from "../../lib/api";
import { strVal } from "../../lib/format";

const PRESET_SCENARIOS = [
  {
    name: "Dérive Statistique PSI (MLOps)",
    desc: "Feature store en dérive progressive (PSI = 0.24, seuil critique = 0.20)",
    metrics: { p95_ms: 0.25, psi: 0.24, peak_mib: 2.1 },
    checks: {},
    expected: "AnomalyEvent PSI + EarlyWarning A6",
  },
  {
    name: "Saturation Mémoire OOM (Trainer)",
    desc: "Pic mémoire excessif (3.5 MiB, quota limite container = 3.0 MiB)",
    metrics: { p95_ms: 0.30, psi: 0.05, peak_mib: 3.5 },
    checks: {},
    expected: "AnomalyEvent RULE_MEMORY_LIMIT",
  },
  {
    name: "Régression de Latence p95",
    desc: "Dégradation brutale du temps de réponse p95 (+80% à 0.48ms)",
    metrics: { p95_ms: 0.48, base_p95_ms: 0.16, psi: 0.04, peak_mib: 2.0 },
    checks: {},
    expected: "AnomalyEvent RULE_LATENCY_P95",
  },
  {
    name: "Tests CI/CD Flaky",
    desc: "Échec intermittent du pipeline pytest (2 échecs sur 10)",
    metrics: { p95_ms: 0.18, psi: 0.03, peak_mib: 1.8 },
    checks: { flaky_fails: 2, flaky_test_name: "test_inference_drift" },
    expected: "AnomalyEvent RULE_CI_FLAKY + EarlyWarning CI",
  },
  {
    name: "Télémétrie Nominale (Sain)",
    desc: "Système sain, tous les indicateurs sont au vert",
    metrics: { p95_ms: 0.16, psi: 0.04, peak_mib: 1.9 },
    checks: {},
    expected: "0 Anomalie bloquante",
  },
];

export default function Anomalies() {
  const anomalies = useApi<any[]>("A1", "/api/anomalies", { interval: 8000 });
  const warnings = useApi<any[]>("A1", "/api/early-warnings", { interval: 8000 });
  const [tab, setTab] = useState<"anomalies" | "warnings">("anomalies");
  const [expandedId, setExpandedId] = useState<string | null>(null);

  // Moteur d'exécution interactif (identique à la page initiale d'observabilité)
  const [selectedScenario, setSelectedScenario] = useState(0);
  const [busy, setBusy] = useState(false);
  const [lastCycleResult, setLastCycleResult] = useState<any>(null);
  const [detectErr, setDetectErr] = useState<string | null>(null);

  // Filtres
  const [searchTerm, setSearchTerm] = useState("");
  const [severityFilter, setSeverityFilter] = useState<"ALL" | "ERROR" | "WARN">("ALL");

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
            author: "MLOps / SRE Engineer",
            message: `Scénario exécuté : ${sc.name}`,
            files: ["src/model.py", "configs/train.yaml"],
          },
          push_early_warning_to_a6: true,
          push_anomaly_to_orchestrator: true,
        },
      });
      setLastCycleResult(res);
      anomalies.reload();
      warnings.reload();
    } catch (e: any) {
      setDetectErr(e.message);
    } finally {
      setBusy(false);
    }
  };

  // Liste des anomalies à afficher : priorité au résultat récent du cycle, complété par la BDD
  const rawAnomaliesList = (anomalies.data && anomalies.data.length > 0)
    ? anomalies.data
    : (lastCycleResult?.anomalies || []);

  const filteredAnomalies = rawAnomaliesList.filter((a: any) => {
    const matchesSearch =
      (a.message || "").toLowerCase().includes(searchTerm.toLowerCase()) ||
      (a.rule || "").toLowerCase().includes(searchTerm.toLowerCase()) ||
      (a.service || "").toLowerCase().includes(searchTerm.toLowerCase());
    const matchesSeverity =
      severityFilter === "ALL" || a.severity === severityFilter;
    return matchesSearch && matchesSeverity;
  });

  const rawWarningsList = (warnings.data && warnings.data.length > 0)
    ? warnings.data
    : (lastCycleResult?.early_warnings || []);

  const filteredWarnings = rawWarningsList.filter((w: any) => {
    return (
      (w.leading_indicator || "").toLowerCase().includes(searchTerm.toLowerCase()) ||
      (w.trend_category || "").toLowerCase().includes(searchTerm.toLowerCase()) ||
      (w.service || "").toLowerCase().includes(searchTerm.toLowerCase())
    );
  });

  return (
    <>
      <PageHeader
        title="Sorties A1 · AnomalyEvent & EarlyWarning"
        sub="Moteur de détection conforme aux conventions OTLP, enrichi de contexte Git/RAG (Sortie 1) et alertes prédictives vers A6 (Sortie 2)."
        right={
          <div className="flex items-center gap-2">
            <Link
              to="/a1/evaluation"
              className="flex items-center gap-1.5 rounded-lg border border-accent/40 bg-accent/10 px-3 py-1.5 text-[12px] font-bold text-accent hover:bg-accent/20 transition"
            >
              <ShieldCheck className="h-4 w-4" />
              Évaluation Scientifique A1
              <ArrowRight className="h-3 w-3" />
            </Link>
            <div className="flex rounded-lg border border-line bg-card p-1 text-[12px]">
              <button
                onClick={() => setTab("anomalies")}
                className={`rounded px-3 py-1 font-bold transition ${
                  tab === "anomalies" ? "bg-accent text-white" : "text-muted hover:text-ink"
                }`}
              >
                Sortie 1 : AnomalyEvent ({rawAnomaliesList.length})
              </button>
              <button
                onClick={() => setTab("warnings")}
                className={`rounded px-3 py-1 font-bold transition ${
                  tab === "warnings" ? "bg-accent text-white" : "text-muted hover:text-ink"
                }`}
              >
                Sortie 2 : EarlyWarning ({rawWarningsList.length})
              </button>
            </div>
          </div>
        }
      />

      {/* SECTION INTERACTIVE : DÉCLENCHEUR DU CYCLE DE DÉTECTION (FONCTION RAPIDE) */}
      <Card
        className="mb-6 border-accent/30 bg-gradient-to-r from-card to-soft/40"
        title="Console de Déclenchement & Simulation Interactive d'Anomalies (A1)"
        sub="Sélectionnez un profil de télémétrie pour exécuter en direct le cycle d'observabilité OTel et visualiser instantanément les événements enrichis."
      >
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
          {PRESET_SCENARIOS.map((sc, idx) => (
            <button
              key={idx}
              onClick={() => setSelectedScenario(idx)}
              className={`rounded-xl border p-3 text-left transition ${
                selectedScenario === idx
                  ? "border-accent bg-accent/10 shadow-sm"
                  : "border-line bg-card hover:border-accent/40"
              }`}
            >
              <div className="flex items-center justify-between">
                <span className="font-bold text-[12px] text-ink">{sc.name}</span>
                {selectedScenario === idx && <span className="h-2 w-2 rounded-full bg-accent" />}
              </div>
              <p className="mt-1 text-[11px] text-muted line-clamp-2">{sc.desc}</p>
              <div className="mt-2 text-[10px] font-mono text-accent truncate">
                {sc.expected}
              </div>
            </button>
          ))}
        </div>

        <div className="mt-4 flex flex-wrap items-center justify-between gap-3 border-t border-line/60 pt-3">
          <div className="flex items-center gap-3 text-[12px] text-muted">
            <span className="flex items-center gap-1 font-semibold text-ink">
              <Sliders className="h-4 w-4 text-accent" />
              Scénario actif : {PRESET_SCENARIOS[selectedScenario].name}
            </span>
            <span className="hidden sm:inline">|</span>
            <span className="text-[11px]">
              Vérifications : OOM 3.0 MiB · Dérive PSI 0.20 · Latence p95 · Flaky Pytest
            </span>
          </div>

          <div className="flex items-center gap-2">
            <button
              onClick={() => {
                anomalies.reload();
                warnings.reload();
              }}
              className="btn-ghost text-[12px] flex items-center gap-1.5"
              title="Rafraîchir les données de la base"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${anomalies.loading ? "animate-spin" : ""}`} />
              Rafraîchir
            </button>
            <button
              onClick={runDetection}
              disabled={busy}
              className="btn-primary text-[12px] flex items-center gap-1.5 font-bold shadow-md shadow-accent/20"
            >
              {busy ? <RefreshCw className="h-4 w-4 animate-spin" /> : <Play className="h-4 w-4 fill-white" />}
              {busy ? "Analyse en cours…" : "Exécuter le Cycle A1"}
            </button>
          </div>
        </div>

        {detectErr && (
          <div className="mt-3">
            <ErrorBox>{detectErr}</ErrorBox>
          </div>
        )}

        {/* FEEDBACK CYCLE EXÉCUTÉ */}
        {lastCycleResult && (
          <div className="mt-3 rounded-lg border border-ok/30 bg-ok/10 p-3 text-[12px] text-ink flex flex-wrap items-center justify-between gap-2 animate-in fade-in">
            <div className="flex items-center gap-2">
              <CheckCircle2 className="h-4 w-4 text-ok" />
              <span>
                <b>Cycle A1 terminé avec succès</b> en{" "}
                <b className="font-mono text-accent">{lastCycleResult.cycle_duration_ms} ms</b>.
              </span>
              <span className="text-muted">
                (Trace ID : <code className="text-[11px] font-mono">{lastCycleResult.trace_id?.slice(0, 12)}…</code>)
              </span>
            </div>
            <div className="flex items-center gap-2">
              <Badge t={lastCycleResult.anomalies_count > 0 ? "bad" : "neutral"}>
                {lastCycleResult.anomalies_count} AnomalyEvent(s)
              </Badge>
              <Badge t={lastCycleResult.early_warnings_count > 0 ? "warn" : "neutral"}>
                {lastCycleResult.early_warnings_count} EarlyWarning(s)
              </Badge>
            </div>
          </div>
        )}
      </Card>

      {/* BARRE DE FILTRES ET RECHERCHE */}
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-line bg-card p-3">
        <div className="flex flex-1 items-center gap-2 min-w-[240px]">
          <Search className="h-4 w-4 text-muted" />
          <input
            type="text"
            placeholder="Rechercher par règle, message, service ou SHA..."
            value={searchTerm}
            onChange={(e) => setSearchTerm(e.target.value)}
            className="input w-full text-[13px] bg-transparent border-0 focus:ring-0 p-0"
          />
        </div>

        {tab === "anomalies" && (
          <div className="flex items-center gap-2 text-[12px]">
            <Filter className="h-3.5 w-3.5 text-muted" />
            <span className="text-muted">Sévérité :</span>
            {(["ALL", "ERROR", "WARN"] as const).map((sev) => (
              <button
                key={sev}
                onClick={() => setSeverityFilter(sev)}
                className={`rounded px-2.5 py-0.5 text-[11px] font-bold transition ${
                  severityFilter === sev
                    ? "bg-accent text-white"
                    : "border border-line text-muted hover:text-ink"
                }`}
              >
                {sev === "ALL" ? "Toutes" : sev}
              </button>
            ))}
          </div>
        )}
      </div>

      {/* TAB 1 : ANOMALYEVENT */}
      {tab === "anomalies" && (
        <Card
          title="Événements d'Anomalies Critiques (AnomalyEvent - Sortie 1)"
          sub="Événements OTLP normalisés et corrélés : seuils SLA franchis, commit responsable identifié et contexte RAG enrichi pour l'Orchestrateur."
        >
          {anomalies.loading && !rawAnomaliesList.length ? (
            <Spinner />
          ) : !filteredAnomalies.length ? (
            <Empty>
              {searchTerm || severityFilter !== "ALL"
                ? "Aucune anomalie ne correspond aux filtres appliqués."
                : "Aucune anomalie critique enregistrée. Cliquez sur 'Exécuter le Cycle A1' ci-dessus pour lancer une analyse."}
            </Empty>
          ) : (
            <div className="space-y-3">
              {filteredAnomalies.map((a: any, idx: number) => {
                const isOpen = expandedId === (a.anomaly_id || `anom-${idx}`);
                const ctx = a.context || {};
                return (
                  <div
                    key={a.anomaly_id || `anom-${idx}`}
                    className="rounded-xl border border-line bg-card p-4 transition hover:border-line"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <Badge t={a.severity === "ERROR" ? "bad" : "warn"}>{a.severity || "ERROR"}</Badge>
                        <span className="font-mono font-bold text-[13px] text-ink">{a.rule}</span>
                        <span className="text-[12px] text-muted">
                          sur <b className="text-ink">{a.service}</b>
                        </span>
                        <Pill t="neutral">{a.failure_type || "ANOMALY"}</Pill>
                      </div>
                      <div className="flex items-center gap-3">
                        <span className="font-mono text-[11px] text-muted">
                          {a.created_at ? a.created_at.slice(0, 19) : (a.timestamp ? a.timestamp.slice(0, 19) : "En direct")}
                        </span>
                        <button
                          onClick={() => setExpandedId(isOpen ? null : (a.anomaly_id || `anom-${idx}`))}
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
                      <span>
                        Valeur observée : <b className="font-mono text-accent">{strVal(a.observed_value)} {strVal(a.unit)}</b>
                      </span>
                      <span>
                        Seuil limite : <b className="font-mono">{strVal(a.threshold_value)} {strVal(a.unit)}</b>
                      </span>
                      <span>
                        Trace ID : <b className="font-mono">{strVal(a.trace_id)?.slice(0, 12)}...</b>
                      </span>
                      <span className="text-ok font-semibold">✓ Normalisé OpenTelemetry W3C</span>
                    </div>

                    {/* CONTEXTE ENRICHI DÉPLOYABLE */}
                    {isOpen && (
                      <div className="mt-4 rounded-xl border border-line bg-soft/30 p-3 text-[12px] space-y-3 animate-in fade-in duration-200">
                        {/* 1. Contexte Git */}
                        {ctx.git_context && (
                          <div>
                            <div className="font-bold text-ink flex items-center gap-1 text-[11px] uppercase tracking-wider text-muted">
                              <GitCommit className="h-3.5 w-3.5 text-accent" />
                              Contexte Git VCS (Commit Responsable)
                            </div>
                            <div className="mt-1 rounded border border-line bg-card p-2 font-mono text-[11px]">
                              <div>
                                SHA : <b>{ctx.git_context.sha}</b> · Auteur : {ctx.git_context.author}
                              </div>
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
                              {ctx.rag_memory_past_incidents.map((p: any, pIdx: number) => (
                                <div key={pIdx} className="rounded border border-line bg-card p-2 text-[11px]">
                                  <div className="font-bold text-ink">{p.incident_id || p.incident} · {p.failure_type}</div>
                                  <div className="text-muted">{p.root_cause || p.fix}</div>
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
                              {ctx.rag_kb_technical_solutions.map((k: any, kIdx: number) => (
                                <div key={kIdx} className="rounded border border-line bg-card p-2 text-[11px]">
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

      {/* TAB 2 : EARLYWARNING */}
      {tab === "warnings" && (
        <Card
          title="Alertes Précoces de Dérive (EarlyWarning pour Agent A6 - Sortie 2)"
          sub="Signaux faibles prédictifs (dérive PSI progressive, saturation mémoire imminente, instabilité des tests) transmis automatiquement à l'Agent A6."
        >
          {warnings.loading && !rawWarningsList.length ? (
            <Spinner />
          ) : !filteredWarnings.length ? (
            <Empty>
              {searchTerm
                ? "Aucune alerte précoce ne correspond à votre recherche."
                : "Aucune alerte précoce enregistrée pour le moment."}
            </Empty>
          ) : (
            <div className="space-y-3">
              {filteredWarnings.map((w: any, idx: number) => (
                <div
                  key={w.warning_id || `warn-${idx}`}
                  className="rounded-xl border border-warn/30 bg-warn/5 p-4"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <Badge t={w.risk_level === "HIGH" ? "warn" : "neutral"}>
                        Risque {w.risk_level || "MEDIUM"}
                      </Badge>
                      <span className="font-mono font-bold text-[13px] text-ink">{w.trend_category}</span>
                      <span className="text-[12px] text-muted">
                        sur <b className="text-ink">{w.service}</b>
                      </span>
                    </div>
                    <span className="font-mono text-[11px] text-muted">
                      {w.created_at ? w.created_at.slice(0, 19) : (w.timestamp ? w.timestamp.slice(0, 19) : "En direct")}
                    </span>
                  </div>

                  <div className="mt-2 text-[13px] font-semibold text-ink">
                    {w.leading_indicator}
                  </div>

                  <div className="mt-2 text-[12px] text-muted">
                    <b className="text-ink">Action préventive recommandée : </b>
                    {w.recommended_action}
                  </div>

                  <div className="mt-2 flex flex-wrap items-center gap-4 text-[11px] text-muted">
                    <span>
                      Métrique observée : <b className="font-mono text-warn">{strVal(w.observed_metric)}</b>
                    </span>
                    <span>
                      Seuil critique : <b className="font-mono">{strVal(w.threshold_limit)}</b>
                    </span>
                    {w.trend_slope !== undefined && (
                      <span>
                        Pente de tendance : <b className="font-mono">{strVal(w.trend_slope)}</b>
                      </span>
                    )}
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
