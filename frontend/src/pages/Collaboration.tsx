import { ArrowLeftRight, ArrowRight, Send } from "lucide-react";
import { useState } from "react";
import { AgentTag, Card, Chip, Dot, Empty, ErrorBox, Offline, PageHeader, Pill, Spinner } from "../components/ui";
import { agentUrl, api, useApi, type AgentId } from "../lib/api";

const SERVICES = ["prediction-api", "fraud-api", "ranking-api", "reco-batch", "web-checkout", "feature-store"];

/** La liaison À DISTANCE entre les deux agents : chacun connaît l'URL de l'autre (A6_URL chez A2, A2_URL chez A6). */
export default function Collaboration() {
  const l2 = useApi("A2", "/api/link", { interval: 5000 });
  const l6 = useApi("A6", "/api/link", { interval: 5000 });
  return (
    <>
      <PageHeader title="Collaboration A2 ⇄ A6" sub="Deux agents, deux ordinateurs : A2 interroge A6 (drift, latence, budget…) pendant ses diagnostics et lui transmet les incidents ; A6 interroge A2 (incidents ouverts d'un service). Tout passe par HTTP." />
      <FlowDiagram l2={l2.data} l6={l6.data} />
      <div className="mt-5 grid gap-5 xl:grid-cols-2">
        <LinkCard me="A2" peer="A6" link={l2} />
        <LinkCard me="A6" peer="A2" link={l6} />
      </div>
      <div className="mt-5 grid gap-5 xl:grid-cols-2">
        <Probe from="A2" />
        <Probe from="A6" />
      </div>
    </>
  );
}

function FlowDiagram({ l2, l6 }: { l2: any; l6: any }) {
  const up26 = l2?.peer?.reachable, up62 = l6?.peer?.reachable;
  const box = (id: string, name: string, ok?: boolean, ip?: string) => (
    <div className="flex-1 rounded-xl border border-line bg-soft/50 p-4 text-center">
      <div className="mb-1 flex items-center justify-center gap-2"><AgentTag id={id} /><Dot t={ok === undefined ? "neutral" : ok ? "ok" : "bad"} pulse={ok} /></div>
      <div className="text-[14px] font-semibold">{name}</div>
      <div className="mt-1 font-mono text-[11px] text-muted">{ip ?? "…"}</div>
    </div>
  );
  return (
    <Card>
      <div className="flex flex-col items-stretch gap-4 md:flex-row md:items-center">
        {box("A2", "Diagnosis & RCA · ordinateur de Wissal", !!l2, l2 ? `${l2.self.lan_ip}:${l2.self.port ?? 8601}` : undefined)}
        <div className="flex flex-col items-center gap-2 px-2 text-[12px]">
          <span className={up26 ? "text-ok" : "text-muted"}>ask_reliability_agent · /request · /incidents <ArrowRight className="inline h-3.5 w-3.5" /></span>
          <ArrowLeftRight className={up26 && up62 ? "h-6 w-6 text-accent" : "h-6 w-6 text-muted"} />
          <span className={up62 ? "text-ok" : "text-muted"}><ArrowRight className="inline h-3.5 w-3.5 rotate-180" /> service_status · /request</span>
        </div>
        {box("A6", "Reliability & Drift · ordinateur de Wissem", !!l6, l6 ? `${l6.self.lan_ip}:${l6.self.port ?? 8600}` : undefined)}
      </div>
      <p className="mt-4 text-[12px] text-muted">Flux principal de l'architecture : A1 → <b>A2</b> → A3 → A4 → Policy (HITL) → A5 ; en parallèle <b>A6</b> (fiabilité) et A7 (optimisation) enrichissent l'analyse. Chaque requête inter-agents est journalisée (Gouvernance & Audit).</p>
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
    try { link.setData(await api(me, "/api/link", { json: { url, persist: true } })); setUrl(""); } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  };
  return (
    <Card title={<span className="flex items-center gap-2">Vue de <AgentTag id={me} /> → <AgentTag id={peer} /></span>}
      sub={`Variable ${peer}_URL dans le .env de l'agent ${me} (enregistrée par ce formulaire)`}
      right={d && <Pill t={d.peer.reachable ? "ok" : d.peer.configured ? "bad" : "neutral"} mono={false}>{d.peer.reachable ? `joignable · ${d.peer.latency_ms} ms` : d.peer.configured ? "injoignable" : "non configuré"}</Pill>}>
      {link.error ? <Offline agent={me} error={link.error} onRetry={link.reload} /> : !d ? <Spinner /> : (
        <>
          <div className="mb-3 text-[13px]">Adresse actuelle de {peer} : <span className="font-mono">{d.peer.url ?? "—"}</span></div>
          <div className="flex gap-2">
            <input className="input font-mono" placeholder={`http://192.168.1.xx:${peer === "A6" ? 8600 : 8601}`} value={url} onChange={(e) => setUrl(e.target.value)} />
            <button className="btn-primary" onClick={save} disabled={busy || !url}>Enregistrer</button>
          </div>
          {err && <div className="mt-2"><ErrorBox>{err}</ErrorBox></div>}
          <p className="mt-2 text-[12px] text-muted">Cet agent est joignable par l'autre à : <span className="font-mono text-ink">http://{d.self.lan_ip}:{d.self.port ?? (me === "A6" ? 8600 : 8601)}</span> (page servie depuis {agentUrl(me)})</p>
          <h4 className="mb-2 mt-5 text-[13px] font-semibold">Journal des échanges ({d.messages.length})</h4>
          {d.messages.length === 0 ? <Empty>Aucun échange pour l'instant.</Empty> : (
            <div className="scroll-thin max-h-72 space-y-1.5 overflow-y-auto">
              {d.messages.map((m: any, i: number) => (
                <div key={i} className="flex items-center gap-2 rounded-md border border-line px-2.5 py-1.5 text-[12px]">
                  <span className="font-mono text-muted">{m.ts.slice(11)}</span>
                  <span className={m.direction === "in" ? "text-info" : "text-accent"}>{m.direction === "in" ? "reçu" : "envoyé"}</span>
                  <span className="font-mono">{m.src}→{m.dst}</span><Chip>{m.intent}</Chip><Pill status={m.status} />
                  <span className="truncate text-muted" title={m.detail}>{m.detail}</span>
                </div>
              ))}
            </div>
          )}
        </>
      )}
    </Card>
  );
}

