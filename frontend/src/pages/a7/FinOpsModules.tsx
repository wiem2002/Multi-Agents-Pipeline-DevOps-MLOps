import {
  Activity, ArrowRight, BarChart3, Bot, Check, Clock, Cpu,
  DollarSign, FileCode, Flame, Gauge, Layers, RefreshCw, Server, Shield, Sparkles, Terminal, Zap
} from "lucide-react";
import { useState } from "react";
import { Badge, Card, Chip, Dot, Empty, ErrorBox, Offline, PageHeader, Pill, Spinner } from "../../components/ui";
import { api, useApi } from "../../lib/api";

export default function FinOpsModules() {
  const [activeTab, setActiveTab] = useState<string>("m1");

  // M1 state
  const [m1Commit, setM1Commit] = useState(120);
  const [m1Files, setM1Files] = useState(6);
  const [m1Res, setM1Res] = useState<any>(null);
  const [m1Busy, setM1Busy] = useState(false);

  // M2 state
  const [m2Duration, setM2Duration] = useState(600);
  const [m2Runner, setM2Runner] = useState("linux_4_core");
  const [m2Res, setM2Res] = useState<any>(null);
  const [m2Busy, setM2Busy] = useState(false);

  // M6 state
  const [m6Duration, setM6Duration] = useState(1800);
  const [m6Urgency, setM6Urgency] = useState("low");
  const [m6Res, setM6Res] = useState<any>(null);
  const [m6Busy, setM6Busy] = useState(false);

  // M7 state
  const [m7Pool, setM7Pool] = useState(12);
  const [m7Queue, setM7Queue] = useState(3);
  const [m7Res, setM7Res] = useState<any>(null);
  const [m7Busy, setM7Busy] = useState(false);

  const modulesInfo = useApi<any>("A7", "/api/modules");

  const runM1 = async () => {
    setM1Busy(true);
    try {
      const res = await api("A7", "/request", {
        json: {
          intent: "predict_duration",
          payload: { features: { commit_size: m1Commit, files_changed: m1Files, job_type: "build" } },
        },
      });
      setM1Res(res.prediction);
    } catch (e: any) {
      alert("Erreur M1: " + e.message);
    } finally {
      setM1Busy(false);
    }
  };

  const runM2 = async () => {
    setM2Busy(true);
    try {
      const res = await api("A7", "/request", {
        json: {
          intent: "finops_recommendation",
          payload: { q50_duration: m2Duration, current_runner: m2Runner, repo: "agentdeploy/demo" },
        },
      });
      setM2Res(res.proposal);
    } catch (e: any) {
      alert("Erreur M2: " + e.message);
    } finally {
      setM2Busy(false);
    }
  };

  const runM6 = async () => {
    setM6Busy(true);
    try {
      const res = await api("A7", "/request", {
        json: {
          intent: "carbon_schedule",
          payload: { duration_s: m6Duration, urgency: m6Urgency },
        },
      });
      setM6Res(res.proposal);
    } catch (e: any) {
      alert("Erreur M6: " + e.message);
    } finally {
      setM6Busy(false);
    }
  };

  const runM7 = async () => {
    setM7Busy(true);
    try {
      const res = await api("A7", "/request", {
        json: {
          intent: "runner_autoscaling",
          payload: { current_pool: m7Pool, queue_pending: m7Queue },
        },
      });
      setM7Res(res.proposal);
    } catch (e: any) {
      alert("Erreur M7: " + e.message);
    } finally {
      setM7Busy(false);
    }
  };

  const modules = [
    { id: "m1", label: "M1 · Durée & Ressources", icon: Clock, desc: "Régression Quantile LightGBM [q10, q50, q90]" },
    { id: "m2", label: "M2 · Conseiller FinOps", icon: DollarSign, desc: "Loi d'Amdahl & Catalogue Prix GitHub/Azure" },
    { id: "m3", label: "M3 · Sélection Tests", icon: Shield, desc: "Test Impact Analysis (TIA)" },
    { id: "m4", label: "M4 · Optimiseur Docker", icon: Layers, desc: "AST Dockerfile & Caching Multicouches" },
    { id: "m5", label: "M5 · Optimiseur Cache", icon: Server, desc: "actions/cache@v4 & Clés dynamiques" },
    { id: "m6", label: "M6 · Éco-Carbone", icon: Flame, desc: "API NESO Intensity & Fenêtre Verte 48h" },
    { id: "m7", label: "M7 · Autoscaler", icon: Cpu, desc: "Dimensionnement Élastique Runners ARC" },
  ];

  return (
    <>
      <PageHeader
        title="Modules Algorithmiques & FinOps · Agent A7"
        sub="Inspection interactive des 7 moteurs d'optimisation unifiés dans l'agent A7."
      />

      {modulesInfo.error && <Offline agent="A7" error={modulesInfo.error} onRetry={modulesInfo.reload} />}

      {/* Module Selector Tabs */}
      <div className="mb-6 grid gap-2 sm:grid-cols-2 lg:grid-cols-4 xl:grid-cols-7">
        {modules.map((m) => {
          const Icon = m.icon;
          const active = activeTab === m.id;
          return (
            <button
              key={m.id}
              type="button"
              onClick={() => setActiveTab(m.id)}
              className={`flex flex-col items-start rounded-xl border p-3 text-left transition ${
                active
                  ? "border-accent bg-accent/15 text-white"
                  : "border-line bg-card text-muted hover:border-line hover:text-ink"
              }`}
            >
              <div className="flex w-full items-center justify-between">
                <span className="font-mono text-[11px] font-bold uppercase tracking-wider text-accent-hi">
                  {m.id}
                </span>
                <Icon className={`h-4 w-4 ${active ? "text-accent-hi" : "text-muted"}`} />
              </div>
              <div className="mt-1 text-[13px] font-semibold text-ink">{m.label.split(" · ")[1]}</div>
              <div className="mt-1 line-clamp-1 text-[11px] text-muted">{m.desc}</div>
            </button>
          );
        })}
      </div>

      {/* Detail Content per Module */}
      <div className="grid gap-6 xl:grid-cols-12">
        {/* Left: Interactive Sandbox */}
        <div className="space-y-5 xl:col-span-6">
          {activeTab === "m1" && (
            <Card title="Simulateur M1 · Prédiction de Durée" sub="Régresseur quantile LightGBM entraîné sur GHALogs & TravisTorrent">
              <div className="space-y-4">
                <div>
                  <label className="mb-1 flex justify-between text-[12px] text-muted">
                    <span>Taille du commit (churn de lignes)</span>
                    <b className="font-mono text-ink">{m1Commit} lignes</b>
                  </label>
                  <input
                    type="range"
                    min={10}
                    max={2000}
                    step={10}
                    value={m1Commit}
                    onChange={(e) => setM1Commit(Number(e.target.value))}
                    className="w-full accent-accent"
                  />
                </div>

                <div>
                  <label className="mb-1 flex justify-between text-[12px] text-muted">
                    <span>Fichiers modifiés</span>
                    <b className="font-mono text-ink">{m1Files} fichiers</b>
                  </label>
                  <input
                    type="range"
                    min={1}
                    max={50}
                    value={m1Files}
                    onChange={(e) => setM1Files(Number(e.target.value))}
                    className="w-full accent-accent"
                  />
                </div>

                <button
                  type="button"
                  disabled={m1Busy}
                  onClick={runM1}
                  className="btn-primary w-full justify-center text-[13px]"
                >
                  {m1Busy ? <RefreshCw className="h-4 w-4 animate-spin" /> : "Calculer les quantiles de durée"}
                </button>

                {m1Res && (
                  <div className="mt-4 grid grid-cols-3 gap-3 text-center">
                    <div className="rounded-lg border border-line bg-soft/40 p-2.5">
                      <div className="text-[11px] text-muted">q10 (min)</div>
                      <div className="font-mono text-lg font-bold text-ok">{Math.round(m1Res.q10)} s</div>
                    </div>
                    <div className="rounded-lg border border-accent/40 bg-accent/10 p-2.5">
                      <div className="text-[11px] text-accent-hi">q50 (médiane)</div>
                      <div className="font-mono text-xl font-bold text-accent-hi">{Math.round(m1Res.q50)} s</div>
                    </div>
                    <div className="rounded-lg border border-line bg-soft/40 p-2.5">
                      <div className="text-[11px] text-muted">q90 (sécurité)</div>
                      <div className="font-mono text-lg font-bold text-warn">{Math.round(m1Res.q90)} s</div>
                    </div>
                  </div>
                )}
              </div>
            </Card>
          )}

          {activeTab === "m2" && (
            <Card title="Simulateur M2 · Conseiller FinOps" sub="Calcul du speedup d'Amdahl et recommandation de runner optimal">
              <div className="space-y-4">
                <div>
                  <label className="mb-1 block text-[12px] text-muted">Durée médiane actuelle (secondes)</label>
                  <input
                    type="number"
                    className="input font-mono"
                    value={m2Duration}
                    onChange={(e) => setM2Duration(Number(e.target.value))}
                  />
                </div>
                <div>
                  <label className="mb-1 block text-[12px] text-muted">Type de runner actuel</label>
                  <select
                    className="input font-mono"
                    value={m2Runner}
                    onChange={(e) => setM2Runner(e.target.value)}
                  >
                    <option value="linux_2_core">linux_2_core (0.008 $/min)</option>
                    <option value="linux_4_core">linux_4_core (0.016 $/min)</option>
                    <option value="linux_8_core">linux_8_core (0.032 $/min)</option>
                    <option value="linux_16_core">linux_16_core (0.064 $/min)</option>
                  </select>
                </div>

                <button
                  type="button"
                  disabled={m2Busy}
                  onClick={runM2}
                  className="btn-primary w-full justify-center text-[13px]"
                >
                  {m2Busy ? <RefreshCw className="h-4 w-4 animate-spin" /> : "Évaluer l'optimisation FinOps"}
                </button>

                {m2Res && (
                  <div className="mt-3 rounded-xl border border-line bg-soft/30 p-3 text-[12px]">
                    <div className="font-semibold text-ink">{m2Res.payload?.recommendation || m2Res.proposal_type}</div>
                    <div className="mt-2 flex gap-4 text-ok">
                      <span>Économie estimée : <b>+{Math.round(m2Res.expected_gain?.cost_pct || 0)}%</b></span>
                    </div>
                  </div>
                )}
              </div>
            </Card>
          )}

          {activeTab === "m6" && (
            <Card title="Simulateur M6 · Éco-Carbone" sub="Décalage vert pour jobs non urgents (API NESO 48h)">
              <div className="space-y-4">
                <div>
                  <label className="mb-1 block text-[12px] text-muted">Durée estimée du job (secondes)</label>
                  <input
                    type="number"
                    className="input font-mono"
                    value={m6Duration}
                    onChange={(e) => setM6Duration(Number(e.target.value))}
                  />
                </div>
                <div>
                  <label className="mb-1 block text-[12px] text-muted">Niveau d'urgence</label>
                  <select
                    className="input font-mono"
                    value={m6Urgency}
                    onChange={(e) => setM6Urgency(e.target.value)}
                  >
                    <option value="low">Faible (décalage nocturne possible)</option>
                    <option value="medium">Moyenne</option>
                    <option value="high">Critique / Urgent (pas de décalage)</option>
                  </select>
                </div>

                <button
                  type="button"
                  disabled={m6Busy}
                  onClick={runM6}
                  className="btn-primary w-full justify-center text-[13px]"
                >
                  {m6Busy ? <RefreshCw className="h-4 w-4 animate-spin" /> : "Calculer la fenêtre éco-carbone"}
                </button>

                {m6Res && (
                  <div className="mt-3 rounded-xl border border-line bg-soft/30 p-3 text-[12px]">
                    <div className="font-semibold text-ink">{m6Res.payload?.recommendation}</div>
                    <div className="mt-2 text-info">
                      CO2 évité : <b>{Math.round(m6Res.expected_gain?.co2_g || 0)} g</b>
                    </div>
                  </div>
                )}
              </div>
            </Card>
          )}

          {activeTab === "m7" && (
            <Card title="Simulateur M7 · Dimensionnement Runners" sub="Prédiction et autoscaling de la file d'attente (ARC / KEDA)">
              <div className="space-y-4">
                <div>
                  <label className="mb-1 block text-[12px] text-muted">Taille actuelle du pool de runners</label>
                  <input
                    type="number"
                    className="input font-mono"
                    value={m7Pool}
                    onChange={(e) => setM7Pool(Number(e.target.value))}
                  />
                </div>
                <div>
                  <label className="mb-1 block text-[12px] text-muted">Jobs en attente dans la file</label>
                  <input
                    type="number"
                    className="input font-mono"
                    value={m7Queue}
                    onChange={(e) => setM7Queue(Number(e.target.value))}
                  />
                </div>

                <button
                  type="button"
                  disabled={m7Busy}
                  onClick={runM7}
                  className="btn-primary w-full justify-center text-[13px]"
                >
                  {m7Busy ? <RefreshCw className="h-4 w-4 animate-spin" /> : "Calculer le dimensionnement"}
                </button>

                {m7Res && (
                  <div className="mt-3 rounded-xl border border-line bg-soft/30 p-3 text-[12px]">
                    <div className="font-semibold text-ink">{m7Res.payload?.recommendation}</div>
                    <div className="mt-2 text-muted">
                      Confiance : <b>{Math.round((m7Res.confidence || 0) * 100)}%</b>
                    </div>
                  </div>
                )}
              </div>
            </Card>
          )}

          {(activeTab === "m3" || activeTab === "m4" || activeTab === "m5") && (
            <Card title="Analyse de Code & Configuration" sub="Modules basés sur l'AST et les graphes de dépendances">
              <div className="space-y-3 text-[13px] text-muted">
                <p>
                  Les modules <b>M3 (Test Selector)</b>, <b>M4 (Docker Optimizer)</b> et <b>M5 (Cache Optimizer)</b> s'exécutent lors de l'analyse globale d'un pipeline ou via la requête inter-agents A2A.
                </p>
                <div className="rounded-lg border border-line bg-soft/30 p-3">
                  <div className="font-semibold text-ink">Règles actives :</div>
                  <ul className="mt-1 list-disc pl-5 space-y-1 text-[12px]">
                    <li>M3 : Test Impact Analysis (TIA) corrélant fichiers sources et suites de tests.</li>
                    <li>M4 : AST Dockerfile supprimant les caches apt/pip et créant un utilisateur non-root.</li>
                    <li>M5 : Injection automatique de <code>actions/cache@v4</code> avec clés déterministes.</li>
                  </ul>
                </div>
              </div>
            </Card>
          )}
        </div>

        {/* Right: Technical Specifications */}
        <div className="space-y-5 xl:col-span-6">
          <Card title="Fiche Technique du Module" sub="Spécifications mathématiques et intégration système">
            <div className="space-y-3 text-[13px]">
              {activeTab === "m1" && (
                <>
                  <div className="rounded-lg border border-line bg-soft/20 p-3">
                    <span className="font-semibold text-ink">Formulation Quantile Pinball Loss :</span>
                    <p className="mt-1 text-[12px] text-muted">
                      Optimise simultanément L(0.1), L(0.5) et L(0.9) pour garantir des bornes fiables sans supposer une distribution gaussienne symétrique.
                    </p>
                  </div>
                  <div className="text-[12px] text-muted">
                    <b>Features utilisées :</b> churn de code, nombre de fichiers modifiés, type de job (build/test/docker), historique de durée récent, taux d'échec antérieur.
                  </div>
                </>
              )}

              {activeTab === "m2" && (
                <>
                  <div className="rounded-lg border border-line bg-soft/20 p-3">
                    <span className="font-semibold text-ink">Loi d'Amdahl & Économie d'Échelle :</span>
                    <p className="mt-1 text-[12px] text-muted">
                      Speedup S(p) = 1 / ((1 - f) + f / p) où f est la fraction parallélisable du pipeline.
                    </p>
                  </div>
                  <div className="text-[12px] text-muted">
                    Évite le surdimensionnement des runners pour les builds contraints par les I/O ou les dépendances séquentielles.
                  </div>
                </>
              )}

              {activeTab === "m6" && (
                <>
                  <div className="rounded-lg border border-line bg-soft/20 p-3">
                    <span className="font-semibold text-ink">API Carbon Intensity (NESO) :</span>
                    <p className="mt-1 text-[12px] text-muted">
                      Interroge les prévisions à 48 heures d'intensité carbone (gCO2/kWh) pour planifier les charges lourdes (ex: réentraînement, benchmarks) durant les pics d'énergie renouvelable.
                    </p>
                  </div>
                </>
              )}

              {activeTab === "m7" && (
                <>
                  <div className="rounded-lg border border-line bg-soft/20 p-3">
                    <span className="font-semibold text-ink">Algorithme Autoscaler :</span>
                    <p className="mt-1 text-[12px] text-muted">
                      Surveille la pente d'accroissement de la file d'attente et ajuste dynamiquement les répliques Kubernetes (ARC) pour éviter l'engorgement sans surcoût.
                    </p>
                  </div>
                </>
              )}

              {(activeTab === "m3" || activeTab === "m4" || activeTab === "m5") && (
                <div className="text-[12px] text-muted">
                  Ce module produit des diffs de configuration et des fichiers patchs injectables directement dans la CI/CD par l'orchestrateur ou validés par l'ingénieur.
                </div>
              )}
            </div>
          </Card>
        </div>
      </div>
    </>
  );
}
