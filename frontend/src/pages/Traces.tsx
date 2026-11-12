import { ArrowLeft, ExternalLink } from "lucide-react";
import { useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { Markdown, TraceTimeline } from "../components/AgentRun";
import { AgentTag, Card, Chip, Empty, Offline, PageHeader, Pill, Spinner, Table } from "../components/ui";
import { fileUrl, useApi, type AgentId } from "../lib/api";
import { short } from "../lib/format";

export function Traces() {
  const t1 = useApi<any[]>("A1", "/api/traces", { interval: 15000 });
  const t2 = useApi<any[]>("A2", "/api/traces", { interval: 15000 });
  const t3 = useApi<any[]>("A3", "/api/traces", { interval: 15000 });
  const t5 = useApi<any[]>("A5", "/api/traces", { interval: 15000 });
  const t6 = useApi<any[]>("A6", "/api/traces", { interval: 15000 });
  const t7 = useApi<any[]>("A7", "/api/traces", { interval: 15000 });
  const [agent, setAgent] = useState("all");
  const [q, setQ] = useState("");
  const nav = useNavigate();
  const rows = useMemo(() => {
    const all = [
      ...(t1.data ?? []).map((t) => ({ ...t, aid: "A1", task: t.task || t.name || "Span OTel A1", mtime: t.mtime || t.start_time || "Récemment", status: t.status || (t.status_code !== "ERROR" ? "SUCCESS" : "ERROR"), accepted: t.accepted !== undefined ? t.accepted : t.status_code !== "ERROR" })),
      ...(t2.data ?? []).map((t) => ({ ...t, aid: "A2" })),
      ...(t3.data ?? []).map((t) => ({ ...t, aid: "A3" })),
      ...(t5.data ?? []).map((t) => ({ ...t, aid: "A5" })),
      ...(t6.data ?? []).map((t) => ({ ...t, aid: "A6" })),
      ...(t7.data ?? []).map((t) => ({ ...t, aid: "A7" })),
    ]
      .filter((t) => agent === "all" || t.aid === agent)
      .filter((t) => !q || ((t.task || "") + (t.slug || "") + (t.brain || "")).toLowerCase().includes(q.toLowerCase()));
    return all.sort((a, b) => ((a.mtime || "") < (b.mtime || "") ? 1 : -1));
  }, [t1.data, t2.data, t3.data, t5.data, t6.data, t7.data, agent, q]);
  return (
    <>
      <PageHeader title="Traces & audit multi-agents" sub="Chaque épisode d'agent est tracé pas à pas (A1, A2, A3, A5, A6, A7, Orchestrateur) — service transverse Gouvernance & Audit." />
      <Card pad={false}>
        <div className="flex flex-wrap gap-2 p-4">
          <select className="input w-auto text-[13px]" value={agent} onChange={(e) => setAgent(e.target.value)}>
            <option value="all">tous les agents (A1-A7)</option>
            <option value="A1">A1 · Observabilité & Détection</option>
            <option value="A2">A2 · Diagnostic & RCA</option>
            <option value="A3">A3 · Réparation de Code</option>
            <option value="A5">A5 · Exécution & Reprise</option>
            <option value="A6">A6 · Fiabilité & Drift</option>
            <option value="A7">A7 · CI/CD & FinOps</option>
          </select>
          <input className="input max-w-sm" placeholder="filtrer les traces…" value={q} onChange={(e) => setQ(e.target.value)} />
          <span className="ml-auto self-center text-[12px] text-muted">{rows.length} trace(s) active(s)</span>
        </div>
        {rows.length === 0 ? <div className="p-6"><Empty>Aucune trace disponible pour cet agent.</Empty></div> : (
          <Table head={["Agent", "Tâche", "Statut", "Cerveau", "Outils", "Inter-agents", "Date"]}>
            {rows.map((t) => (
              <tr key={t.aid + t.slug} onClick={() => nav(`/traces/${t.aid}/${encodeURIComponent(t.slug)}`)} className="cursor-pointer border-b border-line last:border-0 hover:bg-soft/60">
                <td className="px-3 py-2.5"><AgentTag id={t.aid} /></td>
                <td className="px-3 py-2.5"><div className="max-w-[420px] truncate">{t.task}</div><div className="font-mono text-[11px] text-muted">{t.slug}</div></td>
                <td className="px-3 py-2.5"><Pill status={t.accepted ? t.status : "HUMAN_REVIEW"}>{t.status}</Pill></td>
                <td className="px-3 py-2.5 text-[12px] text-muted">{short(t.brain ?? "", 40)}{t.handoff && <Pill t="warn" className="ml-1">repli</Pill>}</td>
                <td className="px-3 py-2.5 font-mono">{t.tool_calls}</td>
                <td className="px-3 py-2.5 font-mono">{t.bus || "—"}</td>
                <td className="px-3 py-2.5 text-[12px] text-muted">{t.mtime}</td>
              </tr>
            ))}
          </Table>
        )}
      </Card>
    </>
  );
}

export function TraceView() {
  const { agent, slug } = useParams();
  const t = useApi(agent as AgentId, `/api/traces/${encodeURIComponent(slug ?? "")}`);
  if (t.error) return <Offline agent={agent!} error={t.error} onRetry={t.reload} />;
  if (!t.data) return <Spinner />;
  const d = t.data;
  return (
    <>
      <Link to="/traces" className="mb-3 inline-flex items-center gap-1 text-[13px] text-muted hover:text-ink"><ArrowLeft className="h-4 w-4" />Traces</Link>
      <PageHeader title={d.task} sub={<span className="flex flex-wrap items-center gap-2"><AgentTag id={agent!} />{d.agent} · {d.brain} · {d.duration_s} s <Pill status={d.meta?.accepted ? d.meta?.status : "HUMAN_REVIEW"}>{d.meta?.status}</Pill></span>}
        right={<a className="btn-ghost" href={fileUrl(agent as AgentId, `/files/traces/${slug}.html`)} target="_blank" rel="noreferrer">Trace HTML <ExternalLink className="h-3.5 w-3.5" /></a>} />
      <div className="grid gap-5 xl:grid-cols-[minmax(0,5fr)_minmax(0,6fr)]">
        <Card title="Raisonnement pas à pas" sub={`${d.events.length} événements`}>
          <div className="scroll-thin max-h-[760px] overflow-y-auto pr-2"><TraceTimeline events={d.events} /></div>
        </Card>
        <div className="space-y-5">
          <Card title="Rapport">{d.report_md ? <Markdown md={d.report_md} /> : <Empty>Aucun rapport accepté (revue humaine).</Empty>}</Card>
          {d.artifacts?.map((a: any, i: number) => (
            <Card key={i} title={a.title}>
              {a.svg && <div className="svg-box overflow-auto" dangerouslySetInnerHTML={{ __html: a.svg }} />}
              {a.md && <Markdown md={a.md} />}
            </Card>
          ))}
          {d.meta?.ideas && (
            <Card title="Outils ↔ idées" sub="Quelle idée (Selected / Backup) chaque outil implémente">
              <div className="flex flex-wrap gap-1.5">{Object.entries(d.meta.ideas).map(([k, v]: any) => <Chip key={k}>{k} · {v}</Chip>)}</div>
            </Card>
          )}
        </div>
      </div>
    </>
  );
}