function Probe({ from }: { from: AgentId }) {
  const [service, setService] = useState("prediction-api");
  const [check, setCheck] = useState(from === "A2" ? "drift" : "service_status");
  const [res, setRes] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const send = async () => {
    setErr(null); setRes(null);
    try {
      setRes(from === "A2"
        ? await api("A2", "/api/ask-a6", { json: { service, check } })
        : await api("A6", "/api/ask-a2", { json: { intent: check, payload: { service } } }));
    } catch (e: any) { setErr(e.message); }
  };
  const to = from === "A2" ? "A6" : "A2";
  return (
    <Card title={<span className="flex items-center gap-2">Tester <AgentTag id={from} /> → <AgentTag id={to} /></span>}
      sub={from === "A2" ? "Même chemin que l'outil ask_reliability_agent utilisé pendant un diagnostic" : "A6 demande à A2 l'état des incidents d'un service (avant un feu vert de déploiement)"}>
      <div className="flex flex-wrap gap-2">
        <select className="input w-auto font-mono" value={service} onChange={(e) => setService(e.target.value)}>{SERVICES.map((s) => <option key={s}>{s}</option>)}</select>
        <select className="input w-auto font-mono" value={check} onChange={(e) => setCheck(e.target.value)}>
          {(from === "A2" ? ["drift", "freshness", "latency", "error_budget", "recent_incidents", "recovery"] : ["service_status", "pending"]).map((c) => <option key={c}>{c}</option>)}
        </select>
        <button className="btn-primary" onClick={send}><Send className="h-4 w-4" />Envoyer</button>
      </div>
      {err && <div className="mt-3"><ErrorBox>{err}</ErrorBox></div>}
      {res && (
        <div className="mt-4">
          <div className="mb-2 flex flex-wrap items-center gap-2 text-[13px]"><Pill status={res.status ?? (res.error ? "error" : "OK")} />{res.headline ?? res.error}</div>
          <pre className="scroll-thin max-h-64 overflow-auto rounded-lg border border-line bg-soft p-3 font-mono text-[11px]">{JSON.stringify(res, null, 2)}</pre>
        </div>
      )}
    </Card>
  );
}
