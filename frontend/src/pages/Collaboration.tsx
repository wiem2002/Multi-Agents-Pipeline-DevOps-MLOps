import { ArrowDown, ArrowLeftRight, ArrowRight, Bot, Cpu, Network, RefreshCw, Send, Zap, Eye, AlertTriangle } from "lucide-react";
import { useState } from "react";
import { AgentTag, Badge, Card, Chip, Dot, Empty, ErrorBox, Offline, PageHeader, Pill, Spinner } from "../components/ui";
import { agentUrl, api, useApi, type AgentId } from "../lib/api";

const SERVICES = ["prediction-api", "fraud-api", "ranking-api", "reco-batch", "web-checkout", "feature-store"];

export default function Collaboration() {
  const l1 = useApi("A1", "/api/link", { interval: 5000 });
  const l2 = useApi("A2", "/api/link", { interval: 5000 });
  const l3 = useApi("A3", "/api/link", { interval: 5000 });
  const l6 = useApi("A6", "/api/link", { interval: 5000 });
  const l7 = useApi("A7", "/api/link", { interval: 5000 });

  return (
    <>
      <PageHeader
        title="Collaboration Multi-Agents (A1 ⇄ A6 ⇄ A2 ⇄ A3 ⇄ A7 ⇄ Orchestrateur)"
        sub="Architecture distribuée AgentDeploy v2.0 : A1 collecte les signaux et émet AnomalyEvent & EarlyWarning, A6 surveille les dérives et SLO, A2 diagnostique les pannes, A3 répare le code et valide en sandbox pytest, A7 optimise les pipelines et coûts FinOps, et l'Orchestrateur coordonne les flux avec contrat A2A."
      />

      <FlowDiagram l1={l1.data} l2={l2.data} l3={l3.data} l6={l6.data} l7={l7.data} />

      {/* Link Cards */}
      <div className="mt-5 grid gap-5 sm:grid-cols-2 lg:grid-cols-5">
        <LinkCardGeneric id="A1" title="Liaison A1 · Observability" link={l1} />
        <LinkCardGeneric id="A6" title="Liaison A6 · Reliability" link={l6} />
        <LinkCardGeneric id="A2" title="Liaison A2 · Diagnosis" link={l2} />
        <LinkCardGeneric id="A3" title="Liaison A3 · Code Repair" link={l3} />
        <LinkCardGeneric id="A7" title="Liaison A7 · FinOps" link={l7} />
      </div>

      {/* Interactive Probes */}
      <div className="mt-5 grid gap-5 xl:grid-cols-3">
        <ProbeA1ToA6 />
        <ProbeA1ToOrch />
        <Probe from="A2" toTarget="A6" />
      </div>
    </>
  );
}

