import { ArrowDown, ArrowLeftRight, ArrowRight, Bot, Cpu, Network, RefreshCw, Send, Zap } from "lucide-react";
import { useState } from "react";
import { AgentTag, Badge, Card, Chip, Dot, Empty, ErrorBox, Offline, PageHeader, Pill, Spinner } from "../components/ui";
import { agentUrl, api, useApi, type AgentId } from "../lib/api";

const SERVICES = ["prediction-api", "fraud-api", "ranking-api", "reco-batch", "web-checkout", "feature-store"];

export default function Collaboration() {
  const l2 = useApi("A2", "/api/link", { interval: 5000 });
  const l6 = useApi("A6", "/api/link", { interval: 5000 });
  const l7 = useApi("A7", "/api/link", { interval: 5000 });

  return (
    <>
      <PageHeader
        title="Collaboration Multi-Agents (A2 ⇄ A6 ⇄ A7 ⇄ Orchestrateur)"
        sub="Architecture distribuée : A2 diagnostique les pannes, A6 surveille les dérives et SLO, A7 optimise les pipelines et coûts FinOps, et l'Orchestrateur coordonne les flux avec contrat A2A OptimizationProposal."
      />

      <FlowDiagram l2={l2.data} l6={l6.data} l7={l7.data} />

      {/* Link Cards */}
      <div className="mt-5 grid gap-5 xl:grid-cols-3">
        <LinkCard me="A2" peer="A6" link={l2} />
        <LinkCard me="A6" peer="A2" link={l6} />
        <LinkCardA7 link={l7} />
      </div>

      {/* Interactive Probes */}
      <div className="mt-5 grid gap-5 xl:grid-cols-3">
        <Probe from="A2" toTarget="A6" />
        <Probe from="A2" toTarget="A7" />
        <ProbeA7 />
      </div>
    </>
  );
}

