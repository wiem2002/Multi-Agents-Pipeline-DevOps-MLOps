import { ArrowLeft, ExternalLink } from "lucide-react";
import { useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { Markdown, TraceTimeline } from "../components/AgentRun";
import { AgentTag, Card, Chip, Empty, Offline, PageHeader, Pill, Spinner, Table } from "../components/ui";
import { fileUrl, useApi, type AgentId } from "../lib/api";
import { short } from "../lib/format";

export function Traces() {
  const t6 = useApi<any[]>("A6", "/api/traces", { interval: 20000 });
  const t2 = useApi<any[]>("A2", "/api/traces", { interval: 20000 });
  const [agent, setAgent] = useState("all");
  const [q, setQ] = useState("");
  const nav = useNavigate();
  const rows = useMemo(() => {
    const all = [...(t6.data ?? []).map((t) => ({ ...t, aid: "A6" })), ...(t2.data ?? []).map((t) => ({ ...t, aid: "A2" }))]
      .filter((t) => agent === "all" || t.aid === agent)
      .filter((t) => !q || (t.task + t.slug + t.brain).toLowerCase().includes(q.toLowerCase()));
    return all.sort((a, b) => (a.mtime < b.mtime ? 1 : -1));
  }, [t6.data, t2.data, agent, q]);
  return (
    <>
      <PageHeader title="Traces & audit" sub="Chaque épisode d'agent est tracé pas à pas (pensées, outils, observations, validation, messages inter-agents) — service transverse Gouvernance & Audit." />
      <Card pad={false}>
        <div className="flex flex-wrap gap-2 p-4">
          <select className="input w-auto" value={agent} onChange={(e) => setAgent(e.target.value)}><option value="all">tous les agents</option><option>A2</option><option>A6</option></select>
          <input className="input max-w-sm" placeholder="filtrer…" value={q} onChange={(e) => setQ(e.target.value)} />
          <span className="ml-auto self-center text-[12px] text-muted">{rows.length} trace(s)</span>
        </div>
        {t6.error && t2.error ? <div className="p-6"><Offline agent="A2/A6" error={t6.error} /></div> : !t6.data && !t2.data ? <div className="p-6"><Spinner /></div> : rows.length === 0 ? <div className="p-6"><Empty>Aucune trace.</Empty></div> : (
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