function FlowDiagram({ l1, l2, l3, l6, l7 }: { l1: any; l2: any; l3: any; l6: any; l7: any }) {
  const box = (id: string, name: string, ok?: boolean, ip?: string, roleDesc?: string) => (
    <div className="flex-1 rounded-xl border border-line bg-card p-4 text-center transition hover:border-accent/40 shadow-sm">
      <div className="mb-1 flex items-center justify-center gap-2">
        <AgentTag id={id} />
        <Dot t={ok === undefined ? "neutral" : ok ? "ok" : "bad"} pulse={ok} />
      </div>
      <div className="text-[13px] font-bold text-ink">{name}</div>
      <div className="mt-1 font-mono text-[11px] text-muted">{ip ?? "860x"}</div>
      {roleDesc && <div className="mt-1 text-[10px] text-muted line-clamp-1">{roleDesc}</div>}
    </div>
  );

  return (
    <Card title="Topologie Multi-Agents & Protocoles A2A">
      {/* Top Orchestrateur */}
      <div className="mb-4 flex justify-center">
        <div className="w-full max-w-xl rounded-xl border border-accent/40 bg-accent/10 p-3 text-center shadow-md">
          <div className="flex items-center justify-center gap-2">
            <Cpu className="h-5 w-5 text-accent-hi" />
            <span className="font-bold text-[14px] text-ink">Orchestrateur Central (Bus Multi-Agents A2A)</span>
          </div>
          <div className="mt-1 text-[11px] text-muted">
            Gestion du workflow · Routage intelligent · Suivi des états · Mémoire de contexte · Coordination
          </div>
        </div>
      </div>

      {/* 5 agents grid */}
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
        {box("A1", "A1 · Observability & Detection", !!l1, l1 ? `${l1.self.lan_ip}:${l1.self.port ?? 8603}` : "127.0.0.1:8603", "OpenTelemetry · Règles & Seuils · Détection")}
        {box("A6", "A6 · Reliability & Drift", !!l6, l6 ? `${l6.self.lan_ip}:${l6.self.port ?? 8600}` : "127.0.0.1:8600", "Drift PSI · Prévision SLO · Error Budget")}
        {box("A2", "A2 · Diagnosis & RCA", !!l2, l2 ? `${l2.self.lan_ip}:${l2.self.port ?? 8601}` : "127.0.0.1:8601", "Corrélation · RAG · Diagnostic Causal")}
        {box("A3", "A3 · Code Repair", !!l3, l3 ? `${l3.self.lan_ip}:${l3.self.port ?? 8606}` : "127.0.0.1:8606", "Patchs YAML/Python · Sandbox Pytest · HITL")}
        {box("A7", "A7 · CI/CD Efficiency & FinOps", !!l7, l7 ? `${l7.self.lan_ip}:${l7.self.port ?? 8602}` : "127.0.0.1:8602", "Optimisation M1-M7 · FinOps · Carbone")}
      </div>

      {/* Interactions summary */}
      <div className="mt-4 rounded-lg border border-line/60 bg-soft/20 p-3 text-[12px] text-muted space-y-2">
        <div className="flex items-start gap-2">
          <span className="rounded bg-accent/20 px-1.5 py-0.5 font-mono text-[10px] font-bold text-accent">A1 ──► Orchestrateur</span>
          <span><b>AnomalyEvent (contexte enrichi) :</b> Alerte critique normalisée W3C TraceContext + diff git + RAG mémoire d'incidents.</span>
        </div>
        <div className="flex items-start gap-2">
          <span className="rounded bg-ok/20 px-1.5 py-0.5 font-mono text-[10px] font-bold text-ok">A1 ──► A6</span>
          <span><b>EarlyWarning (tendances, dérive) :</b> Dérive statistique PSI modérée, latence creep, saturation mémoire progressive.</span>
        </div>
        <div className="flex items-start gap-2">
          <span className="rounded bg-teal-500/20 px-1.5 py-0.5 font-mono text-[10px] font-bold text-teal-600">A2 ⇄ A6 & Orch</span>
          <span><b>DiagnosisReport & Causes Racines :</b> Corrélation RAG incidents passés + consultation dérive auprès d'A6.</span>
        </div>
        <div className="flex items-start gap-2">
          <span className="rounded bg-purple-500/20 px-1.5 py-0.5 font-mono text-[10px] font-bold text-purple-400">A2 ──► A3 ──► Orch</span>
          <span><b>Code Repair & PatchProposal :</b> A2 transmet les diagnostics ➔ A3 génère le patch minimal et le valide en sandbox avec pytest.</span>
        </div>
        <div className="flex items-start gap-2">
          <span className="rounded bg-orange-500/20 px-1.5 py-0.5 font-mono text-[10px] font-bold text-orange-600">A7 ⇄ Orchestrateur</span>
          <span><b>OptimizationProposal & Gate HITL :</b> Prédiction durée M1, arbitrage FinOps, redimensionnement runners et cache.</span>
        </div>
      </div>
    </Card>
  );
}

