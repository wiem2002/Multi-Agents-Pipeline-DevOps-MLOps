import { CheckCircle2, FileArchive, GitBranch, KeyRound, Play, RefreshCw, RotateCcw, ShieldAlert, XCircle } from "lucide-react";
import { useEffect, useState } from "react";
import { Card, Chip, Empty, ErrorBox, Field, KV, PageHeader, Pill, Spinner, Table, cx } from "../../components/ui";
import { useApi } from "../../lib/api";
import { ago, type Tone } from "../../lib/format";
import { orch, orchToken, orchUrl, setOrchToken, uploadZip, useOrch } from "../../lib/orchestrator";

/** Boucle de remédiation orchestrée par LangGraph (D-043/D-045) :
 *  source (Git ou zip) → incident A2 → A4 provisoire → décision humaine → Policy → A5. */

const FLOW_TONE: Record<string, Tone> = {
  AWAITING_HUMAN: "warn", DONE: "ok", REJECTED: "neutral", NO_PLAN: "neutral", A5_UNCERTAIN: "bad", A5_ERROR: "bad",
  POLICY_ERROR: "bad", A2_UNAVAILABLE: "bad", A5_UNAVAILABLE: "bad", UNKNOWN_INCIDENT: "warn", UNKNOWN_SERVICE: "warn",
};
const A5_TONE: Record<string, Tone> = { RECOVERED: "ok", DENIED: "bad", EXPIRED: "bad", STALE_TARGET: "warn",
  FAILED: "bad", ESCALATED: "warn", COMPENSATING: "warn", HUMAN_REVIEW: "warn", UNKNOWN: "bad" };
const CHECK_TONE: Record<string, Tone> = { MATCH: "ok", MISMATCH: "bad", NO_MANIFEST: "warn" };
const REVIEWER = /^[A-Za-z0-9][A-Za-z0-9._@-]{0,63}$/;

function InfraMode({ mode }: { mode?: string | null }) {
  if (!mode) return null;
  return <Pill t={mode === "REAL" ? "info" : "warn"}>{mode === "REAL" ? "infra RÉELLE" : "infra SIMULÉE"}</Pill>;
}

function TokenBar({ health }: { health: any }) {
  const [token, setToken] = useState(orchToken());
  const online = !!health.data && !health.error;
  return (
    <Card title="Orchestrateur LangGraph" sub={<>Adresse <span className="mono">{orchUrl()}</span> · jeton opérateur (ORCH_OPERATOR_TOKEN) gardé dans cet onglet seulement.</>}
      right={<Pill t={online ? "ok" : "bad"}>{online ? "en ligne" : "hors ligne"}</Pill>}>
      <div className="flex flex-wrap items-center gap-2">
        <KeyRound className="h-4 w-4 text-muted" />
        <input className="input max-w-[420px] flex-1 font-mono" type="password" placeholder="jeton opérateur (≥ 32 caractères)" value={token}
          onChange={(e) => setToken(e.target.value)} />
        <button className="btn-primary" onClick={() => setOrchToken(token)}>Enregistrer</button>
        {orchToken() && <button className="btn-ghost" onClick={() => { setOrchToken(""); setToken(""); }}>Oublier</button>}
      </div>
      {!online && <p className="mt-3 text-[12px] text-muted">Lancez <span className="mono">Backend\Orchestrator-LangGraph\lancer_orchestrateur.ps1</span> (ou <span className="mono">start_all.ps1</span>, qui affiche le jeton).</p>}
    </Card>
  );
}

function SourceSummary({ src }: { src: any }) {
  const s = src.summary || {};
  return (
    <div className="space-y-2 text-[13px]">
      <div className="flex flex-wrap items-center gap-2">
        <Chip>{src.source_id}</Chip><Pill t="info">{src.kind}</Pill>
        <span className="truncate font-mono text-[12px] text-muted">{src.origin}</span>
      </div>
      <div className="grid grid-cols-2 gap-x-6 sm:grid-cols-4">
        <KV k="Fichiers" v={s.files} />
        <KV k="Workflows CI" v={s.ci_workflows?.length ?? 0} />
        <KV k="Dockerfiles" v={s.dockerfiles?.length ?? 0} />
        <KV k="Workloads K8s" v={s.deployments?.length ?? 0} />
      </div>
      {s.languages?.length > 0 && <div className="flex flex-wrap gap-1">{s.languages.map((l: any) => <Chip key={l.ext}>{l.ext} · {l.files}</Chip>)}</div>}
      {s.deployments?.length > 0 && (
        <div className="flex flex-wrap gap-1">{s.deployments.map((d: any, i: number) => (
          <Chip key={i}>{d.kind} {d.namespace ? `${d.namespace}/` : ""}{d.name}</Chip>))}</div>
      )}
    </div>
  );
}

