import { ArrowLeft, Play } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { LiveRun, Markdown } from "../../components/AgentRun";
import BrainSelect from "../../components/BrainSelect";
import { Badge, Card, Chip, Empty, ErrorBox, KV, Offline, PageHeader, Pill, Spinner } from "../../components/ui";
import { api, useApi, useJob } from "../../lib/api";
import { REVIEW_LABEL, SEVERITY_LABEL } from "../../lib/format";
import { AUDIENCE, usePrefs } from "../../lib/prefs";

const SRC_COLOR: Record<string, string> = { deploy: "text-info", ci: "text-warn", log: "text-bad", config: "text-accent", data: "text-ok", metric: "text-muted", mlflow: "text-info" };

export default function IncidentDetail() {
  const { id } = useParams();
  const d = useApi("A2", `/api/incidents/${id}`);
  const { brain, setBrain, role } = usePrefs();
  const [adapter, setAdapter] = useState("");
  const [audience, setAudience] = useState<string>(AUDIENCE[role]);
  const [params, setParams] = useSearchParams();
  const [err, setErr] = useState<string | null>(null);
  const jobId = params.get("job");
  const { job, events } = useJob("A2", jobId);
  const running = job && (job.status === "running" || job.status === "queued");
  useEffect(() => { if (job?.status === "done") d.reload(); }, [job?.status]); // eslint-disable-line
  useEffect(() => setAudience(AUDIENCE[role]), [role]);

  const run = async () => {
    setErr(null);
    try {
      const j = await api("A2", "/api/diagnose", { json: { incident_id: id, brain, adapter: adapter || undefined, audience } });
      setParams({ job: j.id });
    } catch (e: any) { setErr(e.message); }
  };

  if (d.error) return <Offline agent="A2" error={d.error} onRetry={d.reload} />;
  if (!d.data) return <Spinner />;
  const { row, anomaly_event: ev, evidence, log_window, report_md, causal_graph_svg, on_demand } = d.data;
  return (
    <>
      <Link to="/a2/incidents" className="mb-3 inline-flex items-center gap-1 text-[13px] text-muted hover:text-ink"><ArrowLeft className="h-4 w-4" />Incidents</Link>
      <PageHeader title={<span className="font-mono">{id}</span>}
        sub={<span className="flex flex-wrap items-center gap-2"><Badge t={ev.severity === "SEV2" ? "warn" : ev.severity === "SEV1" ? "bad" : "info"}>{SEVERITY_LABEL[ev.severity] ?? ev.severity}</Badge>
          <span className="font-mono">{ev.signal} = {ev.value}</span> (normal {ev.baseline}) sur <Link className="font-mono text-accent" to={`/a6/services/${ev.service_id}`}>{ev.service_id}</Link> · {ev.environment}
          {row.review && <Pill status={row.review} mono={false}>{REVIEW_LABEL[row.review]}</Pill>}</span>} />

      <Card className="mb-5" title="Diagnostiquer avec A2" sub="L'agent lit l'alerte, réduit les logs (Drain3/DeepLog), classe les erreurs, interroge sa mémoire (RAG), consulte A6 si utile, puis soumet au validateur.">
        <div className="flex flex-wrap items-center gap-3">
          <BrainSelect agent="A2" value={brain} onChange={setBrain} adapter={adapter} onAdapter={setAdapter} />
          <select className="input w-auto" value={audience} onChange={(e) => setAudience(e.target.value)}>
            <option value="sre">audience : SRE</option><option value="ml_engineer">audience : ML engineer</option><option value="product">audience : PM produit</option>
          </select>
          <button className="btn-primary ml-auto" onClick={run} disabled={running}><Play className="h-4 w-4" />{running ? "Diagnostic en cours…" : "Lancer le diagnostic"}</button>
        </div>
        {err && <div className="mt-3"><ErrorBox>{err}</ErrorBox></div>}
      </Card>

      {jobId && <div className="mb-5"><LiveRun agent="A2" job={job} events={events} title={`Diagnostic ${id}`} /></div>}

      <div className="grid gap-5 xl:grid-cols-12">
        <Card className="xl:col-span-5" title="Alerte A1 et preuves" sub={`${evidence.length} preuve(s) poussée(s) · ${on_demand.length} source(s) consultable(s) à la demande`}>
          <KV k="Détectée" v={ev.detected_at} />
          <ol className="relative mt-4 space-y-3 before:absolute before:bottom-1 before:left-[5px] before:top-1 before:w-px before:bg-line">
            {[...evidence].sort((a: any, b: any) => (a.ts < b.ts ? -1 : 1)).map((e: any) => (
              <li key={e.id} className="relative pl-5">
                <span className="absolute left-0 top-1.5 h-[11px] w-[11px] rounded-full border-2 border-card bg-muted" />
                <div className="flex items-center gap-2 text-[11px] text-muted"><span className="font-mono">{e.ts.slice(11, 16)}</span><span className={SRC_COLOR[e.source] ?? ""}>{e.source}</span><Chip>{e.id}</Chip></div>
                <div className="mt-0.5 break-words font-mono text-[12px]">{e.text}</div>
              </li>
            ))}
          </ol>
          {evidence.length === 0 && <Empty>Aucune preuve poussée par A1 : l'agent devra conclure « preuves insuffisantes » ou en chercher.</Empty>}
          {on_demand.length > 0 && <p className="mt-3 text-[12px] text-muted">À la demande (idée B02) : {on_demand.map((o: string) => <Chip key={o} className="mr-1">{o}</Chip>)}</p>}
        </Card>
        <Card className="xl:col-span-7" title="Dernier diagnostic publié" sub={row.diagnosis ? `${row.diagnosis.status} · ${row.diagnosis.model}` : "Pas encore diagnostiqué"}>
          {report_md ? <Markdown md={report_md} /> : <Empty>Lancez le diagnostic ci-dessus.</Empty>}
        </Card>
        {causal_graph_svg && (
          <Card className="xl:col-span-12" title="Graphe causal candidat (idée B01)" sub="Changement → cause → symptôme ; la branche la plus forte est en gras">
            <div className="svg-box overflow-auto" dangerouslySetInnerHTML={{ __html: causal_graph_svg }} />
          </Card>
        )}
        <Card className="xl:col-span-12" title="Fenêtre de logs" sub={`${log_window.length} dernières lignes (sur ${row.log_lines})`}>
          <pre className="scroll-thin max-h-80 overflow-auto rounded-lg border border-line bg-soft p-3 font-mono text-[11.5px] leading-relaxed">
            {log_window.map((l: any, i: number) => {
              const msg = l.message ?? l.raw ?? JSON.stringify(l);
              const bad = /ERROR|Exception|Killed|Traceback/.test(msg);
              return <div key={i} className={bad ? "text-bad" : /WARN/.test(msg) ? "text-warn" : ""}>{l.id ? <span className="text-muted">{l.id} </span> : null}{msg}</div>;
            })}
          </pre>
        </Card>
      </div>
    </>
  );
}
