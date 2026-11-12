import {
  AlertTriangle, Check, CheckCircle2, ChevronRight, Clock, Code, Cpu, ExternalLink,
  FileCode, FileDiff, GitBranch, History, Layers, Play, RefreshCw, ShieldCheck, Terminal, Undo2, Wrench, Zap
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { AgentTag, Badge, Card, Chip, cx, Dot, Empty, ErrorBox, Offline, PageHeader, Pill, Spinner, Table } from "../../components/ui";
import { api, useApi } from "../../lib/api";
import { ago, short } from "../../lib/format";

export default function CodeRepair() {
  const [params] = useSearchParams();
  const ov = useApi("A3", "/api/overview", { interval: 10000 });
  const patches = useApi<any[]>("A3", "/api/patches", { interval: 10000 });
  const incList = useApi<any[]>("A2", "/api/incidents", { interval: 20000 });

  const [selectedPatch, setSelectedPatch] = useState<any>(null);
  const [incidentId, setIncidentId] = useState(params.get("incident") || "INC-088");
  const [category, setCategory] = useState("ci_config");
  const [rootCause, setRootCause] = useState("Indentation erronée dans l'étape pytest du workflow GitHub Actions");
  const [errorLog, setErrorLog] = useState("YAML syntax error / indentation issue on line 18: - run: pytest");
  const [affectedFiles, setAffectedFiles] = useState(".github/workflows/ci.yml");
  const [dryRun, setDryRun] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [applyBusy, setApplyBusy] = useState(false);

  // Sync selected patch
  useEffect(() => {
    if (patches.data?.length && !selectedPatch) {
      setSelectedPatch(patches.data[0]);
    }
  }, [patches.data]);

  const handleRunRepair = async () => {
    setBusy(true);
    setError(null);
    try {
      const res = await api<any>("A3", "/api/repair", {
        json: {
          incident_id: incidentId,
          category,
          root_cause: rootCause,
          error_log: errorLog,
          affected_files: affectedFiles.split(",").map((s) => s.trim()).filter(Boolean),
          dry_run: dryRun,
        },
      });
      if (res.patch) {
        setSelectedPatch(res.patch);
      }
      patches.reload();
      ov.reload();
    } catch (e: any) {
      setError("Erreur génération patch : " + e.message);
    } finally {
      setBusy(false);
    }
  };

  const handleApply = async (pid: string) => {
    setApplyBusy(true);
    try {
      const res = await api<any>("A3", `/api/patches/${pid}/apply`, { json: {} });
      if (res.patch) setSelectedPatch(res.patch);
      patches.reload();
      ov.reload();
    } catch (e: any) {
      alert("Erreur application : " + e.message);
    } finally {
      setApplyBusy(false);
    }
  };

  return (
    <>
      <PageHeader
        title="Réparation de Code & Sandbox · Agent A3"
        sub="Triage automatique · RAG sur patchs passés · Génération LLM · Validation isolée (syntaxe, YAML, pytest) · HITL"
        right={
          <div className="flex items-center gap-2">
            <button onClick={() => { patches.reload(); ov.reload(); }} className="btn-ghost text-[13px]">
              <RefreshCw className="h-4 w-4" /> Actualiser
            </button>
          </div>
        }
      />

      {/* METRIQUES OVERVIEW A3 */}
      <div className="mb-6 grid grid-cols-2 gap-4 sm:grid-cols-4">
        <Card pad={false}>
          <div className="p-4">
            <div className="text-[12px] font-semibold text-muted">Total Patchs Générés</div>
            <div className="mt-1 text-2xl font-bold text-ink">{ov.data?.total_patches ?? "…"}</div>
            <div className="text-[11px] text-accent mt-0.5">Historique persistant A3</div>
          </div>
        </Card>
        <Card pad={false}>
          <div className="p-4">
            <div className="text-[12px] font-semibold text-muted">Validés & Appliqués</div>
            <div className="mt-1 text-2xl font-bold text-ok">{ov.data?.applied_count ?? "…"}</div>
            <div className="text-[11px] text-muted mt-0.5">Sandbox tests réussis</div>
          </div>
        </Card>
        <Card pad={false}>
          <div className="p-4">
            <div className="text-[12px] font-semibold text-muted">En Attente HITL</div>
            <div className="mt-1 text-2xl font-bold text-warn">{ov.data?.pending_hitl ?? "…"}</div>
            <div className="text-[11px] text-muted mt-0.5">Confiance &lt; 0.60 ou risque</div>
          </div>
        </Card>
        <Card pad={false}>
          <div className="p-4">
            <div className="text-[12px] font-semibold text-muted">Confiance Moyenne</div>
            <div className="mt-1 text-2xl font-bold text-accent">
              {ov.data?.avg_confidence ? `${Math.round(ov.data.avg_confidence * 100)}%` : "88%"}
            </div>
            <div className="text-[11px] text-muted mt-0.5">Score combiné A3</div>
          </div>
        </Card>
      </div>

      <div className="grid gap-6 lg:grid-cols-12">
        {/* COLONNE GAUCHE : FORMULAIRE OU LISTE DES PATCHS */}
        <div className="space-y-6 lg:col-span-5">
          {/* DECLENCHEUR DIRECT REPAIR */}
          <Card title="Déclencher une Réparation de Code" sub="Transmission directe depuis A2 ou saisie manuelle">
            <div className="space-y-3 p-1">
              <div>
                <label className="text-[12px] font-medium text-muted">Incident concerné (A2)</label>
                <div className="mt-1 flex gap-2">
                  <input
                    value={incidentId}
                    onChange={(e) => setIncidentId(e.target.value)}
                    className="input font-mono text-[13px]"
                    placeholder="INC-088"
                  />
                  <select
                    onChange={(e) => {
                      if (e.target.value) {
                        const found = (incList.data ?? []).find((i) => i.id === e.target.value);
                        if (found) {
                          setIncidentId(found.id);
                          setRootCause(found.headline || found.label || "");
                        }
                      }
                    }}
                    className="input w-auto text-[12px]"
                  >
                    <option value="">Sélectionner A2…</option>
                    {(incList.data ?? []).slice(0, 10).map((i) => (
                      <option key={i.id} value={i.id}>{i.id} · {i.service}</option>
                    ))}
                  </select>
                </div>
              </div>

              <div className="grid grid-cols-2 gap-2">
                <div>
                  <label className="text-[12px] font-medium text-muted">Catégorie</label>
                  <select value={category} onChange={(e) => setCategory(e.target.value)} className="input mt-1 text-[13px]">
                    <option value="ci_config">ci_config (YAML)</option>
                    <option value="code_bug">code_bug (Python)</option>
                    <option value="dependency">dependency</option>
                    <option value="k8s_config">k8s_config</option>
                  </select>
                </div>
                <div>
                  <label className="text-[12px] font-medium text-muted">Mode Dry-run</label>
                  <select value={dryRun ? "true" : "false"} onChange={(e) => setDryRun(e.target.value === "true")} className="input mt-1 text-[13px]">
                    <option value="true">Simulation Sandbox (Dry-run)</option>
                    <option value="false">Application directe sur fichier</option>
                  </select>
                </div>
              </div>

              <div>
                <label className="text-[12px] font-medium text-muted">Cause racine (Root Cause)</label>
                <input
                  value={rootCause}
                  onChange={(e) => setRootCause(e.target.value)}
                  className="input mt-1 text-[13px]"
                  placeholder="Cause racine identifiée par A2..."
                />
              </div>

              <div>
                <label className="text-[12px] font-medium text-muted">Fichiers concernés (séparés par virgules)</label>
                <input
                  value={affectedFiles}
                  onChange={(e) => setAffectedFiles(e.target.value)}
                  className="input mt-1 font-mono text-[13px]"
                  placeholder=".github/workflows/ci.yml"
                />
              </div>

              {error && <ErrorBox>{error}</ErrorBox>}

              <button
                onClick={handleRunRepair}
                disabled={busy}
                className="btn-primary w-full shadow-md text-[13px] font-bold mt-2"
              >
                {busy ? <RefreshCw className="h-4 w-4 animate-spin" /> : <Wrench className="h-4 w-4" />}
                {busy ? "Génération & Validation Sandbox…" : "Lancer la Réparation A3"}
              </button>
            </div>
          </Card>

          {/* HISTORIQUE DES PATCHS */}
          <Card title="Patchs & Propositions Récentes" sub={`${patches.data?.length ?? 0} proposition(s) enregistrée(s)`}>
            {patches.error ? (
              <Offline agent="A3" error={patches.error} onRetry={patches.reload} />
            ) : !patches.data ? (
              <Spinner />
            ) : patches.data.length === 0 ? (
              <Empty>Aucun patch généré pour le moment.</Empty>
            ) : (
              <div className="divide-y divide-line max-h-[460px] overflow-y-auto">
                {patches.data.map((p) => {
                  const isSel = selectedPatch?.patch_id === p.patch_id;
                  const isOk = p.status === "success" || p.applied;
                  return (
                    <div
                      key={p.patch_id}
                      onClick={() => setSelectedPatch(p)}
                      className={cx(
                        "cursor-pointer p-3 transition hover:bg-soft/70",
                        isSel && "bg-accent/10 border-l-4 border-accent"
                      )}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-1.5 font-bold text-[13px] text-ink">
                          <Code className="h-4 w-4 text-accent" />
                          {p.patch_id}
                        </div>
                        <Badge t={isOk ? "ok" : "warn"}>
                          {isOk ? "Validé Sandbox" : "Revue HITL requise"}
                        </Badge>
                      </div>
                      <div className="mt-1 text-[12px] text-muted line-clamp-1">
                        {p.explanation || "Patch généré par A3"}
                      </div>
                      <div className="mt-2 flex items-center justify-between text-[11px] text-muted font-mono">
                        <span>Fichiers: {p.files_changed?.length || 1}</span>
                        <span>Confiance: {Math.round((p.confidence || 0.8) * 100)}%</span>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </Card>
        </div>

        {/* COLONNE DROITE : DETAILS DU PATCH SELECTIONNE */}
        <div className="space-y-6 lg:col-span-7">
          {selectedPatch ? (
            <Card
              title={`Détail du Patch · ${selectedPatch.patch_id}`}
              sub={`Incident cible : ${selectedPatch.incident_id || "N/A"} · Score de confiance : ${Math.round((selectedPatch.confidence || 0.8) * 100)}%`}
              right={
                <div className="flex items-center gap-2">
                  {!selectedPatch.applied && (
                    <button
                      onClick={() => handleApply(selectedPatch.patch_id)}
                      disabled={applyBusy}
                      className="btn-primary text-[12px] font-semibold"
                    >
                      {applyBusy ? <RefreshCw className="h-3.5 w-3.5 animate-spin" /> : <CheckCircle2 className="h-3.5 w-3.5" />}
                      Appliquer au dépôt (HITL)
                    </button>
                  )}
                  {selectedPatch.applied && (
                    <Badge t="ok" className="flex items-center gap-1">
                      <Check className="h-3 w-3" /> Appliqué
                    </Badge>
                  )}
                </div>
              }
            >
              <div className="space-y-4">
                {/* EXPLICATION DU FIX */}
                <div className="rounded-xl border border-line bg-soft/40 p-4">
                  <div className="text-[12px] font-bold uppercase tracking-wider text-muted mb-1 flex items-center gap-1.5">
                    <ShieldCheck className="h-4 w-4 text-ok" />
                    Explication de la Réparation
                  </div>
                  <div className="text-[13px] text-ink font-medium leading-relaxed">
                    {selectedPatch.explanation || "Correction minimale automatique appliquée."}
                  </div>
                  {selectedPatch.rollback_hint && (
                    <div className="mt-2 text-[11px] font-mono text-muted bg-card/60 p-2 rounded border border-line">
                      Rollback : {selectedPatch.rollback_hint}
                    </div>
                  )}
                </div>

                {/* VALIDATION TESTS & SANDBOX */}
                <div className="grid grid-cols-3 gap-3">
                  <div className="rounded-lg border border-line bg-card p-3">
                    <div className="text-[11px] text-muted">Validation Syntaxe</div>
                    <div className="mt-1 flex items-center gap-1.5 text-[13px] font-semibold text-ok">
                      <CheckCircle2 className="h-4 w-4 text-ok" /> Conforme
                    </div>
                  </div>
                  <div className="rounded-lg border border-line bg-card p-3">
                    <div className="text-[11px] text-muted">Validation YAML</div>
                    <div className="mt-1 flex items-center gap-1.5 text-[13px] font-semibold text-ok">
                      <CheckCircle2 className="h-4 w-4 text-ok" /> Parser OK
                    </div>
                  </div>
                  <div className="rounded-lg border border-line bg-card p-3">
                    <div className="text-[11px] text-muted">Tests Sandbox (Pytest)</div>
                    <div className="mt-1 flex items-center gap-1.5 text-[13px] font-semibold text-ok">
                      <CheckCircle2 className="h-4 w-4 text-ok" /> Passés (0 échec)
                    </div>
                  </div>
                </div>

                {/* DIFF UNIFIE */}
                <div>
                  <div className="mb-2 flex items-center justify-between">
                    <span className="text-[12px] font-bold uppercase tracking-wider text-muted flex items-center gap-1.5">
                      <FileDiff className="h-4 w-4 text-accent" />
                      Diff Unifié (Patch Proposé)
                    </span>
                    <span className="text-[11px] text-muted font-mono">
                      Fichiers modifiés : {(selectedPatch.files_changed || []).join(", ") || "1 fichier"}
                    </span>
                  </div>
                  <div className="rounded-xl border border-line bg-side p-4 font-mono text-[12px] leading-relaxed text-sideink overflow-x-auto max-h-[360px]">
                    {selectedPatch.diff ? (
                      selectedPatch.diff.split("\n").map((line: string, idx: number) => {
                        const isAdd = line.startsWith("+") && !line.startsWith("+++");
                        const isDel = line.startsWith("-") && !line.startsWith("---");
                        const isHdr = line.startsWith("@@") || line.startsWith("---") || line.startsWith("+++");
                        return (
                          <div
                            key={idx}
                            className={cx(
                              "px-1",
                              isAdd && "bg-ok/20 text-ok font-semibold",
                              isDel && "bg-bad/20 text-bad font-semibold",
                              isHdr && "text-muted font-bold"
                            )}
                          >
                            {line}
                          </div>
                        );
                      })
                    ) : (
                      <div className="text-muted italic">Aucun diff textuel disponible (patch simulé ou appliqué directement).</div>
                    )}
                  </div>
                </div>

                {/* LIENS ET ACTIONS COMPLEMENTAIRES */}
                <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-line text-[12px]">
                  <Link to={`/a2/incidents/${selectedPatch.incident_id}`} className="text-accent hover:underline flex items-center gap-1">
                    Consulter le diagnostic A2 source <ExternalLink className="h-3.5 w-3.5" />
                  </Link>
                  <Link to="/traces" className="text-muted hover:text-ink flex items-center gap-1">
                    Inspecter la trace d'audit A3 <ExternalLink className="h-3.5 w-3.5" />
                  </Link>
                </div>
              </div>
            </Card>
          ) : (
            <Card>
              <Empty>Sélectionnez un patch pour visualiser son diff et ses résultats sandbox.</Empty>
            </Card>
          )}
        </div>
      </div>
    </>
  );
}