function SourceInput({ onSource }: { onSource: (s: any) => void }) {
  const [mode, setMode] = useState<"git" | "zip">("git");
  const [url, setUrl] = useState("https://github.com/techiescamp/mlops-for-devops");
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const run = async () => {
    setBusy(true); setErr(null);
    try { onSource(mode === "git" ? await orch("/api/sources/git", { json: { url }, timeout: 120000 }) : await uploadZip(file!)); }
    catch (e: any) { setErr(e.message); }
    finally { setBusy(false); }
  };
  return (
    <div className="space-y-3">
      <div className="flex gap-2">
        <button className={mode === "git" ? "btn-primary" : "btn-ghost"} onClick={() => setMode("git")}><GitBranch className="h-3.5 w-3.5" />Lien Git</button>
        <button className={mode === "zip" ? "btn-primary" : "btn-ghost"} onClick={() => setMode("zip")}><FileArchive className="h-3.5 w-3.5" />Archive zip</button>
      </div>
      {mode === "git" ? (
        <Field label="Dépôt public (https://github.com/<propriétaire>/<dépôt>)">
          <input className="input font-mono" value={url} onChange={(e) => setUrl(e.target.value)} />
        </Field>
      ) : (
        <Field label="Archive .zip (50 Mo max ; chemins hors dossier, liens et archives chiffrées refusés)">
          <input className="input" type="file" accept=".zip,application/zip" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
        </Field>
      )}
      <button className="btn-primary" disabled={busy || (mode === "git" ? !url : !file)} onClick={run}>
        {busy ? <RefreshCw className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}{mode === "git" ? "Cloner et analyser" : "Envoyer et analyser"}
      </button>
      {err && <ErrorBox>{err}</ErrorBox>}
    </div>
  );
}

function Decision({ flow, onDone }: { flow: any; onDone: (f: any) => void }) {
  const [reviewer, setReviewer] = useState("sre");
  const [comment, setComment] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const send = async (approve: boolean) => {
    setBusy(true); setErr(null);
    try { onDone(await orch(`/api/a5flow/${flow.thread_id}/decision`, { json: { approve, reviewer, comment }, timeout: 180000 })); }
    catch (e: any) { setErr(e.message); }
    finally { setBusy(false); }
  };
  const p = flow.proposal || {};
  return (
    <div className="space-y-3 rounded-xl border border-warn/40 bg-warn/5 p-4">
      <div className="flex items-center gap-2 font-semibold text-warn"><ShieldAlert className="h-4 w-4" />Décision humaine requise</div>
      <div className="grid gap-x-6 sm:grid-cols-2">
        <KV k="Action" v={<span className="mono">{p.action_type}</span>} />
        <KV k="Cible" v={<span className="mono">{p.target?.namespace}/{p.target?.deployment}</span>} />
        <KV k="Révision" v={<span className="mono">{p.expected_current_revision} → {p.rollback_revision}</span>} />
        <KV k="Hypothèse A2" v={`${p.hypothesis_type} (${Math.round((p.support_share ?? 0) * 100)} %)`} />
        <KV k="Risque" v={p.risk} />
        <KV k="Plan" v={<span className="mono">{p.source}</span>} />
      </div>
      <p className="text-[13px] text-muted">{p.rationale}</p>
      {flow.source_check?.status === "MISMATCH" && <ErrorBox>{flow.source_check.detail}</ErrorBox>}
      <div className="flex flex-wrap items-end gap-2">
        <Field label="Relecteur"><input className={cx("input w-40 font-mono", !REVIEWER.test(reviewer) && "border-bad")} value={reviewer} onChange={(e) => setReviewer(e.target.value)} /></Field>
        <div className="min-w-[200px] flex-1"><Field label="Commentaire"><input className="input" maxLength={500} value={comment} onChange={(e) => setComment(e.target.value)} /></Field></div>
        <button className="btn-primary" disabled={busy || !REVIEWER.test(reviewer)} onClick={() => send(true)}><CheckCircle2 className="h-3.5 w-3.5" />Approuver</button>
        <button className="btn-ghost" disabled={busy || !REVIEWER.test(reviewer)} onClick={() => send(false)}><XCircle className="h-3.5 w-3.5" />Rejeter</button>
      </div>
      {err && <ErrorBox>{err}</ErrorBox>}
    </div>
  );
}

