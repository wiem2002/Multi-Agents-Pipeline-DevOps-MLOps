import { Bot, Cpu } from "lucide-react";
import { Link } from "react-router-dom";
import { Card, Chip, Dot, PageHeader, Pill } from "../components/ui";
import { AGENTS, useAgentsHealth, useApi } from "../lib/api";

export default function Agents() {
  const health = useAgentsHealth();
  const c1 = useApi("A1", "/api/card");
  const c2 = useApi("A2", "/api/card");
  const c6 = useApi("A6", "/api/card");
  const c7 = useApi("A7", "/api/card");
  const cards: Record<string, any> = { A1: c1.data, A2: c2.data, A6: c6.data, A7: c7.data };
  return (
    <>
      <PageHeader title="Agents" sub="Architecture multi-agents AgentDeploy v2.0 : chaque BO est couvert par un agent spécialisé ; l'orchestrateur coordonne avec validation humaine si nécessaire." />
      <div className="grid gap-5 md:grid-cols-2 xl:grid-cols-4">
        {AGENTS.map((a) => {
          const h = health[a.id];
          const c = cards[a.id];
          return (
            <Card key={a.id} className={h?.online ? "" : "opacity-80"}>
              <div className="mb-3 flex items-start justify-between">
                <div className="grid h-10 w-10 place-items-center rounded-xl text-white" style={{ background: a.color }}><Bot className="h-5 w-5" /></div>
                <span className="flex items-center gap-1.5 text-[12px] text-muted"><Dot t={h?.online ? "ok" : h?.url ? "bad" : "neutral"} pulse={h?.online} />{h?.online ? `en ligne · ${h.latency} ms` : h?.url ? "hors ligne" : "non connecté"}</span>
              </div>
              <div className="text-[15px] font-bold"><span className="font-mono">{a.id}</span> — {a.name}</div>
              <div className="mt-1 text-[13px] text-muted">{a.role}</div>
              {c ? (
                <div className="mt-4 space-y-2 text-[12px]">
                  <div className="flex flex-wrap gap-1"><Pill t="info" mono={false}>{c.version}</Pill><Pill t="neutral" mono={false}>{c.owner}</Pill></div>
                  <div className="text-muted">{c.tools?.length} outils · intentions : {c.intents?.map((x: string) => <Chip key={x} className="mr-1">{x}</Chip>)}</div>
                  <div className="text-muted">Cerveaux : {c.brains?.brains?.filter((b: any) => b.available).map((b: any) => b.kind).join(" · ")}</div>
                  {c.peer && (
                    <div className="text-muted">Pair {c.peer.agent} : {c.peer.reachable ? <span className="text-ok">joignable</span> : c.peer.configured ? <span className="text-bad">injoignable</span> : "non configuré"}</div>
                  )}
                  {c.peers && (
                    <div className="text-muted">Pairs : {Object.entries(c.peers).map(([pname, pinfo]: [string, any]) => (
                      <span key={pname} className="mr-2 font-mono text-[11px]">{pname}: {pinfo.reachable ? <span className="text-ok">ok</span> : "off"}</span>
                    ))}</div>
                  )}
                </div>
              ) : !a.live ? (
                <p className="mt-4 text-[12px] text-muted">À brancher : exposer <span className="font-mono">GET /health</span> et <span className="font-mono">POST /request</span>, puis renseigner l'URL dans <Link className="text-accent" to="/settings">Paramètres</Link>.</p>
              ) : null}
            </Card>
          );
        })}
        <Card className="md:col-span-2 xl:col-span-1">
          <div className="mb-3 grid h-10 w-10 place-items-center rounded-xl bg-accent text-white"><Cpu className="h-5 w-5" /></div>
          <div className="text-[15px] font-bold">Orchestrateur central</div>
          <div className="mt-1 text-[13px] text-muted">État des incidents · routage · coordination. Version minimale aujourd'hui : le bus d'agents (agentkit/bus.py) + les routes /request de chaque agent.</div>
        </Card>
      </div>
    </>
  );
}
