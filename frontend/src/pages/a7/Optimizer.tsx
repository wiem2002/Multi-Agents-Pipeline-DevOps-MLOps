import {
  AlertTriangle, ArrowRight, Bot, Check, CheckCircle2, ChevronRight, Clock,
  Cpu, DollarSign, Download, FileArchive, FileCode, Flame, FolderGit2, GitBranch,
  Layers, Play, RefreshCw, Rocket, Shield, ShieldCheck, Sparkles, Upload, X, Zap
} from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { Badge, Card, Chip, Dot, Empty, ErrorBox, Offline, PageHeader, Pill, Spinner } from "../../components/ui";
import { api, useApi } from "../../lib/api";

const PRESET_REPOS = [
  { repo: "agentdeploy/core-service", workflow: ".github/workflows/ci.yml", runner: "linux_2_core", desc: "Pipeline MLOps Core Service (déploiement modèle, scoring API)" },
  { repo: "fastapi/fastapi", workflow: ".github/workflows/test.yml", runner: "linux_4_core", desc: "Dépôt Web API haute performance avec tests asynchrones" },
  { repo: "pandas-dev/pandas", workflow: ".github/workflows/ci.yml", runner: "linux_8_core", desc: "Dépôt Data Science lourd avec compilation C et tests unitaires étendus" },
];

