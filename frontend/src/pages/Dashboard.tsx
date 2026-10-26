import {
  AlertTriangle, ArrowRight, Check, CheckCircle2, ChevronDown, ChevronUp, Clock,
  Cpu, DollarSign, Download, FileArchive, FileCode, Flame, FolderGit2, GitBranch,
  Layers, Play, RefreshCw, Rocket, Server, Shield, Sparkles, Upload, X, Zap
} from "lucide-react";
import { useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import LatencyChart from "../components/LatencyChart";
import { AgentTag, Badge, Bar, Card, Chip, cx, Dot, Empty, ErrorBox, Offline, PageHeader, Pill, Spinner } from "../components/ui";
import { api, useAgentsHealth, useApi } from "../lib/api";
import { ago, fmt, HEALTH_LABEL, SEVERITY_LABEL, short, tone } from "../lib/format";

const ONLINE = ["prediction-api", "fraud-api", "ranking-api", "web-checkout", "feature-store", "model-registry"];
const TILE: Record<string, string> = { healthy: "bg-ok", degraded: "bg-warn", critical: "bg-bad" };

export default function Dashboard() {
  const ov = useApi("A6", "/api/overview", { interval: 20000 });
  const inc = useApi<any[]>("A2", "/api/incidents", { interval: 15000 });
  const rv = useApi("A2", "/api/review", { interval: 15000 });
  const ov7 = useApi("A7", "/api/overview", { interval: 15000 });
  const health = useAgentsHealth();
  const [svc, setSvc] = useState("prediction-api");
  const detail = useApi("A6", `/api/services/${svc}`);
  const t6 = useApi<any[]>("A6", "/api/traces", { interval: 15000 });
  const t2 = useApi<any[]>("A2", "/api/traces", { interval: 15000 });
  const t7 = useApi<any[]>("A7", "/api/traces", { interval: 15000 });
  const nav = useNavigate();

  // Workflow Orchestré State
  const [showWorkflowLauncher, setShowWorkflowLauncher] = useState(true);
  const [inputMode, setInputMode] = useState<"git" | "zip" | "preset">("git");
  const [gitUrl, setGitUrl] = useState("https://github.com/techiescamp/mlops-for-devops");
  const [cloneBusy, setCloneBusy] = useState(false);
  const [uploadBusy, setUploadBusy] = useState(false);
  const [scanInfo, setScanInfo] = useState<any>(null);
  const [zipFile, setZipFile] = useState<File | null>(null);

  const [repo, setRepo] = useState("agentdeploy/core-service");
  const [workflow, setWorkflow] = useState(".github/workflows/ci.yml");
  const [runner, setRunner] = useState("linux_2_core");

  const [activeWorkflow, setActiveWorkflow] = useState<any>(null);
  const [wfBusy, setWfBusy] = useState(false);
  const [hitlBusy, setHitlBusy] = useState(false);
  const [wfError, setWfError] = useState<string | null>(null);

  // 1. Cloner un vrai dépôt Git
  const handleCloneGit = async () => {
    setCloneBusy(true);
    setWfError(null);
    try {
      const res = await api<any>("A7", "/api/clone-repo", { json: { url: gitUrl } });
      setScanInfo(res.scan);
      setRepo(res.repo_name);
      if (res.scan?.wf_path) setWorkflow(res.scan.wf_path);
      if (res.scan?.current_runner) setRunner(res.scan.current_runner);
    } catch (e: any) {
      setWfError("Erreur clonage Git: " + e.message);
    } finally {
      setCloneBusy(false);
    }
  };

  // 2. Uploader une archive ZIP de code
  const handleUploadZip = async (file: File) => {
    setUploadBusy(true);
    setWfError(null);
    try {
      const formData = new FormData();
      formData.append("file", file);
      const res = await fetch("http://127.0.0.1:8602/api/upload-zip", {
        method: "POST",
        body: formData,
      });
      if (!res.ok) throw new Error(`HTTP error ${res.status}`);
      const data = await res.json();
      setScanInfo(data.scan);
      setRepo(data.repo_name);
      if (data.scan?.wf_path) setWorkflow(data.scan.wf_path);
      if (data.scan?.current_runner) setRunner(data.scan.current_runner);
    } catch (e: any) {
      setWfError("Erreur upload ZIP: " + e.message);
    } finally {
      setUploadBusy(false);
    }
  };

  // 3. Démarrer le Workflow Orchestré
  const startWorkflow = async () => {
    setWfBusy(true);
    setWfError(null);
    try {
      const res = await api<any>("A7", "/api/workflow/start", {
        json: {
          repo,
          workflow,
          runner,
          docker_content: scanInfo?.docker_content,
          wf_content: scanInfo?.wf_content,
        },
      });
      setActiveWorkflow(res);
      ov7.reload();
    } catch (e: any) {
      setWfError("Erreur lors de l'exécution du workflow: " + e.message);
    } finally {
      setWfBusy(false);
    }
  };

  // 4. Accepter et valider l'étape HITL sur le board
  const approveHitl = async () => {
    if (!activeWorkflow) return;
    setHitlBusy(true);
    try {
      const res = await api<any>("A7", `/api/workflow/${activeWorkflow.workflow_id}/approve`, {
        json: { reviewer: "DevOps Engineer (HITL)" },
      });
      setActiveWorkflow(res);
      ov7.reload();
    } catch (e: any) {
      alert("Erreur validation HITL: " + e.message);
    } finally {
      setHitlBusy(false);
    }
  };

  const open = (inc.data ?? []).filter((i) => i.review !== "validated");
  const activity = useMemo(() => {
    const rows = [
      ...(t6.data ?? []).map((t) => ({ ...t, aid: "A6" })),
      ...(t2.data ?? []).map((t) => ({ ...t, aid: "A2" })),
      ...(t7.data ?? []).map((t) => ({ ...t, aid: "A7" })),
    ];
    return rows.sort((a, b) => (a.mtime < b.mtime ? 1 : -1)).slice(0, 6);
  }, [t6.data, t2.data, t7.data]);
  const counts = ov.data?.counts;

  return (
    <>
      <PageHeader
        title="Vue d'ensemble de la plateforme"
        sub={<>Surveillance en temps réel par les agents — <b className="text-ink">{ov.data?.services?.length ?? "…"}</b> services, <b className="text-ink">{inc.data ? open.length : "…"}</b> incidents ouverts, <b className="text-ink">{rv.data?.pending?.length ?? "…"}</b> diagnostics à valider, <b className="text-ink">{ov7.data?.total_proposals ?? "…"}</b> propositions FinOps</>}
        right={
          <div className="flex flex-wrap items-center gap-2">
            <button
              onClick={() => {
                setShowWorkflowLauncher(true);
                startWorkflow();
              }}
              disabled={wfBusy}
              className="btn-primary shadow-lg shadow-accent/20 text-[13px] font-bold"
            >
              {wfBusy ? <RefreshCw className="h-4 w-4 animate-spin" /> : <Rocket className="h-4 w-4" />}
              Démarrer le Workflow Orchestré
            </button>
            <div className="hidden sm:flex items-center gap-2">
              {["A2", "A6", "A7"].map((a) => (
                <span key={a} className="inline-flex items-center gap-1.5 rounded-lg border border-line bg-card px-2.5 py-1.5 text-[12px] font-medium">
                  <Dot t={health[a]?.online ? "ok" : health[a] ? "bad" : "neutral"} pulse={health[a]?.online} />
                  Agent {a} {health[a]?.online ? `· ${health[a].latency} ms` : health[a] ? "· hors ligne" : ""}
                </span>
              ))}
            </div>
          </div>
        }
      />

      {/* SECTION ORCHESTRATION & WORKFLOW PRINCIPAL */}
      <div className="mb-6 rounded-2xl border border-accent/40 bg-card p-5 shadow-xl transition-all">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line pb-3">
          <div className="flex items-center gap-2.5">
            <div className="grid h-9 w-9 place-items-center rounded-xl bg-accent text-white">
              <Cpu className="h-5 w-5" />
            </div>
            <div>
              <div className="flex items-center gap-2 text-base font-bold text-ink">
                Orchestrateur Central · Workflow Automatisé de Déploiement
                {activeWorkflow && (
                  <Badge t={activeWorkflow.status === "completed" ? "ok" : "warn"}>
                    {activeWorkflow.status === "completed" ? "Workflow Complété" : "Attente Validation HITL"}
                  </Badge>
                )}
              </div>
              <div className="text-[12px] text-muted">
                Chaîne multi-agents : Ingestion Code ➔ A6 (Fiabilité/SLO) ➔ A2 (Diagnostic RCA) ➔ A7 (FinOps M1-M7) ➔ Policy/HITL ➔ Déploiement
              </div>
            </div>
          </div>
          <button
            onClick={() => setShowWorkflowLauncher(!showWorkflowLauncher)}
            className="btn-ghost text-[12px] text-muted hover:text-ink flex items-center gap-1"
          >
            {showWorkflowLauncher ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
            {showWorkflowLauncher ? "Masquer la configuration" : "Configurer le code source"}
          </button>
        </div>

        {/* Collapsible Source Code Ingestion Box */}
        {showWorkflowLauncher && (
          <div className="mt-4 rounded-xl border border-line bg-soft/30 p-4 animate-in fade-in duration-300">
            <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
              <span className="text-[13px] font-bold text-ink">Fournir le code source à analyser :</span>
              {/* Input Tabs */}
              <div className="flex rounded-lg border border-line bg-card p-1 text-[12px]">
                <button
                  type="button"
                  onClick={() => setInputMode("git")}
                  className={`flex items-center gap-1.5 rounded-md px-3 py-1 font-semibold transition ${
                    inputMode === "git" ? "bg-accent text-white" : "text-muted hover:text-ink"
                  }`}
                >
                  <FolderGit2 className="h-3.5 w-3.5" /> Lien GitHub Réel
                </button>
                <button
                  type="button"
                  onClick={() => setInputMode("zip")}
                  className={`flex items-center gap-1.5 rounded-md px-3 py-1 font-semibold transition ${
                    inputMode === "zip" ? "bg-accent text-white" : "text-muted hover:text-ink"
                  }`}
                >
                  <FileArchive className="h-3.5 w-3.5" /> Déposer Code ZIP
                </button>
                <button
                  type="button"
                  onClick={() => setInputMode("preset")}
                  className={`flex items-center gap-1.5 rounded-md px-3 py-1 font-semibold transition ${
                    inputMode === "preset" ? "bg-accent text-white" : "text-muted hover:text-ink"
                  }`}
                >
                  <Sparkles className="h-3.5 w-3.5" /> Dépôts Types
                </button>
              </div>
            </div>

            {/* Mode Git */}
            {inputMode === "git" && (
              <div className="flex flex-col sm:flex-row gap-2">
                <input
                  className="input font-mono text-[12px] flex-1"
                  value={gitUrl}
                  onChange={(e) => setGitUrl(e.target.value)}
                  placeholder="https://github.com/techiescamp/mlops-for-devops"
                />
                <button
                  type="button"
                  disabled={cloneBusy || !gitUrl}
                  onClick={handleCloneGit}
                  className="btn-secondary text-[12px] shrink-0"
                >
                  {cloneBusy ? <RefreshCw className="h-3.5 w-3.5 animate-spin" /> : <Download className="h-3.5 w-3.5" />}
                  Cloner & Scanner
                </button>
              </div>
            )}

            {/* Mode ZIP */}
            {inputMode === "zip" && (
              <label className="flex items-center justify-between rounded-lg border-2 border-dashed border-line p-3 cursor-pointer hover:border-accent transition bg-card">
                <div className="flex items-center gap-3">
                  <Upload className="h-5 w-5 text-accent" />
                  <span className="text-[12px] font-semibold text-ink">
                    {zipFile ? zipFile.name : "Cliquez ici pour déposer une archive de code (.zip)"}
                  </span>
                </div>
                <input
                  type="file"
                  accept=".zip"
                  className="hidden"
                  onChange={(e) => {
                    const f = e.target.files?.[0];
                    if (f) {
                      setZipFile(f);
                      handleUploadZip(f);
                    }
                  }}
                />
                {uploadBusy && <RefreshCw className="h-4 w-4 animate-spin text-accent" />}
              </label>
            )}

            {/* Mode Presets */}
            {inputMode === "preset" && (
              <div className="grid gap-2 sm:grid-cols-3">
                {[
                  { r: "agentdeploy/core-service", wf: ".github/workflows/ci.yml", run: "linux_2_core" },
                  { r: "fastapi/fastapi", wf: ".github/workflows/test.yml", run: "linux_4_core" },
                  { r: "pandas-dev/pandas", wf: ".github/workflows/ci.yml", run: "linux_8_core" },
                ].map((p) => (
                  <button
                    key={p.r}
                    type="button"
                    onClick={() => {
                      setRepo(p.r);
                      setWorkflow(p.wf);
                      setRunner(p.run);
                      setScanInfo(null);
                    }}
                    className={`rounded-lg border p-2 text-left transition ${
                      repo === p.r ? "border-accent bg-accent/15" : "border-line bg-card hover:border-line"
                    }`}
                  >
                    <div className="font-mono text-[11px] font-bold text-ink">{p.r}</div>
                    <div className="text-[10px] text-muted">{p.run}</div>
                  </button>
                ))}
              </div>
            )}

            {/* Scan Info Badge */}
            {scanInfo && (
              <div className="mt-3 flex flex-wrap items-center gap-3 text-[11px] text-muted rounded-lg bg-ok/10 border border-ok/30 px-3 py-1.5">
                <span className="font-bold text-ok flex items-center gap-1">
                  <CheckCircle2 className="h-3.5 w-3.5" /> Code scanné ({scanInfo.total_files} fichiers)
                </span>
                <span>• Dockerfile: <b className="font-mono text-ink">{scanInfo.docker_path || "Auto M4"}</b></span>
                <span>• Workflow: <b className="font-mono text-ink">{scanInfo.wf_path || "ci.yml"}</b></span>
                <span>• Runner: <b className="font-mono text-accent-hi">{scanInfo.current_runner}</b></span>
              </div>
            )}

            {wfError && <div className="mt-2"><ErrorBox>{wfError}</ErrorBox></div>}

            <div className="mt-3 flex justify-end">
              <button
                type="button"
                disabled={wfBusy}
                onClick={startWorkflow}
                className="btn-primary text-[12px] font-bold"
              >
                {wfBusy ? <RefreshCw className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
                Exécuter le Workflow sur ce code
              </button>
            </div>
          </div>
        )}

        {/* Process Board (Progression du Workflow) */}
        {activeWorkflow ? (
          <div className="mt-5 space-y-4">
            <div className="text-[12px] font-bold uppercase tracking-wider text-muted">Progression du Processus Orchestré :</div>
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6">
              {activeWorkflow.stages?.map((st: any) => {
                const isSuccess = st.status === "success";
                const isHitl = st.status === "hitl_required";
                const isRunning = st.status === "running";
                return (
                  <div
                    key={st.id}
                    className={`flex flex-col justify-between rounded-xl border p-3 transition ${
                      isHitl
                        ? "border-warn bg-warn/10 ring-2 ring-warn/30"
                        : isSuccess
                        ? "border-ok/40 bg-ok/5"
                        : isRunning
                        ? "border-accent bg-accent/10"
                        : "border-line bg-soft/20 opacity-60"
                    }`}
                  >
                    <div>
                      <div className="flex items-center justify-between">
                        <span className="font-mono text-[10px] uppercase font-bold text-muted">{st.agent}</span>
                        {isSuccess ? (
                          <CheckCircle2 className="h-4 w-4 text-ok" />
                        ) : isHitl ? (
                          <AlertTriangle className="h-4 w-4 text-warn animate-pulse" />
                        ) : isRunning ? (
                          <RefreshCw className="h-4 w-4 text-accent animate-spin" />
                        ) : (
                          <Dot t="neutral" />
                        )}
                      </div>
                      <div className="mt-1 text-[12px] font-bold text-ink">{st.name}</div>
                      <div className="mt-1 text-[11px] text-muted line-clamp-2">{st.detail}</div>
                    </div>
                  </div>
                );
              })}
            </div>

            {/* Portail HITL Action Callout */}
            {activeWorkflow.status === "awaiting_hitl" && (
              <div className="rounded-xl border border-warn/40 bg-warn/5 p-4 animate-in fade-in duration-300">
                <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
                  <div>
                    <div className="flex items-center gap-2 font-bold text-warn text-[14px]">
                      <Shield className="h-5 w-5" />
                      Portail Policy & Validation Humaine (HITL Gate)
                    </div>
                    <div className="mt-1 text-[12px] text-muted">
                      Des propositions d'arbitrage FinOps (redimensionnement runner, optimisation des caches) nécessitent votre approbation pour franchir le gate.
                    </div>
                  </div>
                  <button
                    type="button"
                    disabled={hitlBusy}
                    onClick={approveHitl}
                    className="btn-primary bg-ok hover:bg-ok/90 text-white shrink-0 px-5 py-2.5 text-[13px] font-bold shadow-md shadow-ok/20"
                  >
                    {hitlBusy ? <RefreshCw className="h-4 w-4 animate-spin" /> : <Check className="h-4 w-4" />}
                    ✅ Accepter (HITL) & Déployer vers le Stage Final
                  </button>
                </div>

                {activeWorkflow.hitl_proposals?.length > 0 && (
                  <div className="mt-3 grid gap-2 sm:grid-cols-2">
                    {activeWorkflow.hitl_proposals.map((p: any, idx: number) => (
                      <div key={idx} className="rounded-lg border border-line bg-card/80 p-2.5 text-[12px]">
                        <div className="flex items-center justify-between font-mono font-bold text-accent-hi">
                          <span>{p.proposal_type}</span>
                          <span className="text-ok">+{Math.round(p.expected_gain?.cost_pct || 0)}% coût</span>
                        </div>
                        <div className="mt-1 text-ink">{p.payload?.recommendation || p.payload?.title || p.proposal_type}</div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}

            {activeWorkflow.status === "completed" && (
              <div className="flex items-center justify-between rounded-xl border border-ok/30 bg-ok/10 px-4 py-3 text-[13px] text-ok">
                <span className="flex items-center gap-2 font-semibold">
                  <CheckCircle2 className="h-5 w-5" />
                  Workflow exécuté et validé avec succès ! Optimisations CI/CD appliquées.
                </span>
                <span className="font-mono text-[11px] text-muted">{activeWorkflow.completed_at}</span>
              </div>
            )}
          </div>
        ) : (
          <div className="mt-4 rounded-xl border border-line/60 bg-soft/20 p-4 text-center">
            <div className="text-[13px] font-semibold text-ink">Le workflow automatisé est prêt</div>
            <div className="mt-1 text-[12px] text-muted">
              Cliquez sur <b>« Démarrer le Workflow Orchestré »</b> pour injecter votre code dans la boucle multi-agents A1-A6-A2-A7.
            </div>
          </div>
        )}
      </div>

      {/* DASHBOARD MONITORING GRID (SERVICES, SLOS, INCIDENTS) */}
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
                <span className="flex items-center gap-1.5"><Dot t="ok" />{counts?.healthy} Sains</span>
                <span className="flex items-center gap-1.5"><Dot t="warn" />{counts?.degraded} Dégradés</span>
                <span className="flex items-center gap-1.5"><Dot t="bad" />{counts?.critical} Critiques</span>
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

        <Card className="xl:col-span-6" title="Activité des agents" sub="Derniers épisodes A2 / A6 / A7 (traces d'audit)"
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