function LinkCardGeneric({ id, title, link }: { id: AgentId; title: string; link: any }) {
  const d = link.data;
  return (
    <Card
      title={<span className="flex items-center gap-2"><AgentTag id={id} /> {title}</span>}
      sub={d ? `Port ${d.self?.port} · ${d.self?.lan_ip}` : "En attente"}
    >
      {link.error ? <Offline agent={id} error={link.error} onRetry={link.reload} /> : !d ? <Spinner /> : (
        <div className="space-y-3 text-[12px]">
          <div className="space-y-1.5">
            {Object.entries(d.peers || {}).map(([pname, pinfo]: [string, any]) => (
              <div key={pname} className="flex items-center justify-between rounded-lg border border-line/60 bg-soft/30 px-2 py-1">
                <span className="font-semibold text-ink text-[11px]">Vers {pname.toUpperCase()}</span>
                <span className="flex items-center gap-1.5">
                  <Dot t={pinfo.reachable ? "ok" : pinfo.configured ? "bad" : "neutral"} />
                  <span className="font-mono text-[10px] text-muted">{pinfo.url ? pinfo.url.replace("http://", "") : "non configuré"}</span>
                </span>
              </div>
            ))}
          </div>

          <h4 className="mb-1 mt-3 text-[11px] font-semibold text-muted uppercase tracking-wider">Échanges ({d.messages?.length || 0})</h4>
          <div className="scroll-thin max-h-48 space-y-1.5 overflow-y-auto">
            {d.messages?.length === 0 ? <Empty>Aucun échange.</Empty> : d.messages?.slice(0, 12).map((m: any, i: number) => (
              <div key={i} className="rounded border border-line bg-card/60 p-1.5 text-[10px] space-y-0.5">
                <div className="flex items-center gap-1.5">
                  <span className="font-mono text-muted">{m.ts?.slice(11, 19)}</span>
                  <span className={m.direction === "in" ? "text-info font-bold" : "text-accent font-bold"}>
                    {m.direction === "in" ? "↓ in" : "↑ out"}
                  </span>
                  <span className="font-mono font-semibold truncate text-ink">{m.src} → {m.dst}</span>
                  <Chip className="text-[9px] py-0">{m.intent}</Chip>
                  <span className="ml-auto font-mono text-[9px] text-muted">{m.status}</span>
                </div>
                {m.detail && (
                  <div className="text-muted text-[10px] line-clamp-2 pl-1 border-l-2 border-line">
                    {m.detail}
                  </div>
                )}
              </div>
            ))}
          </div>
        </div>
      )}
    </Card>
  );
}

function ProbeA1ToA6() {
  const [metric, setMetric] = useState(0.18);
  const [res, setRes] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const send = async () => {
    setErr(null); setRes(null); setBusy(true);
    try {
      setRes(await api("A1", "/api/send-early-warning", {
        json: {
          service: "feature-store",
          trend_category: "drift_trend",
          risk_level: "HIGH",
          leading_indicator: `Tendance dérive PSI=${metric} détectée par A1`,
          observed_metric: metric,
          threshold_limit: 0.20,
          recommended_action: "Recalibration automatique des bornes de features (A6)."
        }
      }));
    } catch (e: any) { setErr(e.message); }
    finally { setBusy(false); }
  };

  return (
    <Card
      title={<span className="flex items-center gap-2"><AgentTag id="A1" /> ──► <AgentTag id="A6" /> (EarlyWarning)</span>}
      sub="A2A direct : Alerte précoce de dérive transmise à A6"
    >
      <div className="space-y-3">
        <div className="flex items-center gap-2">
          <label className="text-[12px] text-muted whitespace-nowrap">PSI dérivé :</label>
          <input
            type="number"
            step="0.02"
            min="0.05"
            max="0.40"
            className="input font-mono text-[12px] flex-1"
            value={metric}
            onChange={(e) => setMetric(parseFloat(e.target.value) || 0.18)}
          />
          <button className="btn-primary text-[12px]" onClick={send} disabled={busy}>
            {busy ? <RefreshCw className="h-3.5 w-3.5 animate-spin" /> : <Send className="h-3.5 w-3.5" />}
          </button>
        </div>
        {err && <ErrorBox>{err}</ErrorBox>}
        {res && (
          <pre className="scroll-thin max-h-36 overflow-y-auto rounded-lg border border-line bg-soft/40 p-2 font-mono text-[11px] text-ink">
            {JSON.stringify(res, null, 2)}
          </pre>
        )}
      </div>
    </Card>
  );
}