export default function Optimizer() {
  // Mode d'ingestion : git | zip | preset
  const [inputMode, setInputMode] = useState<"git" | "zip" | "preset">("git");

  // Inputs Git
  const [gitUrl, setGitUrl] = useState("https://github.com/techiescamp/mlops-for-devops");
  const [cloneBusy, setCloneBusy] = useState(false);
  const [scanInfo, setScanInfo] = useState<any>(null);

  // Inputs ZIP
  const [zipFile, setZipFile] = useState<File | null>(null);
  const [uploadBusy, setUploadBusy] = useState(false);

  // Inputs Généraux
  const [repo, setRepo] = useState(PRESET_REPOS[0].repo);
  const [workflow, setWorkflow] = useState(PRESET_REPOS[0].workflow);
  const [runner, setRunner] = useState(PRESET_REPOS[0].runner);
  const [files, setFiles] = useState("src/api.py\nrequirements.txt\nDockerfile");

  // Workflow Orchestré
  const [activeWorkflow, setActiveWorkflow] = useState<any>(null);
  const [wfBusy, setWfBusy] = useState(false);
  const [hitlBusy, setHitlBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const ov = useApi("A7", "/api/overview", { interval: 10000 });

  // 1. Cloner un vrai dépôt Git
  const handleCloneGit = async () => {
    setCloneBusy(true);
    setErr(null);
    try {
      const res = await api<any>("A7", "/api/clone-repo", {
        json: { url: gitUrl },
      });
      setScanInfo(res.scan);
      setRepo(res.repo_name);
      if (res.scan?.wf_path) setWorkflow(res.scan.wf_path);
      if (res.scan?.current_runner) setRunner(res.scan.current_runner);
      if (res.scan?.files_list?.length) setFiles(res.scan.files_list.slice(0, 8).join("\n"));
    } catch (e: any) {
      setErr("Erreur clonage Git: " + e.message);
    } finally {
      setCloneBusy(false);
    }
  };

  // 2. Uploader une archive ZIP de code
  const handleUploadZip = async (file: File) => {
    setUploadBusy(true);
    setErr(null);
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
      if (data.scan?.files_list?.length) setFiles(data.scan.files_list.slice(0, 8).join("\n"));
    } catch (e: any) {
      setErr("Erreur upload ZIP: " + e.message);
    } finally {
      setUploadBusy(false);
    }
  };

  // 3. Démarrer le Workflow Automatisé Orchestré
  const startOrchestratedWorkflow = async () => {
    setWfBusy(true);
    setErr(null);
    try {
      const fileList = files.split("\n").map((s) => s.trim()).filter(Boolean);
      const res = await api<any>("A7", "/api/workflow/start", {
        json: {
          repo,
          workflow,
          runner,
          files_list: fileList,
          docker_content: scanInfo?.docker_content,
          wf_content: scanInfo?.wf_content,
        },
      });
      setActiveWorkflow(res);
      ov.reload();
    } catch (e: any) {
      setErr("Erreur workflow: " + e.message);
    } finally {
      setWfBusy(false);
    }
  };

  // 4. Valider l'étape HITL sur le board
  const approveHitl = async () => {
    if (!activeWorkflow) return;
    setHitlBusy(true);
    try {
      const res = await api<any>("A7", `/api/workflow/${activeWorkflow.workflow_id}/approve`, {
        json: { reviewer: "DevOps Engineer (HITL)" },
      });
      setActiveWorkflow(res);
      ov.reload();
    } catch (e: any) {
      alert("Erreur validation HITL: " + e.message);
    } finally {
      setHitlBusy(false);
    }
  };

  const applyPreset = (p: typeof PRESET_REPOS[0]) => {
    setRepo(p.repo);
    setWorkflow(p.workflow);
    setRunner(p.runner);
    setScanInfo(null);
  };

  return (
    <>
      <PageHeader
        title="Analyseur CI/CD & FinOps · Agent A7"
        sub="Pipeline automatisé orchestré traversant A1, A6, A2 et A7 avec arbitrage FinOps M1-M7 et validation humaine HITL."
        right={
          <div className="flex flex-wrap items-center gap-2">
            <button
              onClick={startOrchestratedWorkflow}
              disabled={wfBusy}
              className="btn-primary text-[13px] shadow-lg shadow-accent/20"
            >
              {wfBusy ? <RefreshCw className="h-4 w-4 animate-spin" /> : <Rocket className="h-4 w-4" />}
              Démarrer le Workflow Orchestré
            </button>
            <Link to="/a7/proposals" className="btn-secondary text-[13px]">
              <Zap className="h-4 w-4 text-accent" /> Propositions HITL
            </Link>
          </div>
        }
      />

      {ov.error && <Offline agent="A7" error={ov.error} onRetry={ov.reload} />}

      {/* KPI Overview Banner */}
      {ov.data?.kpis && (
        <div className="mb-6 grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
          {ov.data.kpis.map((k: any, i: number) => (
            <Card key={i} className="relative overflow-hidden">
              <div className="text-[12px] font-medium text-muted">{k.label}</div>
              <div className="mt-1 flex items-baseline gap-1.5 text-2xl font-bold">
                <span className="text-ink">{k.value}</span>
                <span className="text-[13px] font-normal text-muted">{k.unit}</span>
              </div>
              <div className="mt-2 flex items-center justify-between text-[11px]">
                <Pill status={k.status} mono={false}>{k.status}</Pill>
                <span className="text-muted">Ratio {Math.round(k.ratio * 100)}%</span>
              </div>
              <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-soft">
                <div
                  className="h-full rounded-full bg-accent transition-all duration-500"
                  style={{ width: `${Math.round(k.ratio * 100)}%` }}
                />
              </div>
            </Card>
          ))}
        </div>
      )}

      {/* Orchestrated Workflow Board */}
      {activeWorkflow && (
        <div className="mb-6 rounded-2xl border border-accent/40 bg-card p-5 shadow-xl transition-all">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line pb-3">
            <div className="flex items-center gap-2">
              <Cpu className="h-5 w-5 text-accent-hi" />
              <span className="text-base font-bold text-ink">
                Tableau de Bord du Workflow Orchestré · {activeWorkflow.repo}
              </span>
              <Badge t={activeWorkflow.status === "completed" ? "ok" : "warn"}>
                {activeWorkflow.status === "completed" ? "Workflow Complété" : "En cours · Attente HITL"}
              </Badge>
            </div>
            <span className="font-mono text-[12px] text-muted">ID: {activeWorkflow.workflow_id}</span>
          </div>

          {/* Stepper horizontal des étapes */}
          <div className="mt-5 grid gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6">
            {activeWorkflow.stages?.map((st: any) => {
              const isSuccess = st.status === "success";
              const isHitl = st.status === "hitl_required";
              const isRunning = st.status === "running";
              return (
                <div
                  key={st.id}
                  className={`relative flex flex-col justify-between rounded-xl border p-3.5 transition ${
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
                    <div className="mt-1 text-[13px] font-bold text-ink">{st.name}</div>
                    <div className="mt-1 text-[11px] text-muted line-clamp-2">{st.detail}</div>
                  </div>
                </div>
              );
            })}
          </div>

          {/* HITL Gate Interactive Action Box */}
          {activeWorkflow.status === "awaiting_hitl" && (
            <div className="mt-5 rounded-xl border border-warn/40 bg-warn/5 p-4 animate-in fade-in duration-300">
              <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
                <div>
                  <div className="flex items-center gap-2 font-bold text-warn text-[14px]">
                    <Shield className="h-5 w-5" />
                    Validation Humaine Requise (HITL Policy Gate)
                  </div>
                  <div className="mt-1 text-[12px] text-muted">
                    L'orchestrateur a suspendu le pipeline : des propositions d'optimisation (FinOps runner, Docker AST) nécessitent votre approbation avant déploiement.
                  </div>
                </div>
                <button
                  type="button"
                  disabled={hitlBusy}
                  onClick={approveHitl}
                  className="btn-primary bg-ok hover:bg-ok/90 text-white shrink-0 px-5 py-2.5 text-[13px] font-bold shadow-md shadow-ok/20"
                >
                  {hitlBusy ? <RefreshCw className="h-4 w-4 animate-spin" /> : <Check className="h-4 w-4" />}
                  Accepter (HITL) & Déployer
                </button>
              </div>

              {/* Proposals summary */}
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
            <div className="mt-4 flex items-center justify-between rounded-xl border border-ok/30 bg-ok/10 px-4 py-3 text-[13px] text-ok">
              <span className="flex items-center gap-2 font-semibold">
                <CheckCircle2 className="h-5 w-5" />
                Workflow exécuté de bout en bout avec succès ! Optimisations CI/CD & FinOps appliquées.
              </span>
              <span className="font-mono text-[11px] text-muted">{activeWorkflow.completed_at}</span>
            </div>
          )}
        </div>
      )}

      {/* Main Grid: Input Source Card & Results */}
      <div className="grid gap-6 xl:grid-cols-12">
        {/* Left Column: Real Git / ZIP Ingestion */}
        <div className="space-y-5 xl:col-span-5">
          <Card
            title="Configuration du Pipeline CI/CD"
            sub="Choisissez votre mode d'entrée réel : lien Git, archive ZIP complète ou dépôts types."
          >
            {/* Input Mode Selector Tabs */}
            <div className="mb-4 grid grid-cols-3 gap-1 rounded-lg border border-line bg-soft/40 p-1">
              <button
                type="button"
                onClick={() => setInputMode("git")}
                className={`flex items-center justify-center gap-1.5 rounded-md py-1.5 text-[12px] font-semibold transition ${
                  inputMode === "git" ? "bg-accent text-white shadow-sm" : "text-muted hover:text-ink"
                }`}
              >
                <FolderGit2 className="h-3.5 w-3.5" /> Lien Git
              </button>
              <button
                type="button"
                onClick={() => setInputMode("zip")}
                className={`flex items-center justify-center gap-1.5 rounded-md py-1.5 text-[12px] font-semibold transition ${
                  inputMode === "zip" ? "bg-accent text-white shadow-sm" : "text-muted hover:text-ink"
                }`}
              >
                <FileArchive className="h-3.5 w-3.5" /> Archive ZIP
              </button>
              <button
                type="button"
                onClick={() => setInputMode("preset")}
                className={`flex items-center justify-center gap-1.5 rounded-md py-1.5 text-[12px] font-semibold transition ${
                  inputMode === "preset" ? "bg-accent text-white shadow-sm" : "text-muted hover:text-ink"
                }`}
              >
                <Sparkles className="h-3.5 w-3.5" /> Démos
              </button>
            </div>

            {/* Mode 1: Real Git Clone */}
            {inputMode === "git" && (
              <div className="space-y-3">
                <label className="block text-[12px] font-semibold text-muted">
                  URL complète du dépôt Git (GitHub, GitLab, Azure Repos) :
                </label>
                <div className="flex gap-2">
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
                    className="btn-secondary shrink-0 text-[12px]"
                  >
                    {cloneBusy ? <RefreshCw className="h-3.5 w-3.5 animate-spin" /> : <Download className="h-3.5 w-3.5" />}
                    Cloner
                  </button>
                </div>
                <div className="text-[11px] text-muted">
                  Exécute un <code>git clone --depth 1</code> en local dans le workspace A7 et scanne l'arborescence.
                </div>
              </div>
            )}

            {/* Mode 2: Upload Real ZIP */}
            {inputMode === "zip" && (
              <div className="space-y-3">
                <label className="block text-[12px] font-semibold text-muted">
                  Glissez-déposez ou choisissez votre archive ZIP du projet :
                </label>
                <label className="flex flex-col items-center justify-center rounded-xl border-2 border-dashed border-line p-6 text-center cursor-pointer hover:border-accent transition bg-soft/20">
                  <Upload className="h-8 w-8 text-muted mb-2" />
                  <span className="text-[13px] font-semibold text-ink">
                    {zipFile ? zipFile.name : "Cliquez pour sélectionner une archive (.zip)"}
                  </span>
                  <span className="text-[11px] text-muted mt-1">Archive de code complète avec Dockerfile / Workflows</span>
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
                </label>
                {uploadBusy && (
                  <div className="flex items-center gap-2 text-[12px] text-accent">
                    <RefreshCw className="h-3.5 w-3.5 animate-spin" /> Extraction et analyse de l'archive en cours...
                  </div>
                )}
              </div>
            )}

            {/* Mode 3: Presets */}
            {inputMode === "preset" && (
              <div className="space-y-2">
                <label className="block text-[12px] font-semibold text-muted">Dépôts types prêts à tester :</label>
                {PRESET_REPOS.map((p) => (
                  <button
                    key={p.repo}
                    type="button"
                    onClick={() => applyPreset(p)}
                    className={`w-full rounded-lg border p-2.5 text-left transition ${
                      repo === p.repo ? "border-accent bg-accent/10" : "border-line bg-soft/20 hover:border-line"
                    }`}
                  >
                    <div className="flex items-center justify-between font-mono text-[12px] font-bold text-ink">
                      <span>{p.repo}</span>
                      <Chip>{p.runner}</Chip>
                    </div>
                    <div className="mt-1 text-[11px] text-muted">{p.desc}</div>
                  </button>
                ))}
              </div>
            )}

            {/* Scan Detection Info Badge */}
            {scanInfo && (
              <div className="mt-4 rounded-xl border border-ok/40 bg-ok/5 p-3.5 text-[12px] space-y-1.5">
                <div className="flex items-center gap-2 font-bold text-ok">
                  <CheckCircle2 className="h-4 w-4" />
                  Code inspecté avec succès ({scanInfo.total_files} fichiers · {scanInfo.total_code_lines} lignes)
                </div>
                <div className="text-muted">
                  • <b>Dockerfile :</b> <span className="font-mono text-ink">{scanInfo.docker_path || "Non trouvé (génération M4)"}</span>
                </div>
                <div className="text-muted">
                  • <b>Workflow CI :</b> <span className="font-mono text-ink">{scanInfo.wf_path || ".github/workflows/ci.yml"}</span>
                </div>
                <div className="text-muted">
                  • <b>Runner détecté :</b> <span className="font-mono text-accent-hi">{scanInfo.current_runner}</span>
                </div>
              </div>
            )}

            {/* Config Fields */}
            <div className="mt-4 space-y-3 border-t border-line pt-4">
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="mb-1 block text-[11px] font-semibold text-muted">Nom Dépôt</label>
                  <input className="input font-mono text-[12px]" value={repo} onChange={(e) => setRepo(e.target.value)} />
                </div>
                <div>
                  <label className="mb-1 block text-[11px] font-semibold text-muted">Fichier Workflow</label>
                  <input className="input font-mono text-[12px]" value={workflow} onChange={(e) => setWorkflow(e.target.value)} />
                </div>
              </div>

              <div>
                <label className="mb-1 block text-[11px] font-semibold text-muted">Runner Actuel</label>
                <select className="input font-mono text-[12px]" value={runner} onChange={(e) => setRunner(e.target.value)}>
                  <option value="linux_2_core">linux_2_core (Standard 2 Cores)</option>
                  <option value="linux_4_core">linux_4_core (4 Cores)</option>
                  <option value="linux_8_core">linux_8_core (8 Cores)</option>
                  <option value="linux_16_core">linux_16_core (16 Cores)</option>
                </select>
              </div>

              <div>
                <label className="mb-1 block text-[11px] font-semibold text-muted">Fichiers analysés (Test Impact Analysis M3)</label>
                <textarea
                  className="input min-h-[70px] font-mono text-[11px]"
                  value={files}
                  onChange={(e) => setFiles(e.target.value)}
                />
              </div>

              {err && <ErrorBox>{err}</ErrorBox>}

              <button
                type="button"
                disabled={wfBusy}
                onClick={startOrchestratedWorkflow}
                className="btn-primary w-full justify-center py-2.5 text-[13px] font-bold"
              >
                {wfBusy ? <RefreshCw className="h-4 w-4 animate-spin" /> : <Rocket className="h-4 w-4" />}
                Lancer le Workflow Automatisé Orchestré
              </button>
            </div>
          </Card>
        </div>

        {/* Right Column: Proposals & Quantiles Result */}
        <div className="space-y-5 xl:col-span-7">
          {activeWorkflow?.analysis ? (
            <div className="space-y-5">
              {/* M1 Duration Quantiles */}
              {activeWorkflow.analysis.m1_predicted_duration && (
                <Card title="M1 · Prédiction de Durée CI/CD (LightGBM Quantile)" sub="Distribution probabiliste estimée à partir du churn et de l'historique">
                  <div className="grid grid-cols-3 gap-3 text-center">
                    <div className="rounded-xl border border-line bg-soft/40 p-3">
                      <div className="text-[11px] font-semibold uppercase text-muted">q10 (Optimiste)</div>
                      <div className="mt-1 font-mono text-xl font-bold text-ok">
                        {Math.round(activeWorkflow.analysis.m1_predicted_duration.q10)} s
                      </div>
                      <div className="text-[10px] text-muted">~{Math.round(activeWorkflow.analysis.m1_predicted_duration.q10 / 60)} min</div>
                    </div>
                    <div className="rounded-xl border border-accent/40 bg-accent/10 p-3">
                      <div className="text-[11px] font-semibold uppercase text-accent-hi">q50 (Médiane)</div>
                      <div className="mt-1 font-mono text-2xl font-bold text-accent-hi">
                        {Math.round(activeWorkflow.analysis.m1_predicted_duration.q50)} s
                      </div>
                      <div className="text-[10px] text-accent-hi">~{Math.round(activeWorkflow.analysis.m1_predicted_duration.q50 / 60)} min</div>
                    </div>
                    <div className="rounded-xl border border-line bg-soft/40 p-3">
                      <div className="text-[11px] font-semibold uppercase text-muted">q90 (Pire cas)</div>
                      <div className="mt-1 font-mono text-xl font-bold text-warn">
                        {Math.round(activeWorkflow.analysis.m1_predicted_duration.q90)} s
                      </div>
                      <div className="text-[10px] text-muted">~{Math.round(activeWorkflow.analysis.m1_predicted_duration.q90 / 60)} min</div>
                    </div>
                  </div>
                </Card>
              )}

              {/* Generated Proposals */}
              <Card
                title={`Contrats A2A OptimizationProposal (${activeWorkflow.analysis.proposals_count})`}
                sub="Recommandations émises vers l'Orchestrateur central"
              >
                <div className="space-y-3">
                  {activeWorkflow.analysis.proposals?.map((p: any, idx: number) => (
                    <div key={idx} className="rounded-xl border border-line p-4 transition hover:border-accent/40">
                      <div className="flex flex-wrap items-start justify-between gap-2">
                        <div className="flex items-center gap-2">
                          <Chip className="bg-accent/15 text-accent-hi font-mono text-[11px]">
                            {p.proposal_type}
                          </Chip>
                          <span className="font-semibold text-ink text-[13px]">{p.payload?.recommendation || p.payload?.title || p.proposal_type}</span>
                        </div>
                        <Badge t={p.confidence >= 0.8 && p.risk <= 0.4 ? "ok" : "warn"}>
                          {p.confidence >= 0.8 && p.risk <= 0.4 ? "Auto-Exécutable" : "Revue HITL requise"}
                        </Badge>
                      </div>

                      <div className="mt-3 grid grid-cols-3 gap-2 text-center text-[12px]">
                        <div className="rounded border border-line/60 bg-soft/30 p-1.5">
                          <span className="text-muted">Économie coût : </span>
                          <b className="text-ok">+{Math.round(p.expected_gain?.cost_pct || 0)}%</b>
                        </div>
                        <div className="rounded border border-line/60 bg-soft/30 p-1.5">
                          <span className="text-muted">Gain temps : </span>
                          <b className="text-accent-hi">+{Math.round(p.expected_gain?.time_pct || 0)}%</b>
                        </div>
                        <div className="rounded border border-line/60 bg-soft/30 p-1.5">
                          <span className="text-muted">CO2 évité : </span>
                          <b className="text-info">{Math.round(p.expected_gain?.co2_g || 0)} g</b>
                        </div>
                      </div>

                      {p.evidence?.length > 0 && (
                        <div className="mt-2 text-[11px] text-muted">
                          <span className="font-semibold text-ink">Justification : </span>
                          {p.evidence.join(" · ")}
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              </Card>
            </div>
          ) : (
            <Card>
              <div className="py-16 text-center">
                <div className="mx-auto mb-3 grid h-14 w-14 place-items-center rounded-2xl bg-accent/20 text-accent-hi">
                  <Rocket className="h-7 w-7" />
                </div>
                <h3 className="text-base font-bold text-ink">Prêt pour le Workflow Orchestré</h3>
                <p className="mx-auto mt-1 max-w-md text-[13px] text-muted">
                  Choisissez une URL Git ou déposez une archive ZIP à gauche, puis cliquez sur <b>« Démarrer le Workflow Orchestré »</b> pour faire progresser la chaîne à travers tous les agents.
                </p>
              </div>
            </Card>
          )}
        </div>
      </div>
    </>
  );
}