function FlowDiagram({ l2, l6, l7 }: { l2: any; l6: any; l7: any }) {
  const up26 = l2?.peer?.reachable;
  const up62 = l6?.peer?.reachable;
  const up27 = l2?.peer_a7?.reachable;
  const up7 = !!l7;

  const box = (id: string, name: string, ok?: boolean, ip?: string) => (
    <div className="flex-1 rounded-xl border border-line bg-card p-4 text-center transition hover:border-line">
      <div className="mb-1 flex items-center justify-center gap-2">
        <AgentTag id={id} />
        <Dot t={ok === undefined ? "neutral" : ok ? "ok" : "bad"} pulse={ok} />
      </div>
      <div className="text-[13px] font-bold text-ink">{name}</div>
      <div className="mt-1 font-mono text-[11px] text-muted">{ip ?? "…"}</div>
    </div>
  );

  return (
    <Card title="Topologie Multi-Agents & Contrats A2A">
      {/* Top Orchestrateur */}
      <div className="mb-4 flex justify-center">
        <div className="w-full max-w-md rounded-xl border border-accent/40 bg-accent/10 p-3 text-center">
          <div className="flex items-center justify-center gap-2">
            <Cpu className="h-5 w-5 text-accent-hi" />
            <span className="font-bold text-[14px] text-ink">Orchestrateur Central (Bus d'Agents)</span>
          </div>
          <div className="mt-1 text-[11px] text-muted">
            Gestion du workflow · Routage intelligent · Contrats OptimizationProposal & DiagnosisReport
          </div>
        </div>
      </div>

      {/* Triangle of 3 agents */}
      <div className="grid gap-4 md:grid-cols-3">
        {box("A2", "A2 · Diagnosis & RCA", !!l2, l2 ? `${l2.self.lan_ip}:${l2.self.port ?? 8601}` : undefined)}
        {box("A6", "A6 · Reliability & Drift", !!l6, l6 ? `${l6.self.lan_ip}:${l6.self.port ?? 8600}` : undefined)}
        {box("A7", "A7 · CI/CD Efficiency & FinOps", up7, l7 ? `${l7.self.lan_ip}:${l7.self.port ?? 8602}` : undefined)}
      </div>

      {/* Interactions summary */}
      <div className="mt-4 rounded-lg border border-line/60 bg-soft/20 p-3 text-[12px] text-muted space-y-1.5">
        <div>
          <b className="text-ink">A2 ⇄ A6 : </b>
          <span className="font-mono text-accent">ask_reliability_agent</span> (drift de données, prévision latence, budget SLO).
        </div>
        <div>
          <b className="text-ink">A2 ⇄ A7 : </b>
          <span className="font-mono text-accent">ask_cicd_finops_agent</span> (analyse pipeline, ressource runner, conflits de build).
        </div>
        <div>
          <b className="text-ink">A7 ⇄ Orchestrateur : </b>
          <span className="font-mono text-accent">OptimizationProposal</span> (recommandations M1-M7 vice-versa, validation HITL).
        </div>
      </div>
    </Card>
  );
}

function LinkCard({ me, peer, link }: { me: AgentId; peer: AgentId; link: any }) {
  const [url, setUrl] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const d = link.data;

  const save = async () => {
    setBusy(true); setErr(null);
    try {
      link.setData(await api(me, "/api/link", { json: { url, persist: true } }));
      setUrl("");
    } catch (e: any) { setErr(e.message); }
    finally { setBusy(false); }
  };

  return (
    <Card
      title={<span className="flex items-center gap-2">Vue de <AgentTag id={me} /> → <AgentTag id={peer} /></span>}
      sub={`Variable ${peer}_URL dans le .env de l'agent ${me}`}
      right={d && <Pill t={d.peer?.reachable ? "ok" : d.peer?.configured ? "bad" : "neutral"} mono={false}>{d.peer?.reachable ? `joignable · ${d.peer?.latency_ms} ms` : d.peer?.configured ? "injoignable" : "non configuré"}</Pill>}
    >
      {link.error ? <Offline agent={me} error={link.error} onRetry={link.reload} /> : !d ? <Spinner /> : (
        <>
          <div className="mb-2 text-[12px]">Adresse actuelle de {peer} : <span className="font-mono text-ink">{d.peer?.url ?? "—"}</span></div>
          <div className="flex gap-2">
            <input className="input font-mono text-[12px]" placeholder="http://127.0.0.1:8600" value={url} onChange={(e) => setUrl(e.target.value)} />
            <button className="btn-primary text-[12px]" onClick={save} disabled={busy || !url}>Enregistrer</button>
          </div>
          {err && <div className="mt-2"><ErrorBox>{err}</ErrorBox></div>}
          <h4 className="mb-2 mt-4 text-[12px] font-semibold">Derniers échanges ({d.messages?.length || 0})</h4>
          <div className="scroll-thin max-h-48 space-y-1.5 overflow-y-auto">
            {d.messages?.slice(0, 10).map((m: any, i: number) => (
              <div key={i} className="flex items-center gap-2 rounded border border-line px-2 py-1 text-[11px]">
                <span className="font-mono text-muted">{m.ts?.slice(11)}</span>
                <span className={m.direction === "in" ? "text-info" : "text-accent"}>{m.direction === "in" ? "reçu" : "envoyé"}</span>
                <span className="font-mono">{m.src}→{m.dst}</span>
                <Chip>{m.intent}</Chip>
              </div>
            ))}
          </div>
        </>
      )}
    </Card>
  );
}

function LinkCardA7({ link }: { link: any }) {
  const d = link.data;
  return (
    <Card
      title={<span className="flex items-center gap-2">Vue de <AgentTag id="A7" /> (CI/CD FinOps)</span>}
      sub="Statut des liaisons réseau vers A2, A6 et l'Orchestrateur"
      right={d && <Badge t="ok">Port {d.self?.port || 8602}</Badge>}
    >
      {link.error ? <Offline agent="A7" error={link.error} onRetry={link.reload} /> : !d ? <Spinner /> : (
        <div className="space-y-3 text-[12px]">
          <div className="space-y-1.5">
            {Object.entries(d.peers || {}).map(([pname, pinfo]: [string, any]) => (
              <div key={pname} className="flex items-center justify-between rounded-lg border border-line/60 bg-soft/30 px-2.5 py-1.5">
                <span className="font-semibold text-ink">Vers {pname.toUpperCase()}</span>
                <span className="flex items-center gap-1.5">
                  <Dot t={pinfo.reachable ? "ok" : pinfo.configured ? "bad" : "neutral"} />
                  <span className="font-mono text-[11px] text-muted">{pinfo.url || "non configuré"}</span>
                </span>
              </div>
            ))}
          </div>

          <h4 className="mb-2 mt-4 text-[12px] font-semibold">Échanges A7 ({d.messages?.length || 0})</h4>
          <div className="scroll-thin max-h-48 space-y-1.5 overflow-y-auto">
            {d.messages?.length === 0 ? <Empty>Aucun échange.</Empty> : d.messages?.slice(0, 10).map((m: any, i: number) => (
              <div key={i} className="flex items-center gap-2 rounded border border-line px-2 py-1 text-[11px]">
                <span className="font-mono text-muted">{m.ts?.slice(11)}</span>
                <span className={m.direction === "in" ? "text-info" : "text-accent"}>{m.direction === "in" ? "reçu" : "envoyé"}</span>
                <span className="font-mono">{m.src}→{m.dst}</span>
                <Chip>{m.intent}</Chip>
              </div>
            ))}
          </div>
        </div>
      )}
    </Card>
  );
}

function Probe({ from, toTarget }: { from: AgentId; toTarget: AgentId }) {
  const [service, setService] = useState("prediction-api");
  const [intent, setIntent] = useState(toTarget === "A7" ? "service_status" : "drift");
  const [res, setRes] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const send = async () => {
    setErr(null); setRes(null); setBusy(true);
    try {
      if (toTarget === "A7") {
        setRes(await api(from, "/api/ask-a7", { json: { service, intent } }));
      } else {
        setRes(await api(from, "/api/ask-a6", { json: { service, check: intent } }));
      }
    } catch (e: any) { setErr(e.message); }
    finally { setBusy(false); }
  };

  return (
    <Card
      title={<span className="flex items-center gap-2">Tester <AgentTag id={from} /> → <AgentTag id={toTarget} /></span>}
      sub={`Requête directe via le bus inter-agents`}
    >
      <div className="space-y-3">
        <div className="flex flex-wrap gap-2">
          <select className="input flex-1 font-mono text-[12px]" value={service} onChange={(e) => setService(e.target.value)}>
            {SERVICES.map((s) => <option key={s}>{s}</option>)}
          </select>
          <select className="input flex-1 font-mono text-[12px]" value={intent} onChange={(e) => setIntent(e.target.value)}>
            {toTarget === "A7"
              ? ["service_status", "optimization_proposal", "predict_duration"].map((c) => <option key={c}>{c}</option>)
              : ["drift", "latency", "error_budget", "freshness"].map((c) => <option key={c}>{c}</option>)}
          </select>
          <button className="btn-primary text-[12px]" onClick={send} disabled={busy}>
            {busy ? <RefreshCw className="h-3.5 w-3.5 animate-spin" /> : <Send className="h-3.5 w-3.5" />}
          </button>
        </div>
        {err && <ErrorBox>{err}</ErrorBox>}
        {res && (
          <pre className="scroll-thin max-h-40 overflow-y-auto rounded-lg border border-line bg-soft/40 p-2 font-mono text-[11px] text-ink">
            {JSON.stringify(res, null, 2)}
          </pre>
        )}
      </div>
    </Card>
  );
}

function ProbeA7() {
  const [intent, setIntent] = useState("optimization_proposal");
  const [repo, setRepo] = useState("agentdeploy/core-service");
  const [res, setRes] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const send = async () => {
    setErr(null); setRes(null); setBusy(true);
    try {
      setRes(await api("A7", "/request", {
        json: { intent, payload: { repo, workflow: ".github/workflows/ci.yml" }, from: "ORCHESTRATOR" },
      }));
    } catch (e: any) { setErr(e.message); }
    finally { setBusy(false); }
  };

  return (
    <Card
      title={<span className="flex items-center gap-2">Tester Orchestrateur ⇄ <AgentTag id="A7" /></span>}
      sub="Échange de contrats OptimizationProposal"
    >
      <div className="space-y-3">
        <div className="flex flex-wrap gap-2">
          <input className="input flex-1 font-mono text-[12px]" value={repo} onChange={(e) => setRepo(e.target.value)} />
          <select className="input flex-1 font-mono text-[12px]" value={intent} onChange={(e) => setIntent(e.target.value)}>
            <option value="optimization_proposal">optimization_proposal</option>
            <option value="predict_duration">predict_duration (M1)</option>
            <option value="runner_autoscaling">runner_autoscaling (M7)</option>
          </select>
          <button className="btn-primary text-[12px]" onClick={send} disabled={busy}>
            {busy ? <RefreshCw className="h-3.5 w-3.5 animate-spin" /> : <Send className="h-3.5 w-3.5" />}
          </button>
        </div>
        {err && <ErrorBox>{err}</ErrorBox>}
        {res && (
          <pre className="scroll-thin max-h-40 overflow-y-auto rounded-lg border border-line bg-soft/40 p-2 font-mono text-[11px] text-ink">
            {JSON.stringify(res, null, 2)}
          </pre>
        )}
      </div>
    </Card>
  );
}