function ProbeA1ToOrch() {
  const [res, setRes] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const send = async () => {
    setErr(null); setRes(null); setBusy(true);
    try {
      setRes(await api("A1", "/api/send-anomaly-event", {
        json: {
          anomaly_id: "ANO-TEST-" + Math.floor(Math.random() * 1000),
          service: "prediction-api",
          rule: "RULE_LATENCY_P95",
          severity: "ERROR",
          message: "Alerte p95 > 0.45ms observée par A1 OpenTelemetry",
          observed_value: 0.46,
          threshold_value: 0.30,
        }
      }));
    } catch (e: any) { setErr(e.message); }
    finally { setBusy(false); }
  };

  return (
    <Card
      title={<span className="flex items-center gap-2"><AgentTag id="A1" /> ──► Orchestrateur (AnomalyEvent)</span>}
      sub="A2A direct : Notification d'anomalie critique enrichie"
    >
      <div className="space-y-3">
        <div className="flex justify-between items-center">
          <span className="text-[12px] text-muted">Émettre un AnomalyEvent critique</span>
          <button className="btn-primary text-[12px]" onClick={send} disabled={busy}>
            {busy ? <RefreshCw className="h-3.5 w-3.5 animate-spin" /> : <Send className="h-3.5 w-3.5" />}
            Tester A2A
          </button>
        </div>
        {err && <ErrorBox>{err}</ErrorBox>}
        {res && (
          <pre className="scroll-thin max-h-36 overflow-y-auto rounded-lg border border-line bg-soft/40 p-2 font-mono text-[11px] text-ink">
            {JSON.stringify(res, null, 2)}
          </pre>
        )}
      </div>
    </Card>
  );
}

function Probe({ from, toTarget }: { from: AgentId; toTarget: AgentId }) {
  const [service, setService] = useState("prediction-api");
  const [intent, setIntent] = useState("drift");
  const [res, setRes] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const send = async () => {
    setErr(null); setRes(null); setBusy(true);
    try {
      setRes(await api(from, "/api/ask-a6", { json: { service, check: intent } }));
    } catch (e: any) { setErr(e.message); }
    finally { setBusy(false); }
  };

  return (
    <Card
      title={<span className="flex items-center gap-2"><AgentTag id={from} /> ⇄ <AgentTag id={toTarget} /></span>}
      sub="Requête directe via le bus inter-agents"
    >
      <div className="space-y-3">
        <div className="flex flex-wrap gap-2">
          <select className="input flex-1 font-mono text-[12px]" value={service} onChange={(e) => setService(e.target.value)}>
            {SERVICES.map((s) => <option key={s}>{s}</option>)}
          </select>
          <select className="input flex-1 font-mono text-[12px]" value={intent} onChange={(e) => setIntent(e.target.value)}>
            {["drift", "latency", "error_budget", "freshness"].map((c) => <option key={c}>{c}</option>)}
          </select>
          <button className="btn-primary text-[12px]" onClick={send} disabled={busy}>
            {busy ? <RefreshCw className="h-3.5 w-3.5 animate-spin" /> : <Send className="h-3.5 w-3.5" />}
          </button>
        </div>
        {err && <ErrorBox>{err}</ErrorBox>}
        {res && (
          <pre className="scroll-thin max-h-36 overflow-y-auto rounded-lg border border-line bg-soft/40 p-2 font-mono text-[11px] text-ink">
            {JSON.stringify(res, null, 2)}
          </pre>
        )}
      </div>
    </Card>
  );
}