function FlowDetail({ id, onChange }: { id: string; onChange: () => void }) {
  const f = useOrch<any>(`/api/a5flow/${id}`, 4000);
  const [err, setErr] = useState<string | null>(null);
  if (f.error) return <ErrorBox>{f.error.message}</ErrorBox>;
  if (!f.data) return <Spinner />;
  const flow = f.data;
  const done = (x: any) => { f.setData(x); onChange(); };
  const retry = async () => {
    setErr(null);
    try { done(await orch(`/api/a5flow/${id}/retry`, { method: "POST", timeout: 180000 })); } catch (e: any) { setErr(e.message); }
  };
  const r = flow.result;
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <Chip>{flow.thread_id}</Chip>
        <Pill t={FLOW_TONE[flow.status] ?? "neutral"}>{flow.status}</Pill>
        {flow.a5_status && <Pill t={A5_TONE[flow.a5_status] ?? "neutral"}>A5 {flow.a5_status}</Pill>}
        <InfraMode mode={flow.infra_mode} />
        {flow.a2_incident_simulated && <Pill t="warn">incident A2 simulé</Pill>}
        {flow.source_check && <Pill t={CHECK_TONE[flow.source_check.status] ?? "neutral"}>source {flow.source_check.status}</Pill>}
      </div>
      <div className="grid gap-x-6 sm:grid-cols-2">
        <KV k="Incident" v={<span className="mono">{flow.incident_id}</span>} />
        <KV k="Service / env." v={`${flow.service ?? "—"} · ${flow.environment ?? "—"}`} />
        <KV k="Cible (catalogue)" v={flow.target ? <span className="mono">{flow.target.namespace}/{flow.target.deployment}</span> : "—"} />
        <KV k="Révision en ligne" v={<span className="mono">{flow.live_revision ?? "—"}</span>} />
        <KV k="Source" v={flow.source ? <span className="mono text-[12px]">{flow.source.origin}</span> : "aucune"} />
        <KV k="Autorisation Policy" v={<span className="mono">{flow.approval_ref ?? "—"}</span>} />
      </div>
      {flow.source_check && <p className="text-[12px] text-muted">Contrôle de la source : {flow.source_check.detail}. La cible vient toujours du catalogue de l'orchestrateur, jamais de la source.</p>}
      {flow.no_plan_reason && <p className="text-[13px] text-muted">Aucun plan : {flow.no_plan_reason}</p>}
      {flow.awaiting_human && <Decision flow={flow} onDone={done} />}
      {flow.status === "A5_UNCERTAIN" && (
        <div className="flex items-center gap-2"><button className="btn-ghost" onClick={retry}><RotateCcw className="h-3.5 w-3.5" />Relancer la même action</button>
          <span className="text-[12px] text-muted">effet incertain : A5 est idempotent, la relance rejoue exactement la même ApprovedAction.</span></div>
      )}
      {r && (
        <div className="grid gap-x-6 rounded-xl border border-line p-4 sm:grid-cols-2">
          <KV k="Statut A5" v={<Pill t={A5_TONE[r.status] ?? "neutral"}>{r.status}</Pill>} />
          <KV k="Verdict" v={<span className="mono">{r.verdict ?? "—"}</span>} />
          <KV k="Avant → après" v={<span className="mono">{r.before_revision ?? "—"} → {r.after_revision ?? "—"}</span>} />
          <KV k="Code raison" v={<span className="mono text-[12px]">{r.reason_code ?? "—"}</span>} />
          <KV k="Audit" v={<span className="mono text-[12px]">{r.audit_status}{r.audit_ref ? ` · ${r.audit_ref}` : ""}</span>} />
          <KV k="Preuves" v={<span className="mono text-[11px]">{(r.evidence_ids || []).join(", ") || "—"}</span>} />
        </div>
      )}
      {(flow.error || err) && <ErrorBox>{err ?? flow.error}</ErrorBox>}
      <div>
        <div className="mb-2 text-[12px] font-semibold uppercase tracking-wider text-muted">Trace du graphe</div>
        <ol className="space-y-1.5">
          {(flow.events || []).map((e: any, i: number) => (
            <li key={i} className="flex gap-3 text-[13px]">
              <span className="w-24 shrink-0 font-mono text-[11px] text-muted">{e.node}</span>
              <span className="flex-1">{e.detail}</span>
              <span className="shrink-0 text-[11px] text-muted">{ago(e.at)}</span>
            </li>
          ))}
        </ol>
      </div>
    </div>
  );
}

