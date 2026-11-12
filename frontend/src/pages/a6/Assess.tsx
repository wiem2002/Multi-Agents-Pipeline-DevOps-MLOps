import { Play } from "lucide-react";
import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { LiveRun } from "../../components/AgentRun";
import BrainSelect from "../../components/BrainSelect";
import { Card, ErrorBox, PageHeader } from "../../components/ui";
import { api, useApi, useJob } from "../../lib/api";
import { AUDIENCE, usePrefs } from "../../lib/prefs";

export default function Assess() {
  const [params, setParams] = useSearchParams();
  const { brain, setBrain, role } = usePrefs();
  const [task, setTask] = useState(params.get("q") ?? "Peut-on déployer churn-xgb v15 sur prediction-api cet après-midi ?");
  const [adapter, setAdapter] = useState<string>("");
  const [err, setErr] = useState<string | null>(null);
  const presets = useApi<any[]>("A6", "/api/presets");
  const jobId = params.get("job");
  const { job, events } = useJob("A6", jobId);
  const running = job && (job.status === "running" || job.status === "queued");

  const run = async () => {
    setErr(null);
    try {
      const j = await api("A6", "/api/assess", { json: { task, brain, adapter: adapter || undefined, audience: AUDIENCE[role] } });
      setParams({ job: j.id });
    } catch (e: any) { setErr(e.message); }
  };

  return (
    <>
      <PageHeader title="Évaluation de fiabilité · A6" sub="Question libre → l'agent choisit ses outils (prévision, budget, drift, cascade, fraîcheur, reprise, RAG), conclut, et le validateur applique les planchers de politique." />
      <Card className="mb-5">
        <div className="mb-3 flex flex-wrap gap-2">
          {(presets.data ?? []).map((p) => (
            <button key={p.label} onClick={() => setTask(p.task)} className="rounded-full border border-line px-3 py-1 text-[12px] hover:border-accent hover:text-accent">{p.label}</button>
          ))}
        </div>
        <textarea className="input min-h-[84px] text-[14px]" value={task} onChange={(e) => setTask(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) run(); }} />
        <div className="mt-3 flex flex-wrap items-center gap-3">
          <BrainSelect agent="A6" value={brain} onChange={setBrain} adapter={adapter} onAdapter={setAdapter} />
          <span className="text-[12px] text-muted">Vue {role}{AUDIENCE[role] === "product" ? " : réponse sans jargon" : ""}</span>
          <button className="btn-primary ml-auto" onClick={run} disabled={running || task.trim().length < 5}><Play className="h-4 w-4" />{running ? "En cours…" : "Lancer l'agent A6"}</button>
        </div>
        {err && <div className="mt-3"><ErrorBox>{err}</ErrorBox></div>}
      </Card>
      {jobId && <LiveRun agent="A6" job={job} events={events} title={job?.label ?? "Épisode A6"} />}
    </>
  );
}
