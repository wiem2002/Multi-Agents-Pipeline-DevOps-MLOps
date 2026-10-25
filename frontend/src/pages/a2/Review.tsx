import { Check, X } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { Card, Chip, Empty, ErrorBox, Offline, PageHeader, Pill, Spinner, Table } from "../../components/ui";
import { api, useApi } from "../../lib/api";

/** Human-in-the-loop : un diagnostic ne devient un précédent (mémoire RAG d'A2 + récurrence d'A6) qu'après validation. */
export default function Review() {
  const r = useApi("A2", "/api/review", { interval: 10000 });
  return (
    <>
      <PageHeader title="Revue humaine (HITL) · A2" sub="Un diagnostic proposé n'est JAMAIS réutilisé tant qu'un humain ne l'a pas validé. Une fois validé, il rejoint la mémoire d'incidents d'A2 et est transmis à A6 (risque de récurrence)." />
      {r.error ? <Offline agent="A2" error={r.error} onRetry={r.reload} /> : !r.data ? <Spinner /> : (
        <div className="grid gap-5 xl:grid-cols-12">
          <div className="space-y-4 xl:col-span-7">
            <h2 className="text-[15px] font-semibold">En attente ({r.data.pending.length})</h2>
            {r.data.pending.length === 0 && <Empty>Aucun diagnostic en attente. Diagnostiquez un incident pour en produire un.</Empty>}
            {r.data.pending.map((p: any) => <PendingCard key={p.incident_id} p={p} onDone={r.reload} />)}
          </div>
          <div className="space-y-5 xl:col-span-5">
            <Card title={`Validés (${r.data.validated.length})`} sub="Mémoire épisodique persistante (memory/validated_incidents.jsonl)" pad={false}>
              <div className="px-6 pb-6">
                {r.data.validated.length === 0 ? <Empty>Aucun incident validé.</Empty> : (
                  <Table head={["Incident", "Catégorie", "Résolution", "Par"]}>
                    {r.data.validated.map((v: any) => (
                      <tr key={v.incident_id} className="border-b border-line last:border-0">
                        <td className="px-3 py-2 font-mono">{v.incident_id}</td><td className="px-3 py-2"><Chip>{v.category}</Chip></td>
                        <td className="px-3 py-2 text-[12px]">{v.resolution}</td><td className="px-3 py-2 text-[12px] text-muted">{v.validated_by ?? v.source}</td>
                      </tr>
                    ))}
                  </Table>
                )}
              </div>
            </Card>
            {r.data.rejected.length > 0 && (
              <Card title={`Rejetés (${r.data.rejected.length})`} sub="Jamais réutilisés comme précédents" pad={false}>
                <div className="px-6 pb-6">
                  <Table head={["Incident", "Motif", "Par"]}>
                    {r.data.rejected.map((v: any, i: number) => (
                      <tr key={i} className="border-b border-line last:border-0">
                        <td className="px-3 py-2 font-mono">{v.incident_id}</td><td className="px-3 py-2 text-[12px]">{v.reason}</td><td className="px-3 py-2 text-[12px] text-muted">{v.rejected_by}</td>
                      </tr>
                    ))}
                  </Table>
                </div>
              </Card>
            )}
          </div>
        </div>
      )}
    </>
  );
}

function PendingCard({ p, onDone }: { p: any; onDone: () => void }) {
  const [resolution, setResolution] = useState("");
  const [reviewer, setReviewer] = useState(() => { try { return localStorage.getItem("agentdeploy.reviewer") || ""; } catch { return ""; } });
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const act = async (kind: "validate" | "reject") => {
    setBusy(true); setErr(null);
    try { localStorage.setItem("agentdeploy.reviewer", reviewer); } catch { /* */ }
    try {
      const body = kind === "validate" ? { resolution, reviewer: reviewer || "humain" } : { reason: resolution || "diagnostic jugé incorrect", reviewer: reviewer || "humain" };
      const res = await api("A2", `/api/review/${p.incident_id}/${kind}`, { json: body });
      setMsg(kind === "validate" ? (res.forwarded_to_a6 ? "Validé et transmis à A6." : "Validé (A6 non configuré : non transmis).") : "Rejeté.");
      setTimeout(onDone, 900);
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  };
  return (
    <Card title={<span className="flex items-center gap-2"><Link className="font-mono hover:text-accent" to={`/a2/incidents/${p.incident_id}`}>{p.incident_id}</Link><Chip>{p.root_cause_type}</Chip><Pill t="warn" mono={false}>en attente</Pill></span>}
      sub={`${p.service} · ${p.date} · catégorie ${p.category} · soumis ${p.submitted_at ?? ""}`}>
      <p className="text-[13px]">{p.agent_summary ?? p.summary}</p>
      <div className="mt-2 flex flex-wrap gap-1">{(p.evidence_ids ?? []).map((e: string) => <Chip key={e}>{e}</Chip>)}</div>
      <div className="mt-4 grid gap-2 sm:grid-cols-[1fr_180px]">
        <input className="input" placeholder="Résolution appliquée (ou motif du rejet)" value={resolution} onChange={(e) => setResolution(e.target.value)} />
        <input className="input" placeholder="Votre nom" value={reviewer} onChange={(e) => setReviewer(e.target.value)} />
      </div>
      <div className="mt-3 flex gap-2">
        <button className="btn-primary" disabled={busy} onClick={() => act("validate")}><Check className="h-4 w-4" />Valider</button>
        <button className="btn-ghost text-bad" disabled={busy} onClick={() => act("reject")}><X className="h-4 w-4" />Rejeter</button>
        {msg && <span className="self-center text-[13px] text-ok">{msg}</span>}
      </div>
      {err && <div className="mt-3"><ErrorBox>{err}</ErrorBox></div>}
    </Card>
  );
}
