import { AlertTriangle, ArrowRightLeft, Brain, CheckCircle2, ChevronRight, CornerDownLeft, ExternalLink, Flag, Package, ShieldAlert, ShieldCheck, Wrench, XCircle } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { fileUrl, type AgentId } from "../lib/api";
import { Badge, Card, Chip, cx, Pill } from "./ui";

export function Markdown({ md }: { md: string }) {
  // les rapports des agents utilisent des retours à la ligne simples : on les garde (sauts de ligne « durs »)
  const text = (md || "").replace(/([^\n])\n(?![\n\s]*[-*#|]|\s*\d+\. |\n)/g, "$1  \n");
  return <div className="prose-agent text-[13.5px]"><ReactMarkdown remarkPlugins={[remarkGfm]}>{text}</ReactMarkdown></div>;
}

const ICON: Record<string, any> = {
  thought: Brain, tool_call: Wrench, observation: Package, validation: ShieldCheck, nudge: CornerDownLeft,
  handoff: AlertTriangle, bus: ArrowRightLeft, final: Flag, error: XCircle,
};
const COLOR: Record<string, string> = {
  thought: "text-info", tool_call: "text-warn", observation: "text-ok", validation: "text-accent", nudge: "text-muted",
  handoff: "text-bad", bus: "text-accent", final: "text-accent", error: "text-bad",
};

function EventRow({ e }: { e: any }) {
  const [open, setOpen] = useState(false);
  const Icon = ICON[e.kind] ?? ChevronRight;
  let body: any = null;
  if (e.kind === "thought") body = e.text ? <p className="italic text-muted">{e.text}</p> : <p className="text-muted">(réflexion)</p>;
  else if (e.kind === "tool_call") body = <p className="break-words font-mono text-[12px]"><b className="text-warn">{e.name}</b>({JSON.stringify(e.args)})</p>;
  else if (e.kind === "observation") body = (
    <div>
      <button onClick={() => setOpen((o) => !o)} className="text-left text-[13px]">
        <span className={e.ok ? "text-ink" : "text-bad"}>{e.summary}</span>
        <span className="ml-2 text-[11px] text-muted">{e.latency_ms} ms · {open ? "masquer" : "détails"}</span>
      </button>
      {open && <pre className="scroll-thin mt-2 max-h-72 overflow-auto rounded-lg border border-line bg-soft p-3 font-mono text-[11px]">{JSON.stringify(e.result, null, 2)}</pre>}
    </div>
  );
  else if (e.kind === "validation") body = e.accepted
    ? <p className="font-semibold text-ok">Validateur : ACCEPTÉ</p>
    : <p className="text-bad">Validateur : REFUSÉ → {JSON.stringify(e.errors)}</p>;
  else if (e.kind === "bus") body = <p><b className="font-mono">{e.src} → {e.dst}</b> · intention <Chip>{e.intent}</Chip> <span className="text-[12px] text-muted">(requête inter-agents, à distance si l'URL est configurée)</span></p>;
  else if (e.kind === "handoff") body = <p className="text-bad">Repli sur le cerveau expert : {e.reason}</p>;
  else if (e.kind === "final") body = <p className="font-semibold">Fin de l'épisode · <span className="font-mono">{e.status}</span></p>;
  else if (e.kind === "nudge") body = <p className="text-muted">Relance : {e.text}</p>;
  else if (e.kind === "error") body = <p className="text-bad">{e.text}</p>;
  return (
    <li className="relative pl-9">
      <span className={cx("absolute left-0 top-0.5 grid h-6 w-6 place-items-center rounded-full border border-line bg-card", COLOR[e.kind])}><Icon className="h-3.5 w-3.5" /></span>
      <div className="mb-0.5 text-[11px] text-muted">tour {e.step} · {e.kind} · {e.t}s</div>
      <div className="text-[13px]">{body}</div>
    </li>
  );
}

export function TraceTimeline({ events, live }: { events: any[]; live?: boolean }) {
  const end = useRef<HTMLDivElement>(null);
  const [follow, setFollow] = useState(true);
  useEffect(() => { if (live && follow) end.current?.scrollIntoView({ block: "nearest" }); }, [events.length, live, follow]);
  return (
    <div>
      {live && <label className="mb-2 flex items-center gap-2 text-[12px] text-muted"><input type="checkbox" checked={follow} onChange={(e) => setFollow(e.target.checked)} />suivre en direct</label>}
      <ol className="relative space-y-3 before:absolute before:bottom-2 before:left-3 before:top-2 before:w-px before:bg-line">
        {events.map((e, i) => <EventRow key={i} e={e} />)}
      </ol>
      <div ref={end} />
    </div>
  );
}

export function RunSummary({ agent, result }: { agent: AgentId; result: any }) {
  const f = result.final || {};
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center gap-2">
        {result.accepted ? <Badge t="ok"><CheckCircle2 className="mr-1 h-3 w-3" />Accepté par le validateur</Badge> : <Badge t="bad"><ShieldAlert className="mr-1 h-3 w-3" />Non accepté → revue humaine</Badge>}
        <Pill status={result.status} />
        {f.risk_level && <Pill status={f.risk_level}>risque {f.risk_level}</Pill>}
        {f.deploy_recommendation && <Pill status={f.deploy_recommendation}>{f.deploy_recommendation}</Pill>}
        {result.handoffs?.length > 0 && <Pill t="warn">repli expert</Pill>}
      </div>
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        {[["Cerveau", result.brain], ["Tours", result.steps], ["Appels d'outils", result.tool_calls], ["Durée", `${result.duration_s} s`]].map(([k, v]) => (
          <div key={k as string} className="rounded-lg border border-line bg-soft/60 px-3 py-2">
            <div className="text-[11px] uppercase tracking-wider text-muted">{k}</div>
            <div className="truncate text-[13px] font-semibold" title={String(v)}>{v}</div>
          </div>
        ))}
      </div>
      {result.handoffs?.length > 0 && <p className="text-[12px] text-warn">Repli : {result.handoffs.join(" · ")}</p>}
      {result.report_md && <div className="rounded-xl border border-line p-5"><Markdown md={result.report_md} /></div>}
      {result.artifacts?.length > 0 && (
        <div className="space-y-3">
          {result.artifacts.map((a: any, i: number) => (
            <details key={i} className="rounded-xl border border-line p-4" open={!!a.svg}>
              <summary className="cursor-pointer text-[13px] font-semibold">{a.title}</summary>
              {a.svg && <div className="svg-box mt-3 overflow-auto" dangerouslySetInnerHTML={{ __html: a.svg }} />}
              {a.md && <div className="mt-3"><Markdown md={a.md} /></div>}
            </details>
          ))}
        </div>
      )}
      {result.trace_slug && (
        <a className="inline-flex items-center gap-1 text-[13px] text-accent hover:underline" href={fileUrl(agent, `/files/traces/${result.trace_slug}.html`)} target="_blank" rel="noreferrer">
          Trace HTML complète (audit) <ExternalLink className="h-3.5 w-3.5" />
        </a>
      )}
    </div>
  );
}

/** Carte « exécution en cours / terminée » : trace en direct à gauche, résultat à droite. */
export function LiveRun({ agent, job, events, title }: { agent: AgentId; job: any; events: any[]; title: string }) {
  const running = job && (job.status === "running" || job.status === "queued");
  return (
    <div className="grid gap-5 xl:grid-cols-[minmax(0,5fr)_minmax(0,6fr)]">
      <Card title={title} sub={running ? "L'agent raisonne : chaque pensée, outil et observation s'affiche en direct" : `${events.length} événements`}
        right={running ? <Pill t="warn"><span className="pulse-dot">●</span> en cours</Pill> : job?.status === "error" ? <Pill t="bad">erreur</Pill> : <Pill t="ok">terminé</Pill>}>
        <div className="scroll-thin max-h-[640px] overflow-y-auto pr-2"><TraceTimeline events={events} live={running} /></div>
      </Card>
      <Card title="Résultat" sub="Rapport validé, publié vers l'orchestrateur">
        {job?.status === "done" && job.result ? <RunSummary agent={agent} result={job.result} />
          : job?.status === "error" ? <p className="text-bad">{job.error}</p>
            : <p className="text-[13px] text-muted">Le rapport apparaîtra ici dès que l'agent aura soumis une conclusion acceptée par le validateur.</p>}
      </Card>
    </div>
  );
}