export default function Remediation() {
  const health = useOrch<any>("/health", 10000);
  const sources = useOrch<any>(orchToken() ? "/api/sources" : null);
  const flows = useOrch<any>(orchToken() ? "/api/a5flow" : null, 5000);
  const incidents = useApi<any[]>("A2", "/api/incidents", { interval: 30000 });
  const [source, setSource] = useState<any | null>(null);
  const [incident, setIncident] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => { if (!incident && incidents.data?.length) setIncident(incidents.data[0].id); }, [incidents.data, incident]);

  const start = async () => {
    setBusy(true); setErr(null);
    try {
      const f = await orch("/api/a5flow/start", { json: { incident_id: incident, source_id: source?.source_id ?? null }, timeout: 120000 });
      setSelected(f.thread_id); flows.reload();
    } catch (e: any) { setErr(e.message); }
    finally { setBusy(false); }
  };

  return (
    <>
      <PageHeader title="Remédiation orchestrée · A5"
        sub="Entrée du workflow (dépôt Git ou zip) → diagnostic A2 → plan A4 (provisoire) → décision humaine → autorisation Policy signée → exécution A5 et vérification." />
      <div className="grid gap-5 xl:grid-cols-12">
        <div className="space-y-5 xl:col-span-5">
          <TokenBar health={health} />
          <Card title="1 · Entrée du workflow" sub="Le dépôt est cloné ou décompressé dans un dossier isolé, puis résumé ; rien n'y est exécuté.">
            <SourceInput onSource={(s) => { setSource(s); sources.reload(); }} />
            {source && <div className="mt-4 border-t border-line pt-4"><SourceSummary src={source} /></div>}
            {sources.data?.sources?.length > 0 && (
              <div className="mt-4">
                <Field label="Ou réutiliser une source récente">
                  <select className="input" value={source?.source_id ?? ""} onChange={(e) => setSource(sources.data.sources.find((s: any) => s.source_id === e.target.value) ?? null)}>
                    <option value="">— aucune source —</option>
                    {sources.data.sources.map((s: any) => <option key={s.source_id} value={s.source_id}>{s.source_id} · {s.origin}</option>)}
                  </select>
                </Field>
              </div>
            )}
          </Card>
          <Card title="2 · Démarrer la remédiation" sub="L'incident vient de A2 ; la cible est lue par A5 dans le catalogue de l'orchestrateur.">
            <div className="space-y-3">
              <Field label="Incident (A2)">
                {incidents.data?.length ? (
                  <select className="input font-mono" value={incident} onChange={(e) => setIncident(e.target.value)}>
                    {incidents.data.map((i) => <option key={i.id} value={i.id}>{i.id} · {i.service}{i.label ? ` · ${i.label}` : ""}</option>)}
                  </select>
                ) : <input className="input font-mono" placeholder="INC-042" value={incident} onChange={(e) => setIncident(e.target.value)} />}
              </Field>
              <div className="text-[12px] text-muted">Source jointe : {source ? <span className="mono">{source.source_id}</span> : "aucune (facultatif)"}</div>
              <button className="btn-primary" disabled={busy || !incident || !orchToken()} onClick={start}>
                {busy ? <RefreshCw className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}Lancer le graphe LangGraph
              </button>
              {err && <ErrorBox>{err}</ErrorBox>}
            </div>
          </Card>
        </div>
        <div className="space-y-5 xl:col-span-7">
          <Card title="3 · Flux" sub="Un flux s'arrête obligatoirement sur la décision humaine ; l'état survit au redémarrage (checkpoints SQLite)." pad={false}>
            {flows.error ? <div className="p-6"><ErrorBox>{flows.error.message}</ErrorBox></div>
              : !orchToken() ? <div className="p-6"><Empty>Saisissez le jeton opérateur pour voir les flux.</Empty></div>
                : !flows.data ? <div className="p-6"><Spinner /></div>
                  : flows.data.flows.length === 0 ? <div className="p-6"><Empty>Aucun flux pour l'instant.</Empty></div> : (
                    <Table head={["Flux", "Incident", "Statut", "A5", "Infra", "Source"]}>
                      {flows.data.flows.map((f: any) => (
                        <tr key={f.thread_id} onClick={() => setSelected(f.thread_id)}
                          className={cx("cursor-pointer border-b border-line last:border-0 hover:bg-soft/60", selected === f.thread_id && "bg-soft")}>
                          <td className="px-3 py-2.5 font-mono text-[12px]">{f.thread_id}</td>
                          <td className="px-3 py-2.5 font-mono text-[12px]">{f.incident_id}</td>
                          <td className="px-3 py-2.5"><Pill t={FLOW_TONE[f.status] ?? "neutral"}>{f.awaiting_human ? "⏸ " : ""}{f.status}</Pill></td>
                          <td className="px-3 py-2.5">{f.a5_status ? <Pill t={A5_TONE[f.a5_status] ?? "neutral"}>{f.a5_status}</Pill> : "—"}</td>
                          <td className="px-3 py-2.5"><InfraMode mode={f.infra_mode} /></td>
                          <td className="px-3 py-2.5 font-mono text-[11px] text-muted">{f.source_id ?? "—"}</td>
                        </tr>
                      ))}
                    </Table>
                  )}
          </Card>
          {selected && <Card title="Détail du flux"><FlowDetail key={selected} id={selected} onChange={flows.reload} /></Card>}
        </div>
      </div>
    </>
  );
}
