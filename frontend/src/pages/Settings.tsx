import { RotateCcw, Save } from "lucide-react";
import { useState } from "react";
import { Card, Dot, PageHeader } from "../components/ui";
import { AGENTS, agentUrl, resetAgentUrl, setAgentUrl, urlSource, useAgentsHealth } from "../lib/api";
import { orchUrl, setOrchUrl } from "../lib/orchestrator";
import { ROLES, usePrefs, type Role } from "../lib/prefs";

/** Adresse de l'orchestrateur LangGraph (le jeton se saisit sur la page Remédiation, pour cet onglet seulement). */
function OrchUrl() {
  const [url, setUrl] = useState(orchUrl());
  return (
    <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-line pt-3">
      <span className="w-56 text-[13px]"><b className="font-mono">ORCH</b> · Orchestrateur LangGraph</span>
      <input className="input min-w-[240px] flex-1 font-mono" value={url} onChange={(e) => setUrl(e.target.value)} />
      <button className="btn-ghost" onClick={() => { if (!setOrchUrl(url)) alert("Adresse refusée : boucle locale ou hôte de cette page seulement (le jeton opérateur y est envoyé)."); }}><Save className="h-3.5 w-3.5" /></button>
      <button className="btn-ghost" title="valeur par défaut" onClick={() => { setOrchUrl(""); setUrl(orchUrl()); }}><RotateCcw className="h-3.5 w-3.5" /></button>
    </div>
  );
}

export default function Settings() {
  const health = useAgentsHealth();
  const { dark, toggleDark, role, setRole, accent, nextAccent } = usePrefs();
  const [urls, setUrls] = useState<Record<string, string>>(() => Object.fromEntries(AGENTS.map((a) => [a.id, agentUrl(a.id)])));
  return (
    <>
      <PageHeader title="Paramètres" sub="Adresses des agents (enregistrées dans ce navigateur) et préférences d'affichage." />
      <div className="grid gap-5 xl:grid-cols-12">
        <Card className="xl:col-span-8" title="Adresses des agents" sub="Par défaut : ports 8600 (A6) / 8601 (A2) de la machine qui sert la page. Si un agent connaît l'adresse de l'autre (son .env), la console la découvre toute seule. Ce champ force une adresse.">
          <div className="space-y-3">
            {AGENTS.map((a) => (
              <div key={a.id} className="flex flex-wrap items-center gap-2">
                <span className="w-56 text-[13px]"><b className="font-mono">{a.id}</b> · {a.name}</span>
                <input className="input min-w-[240px] flex-1 font-mono" placeholder={a.live ? "" : "pas encore livré"} value={urls[a.id] ?? ""}
                  onChange={(e) => setUrls({ ...urls, [a.id]: e.target.value })} />
                <button className="btn-ghost" onClick={() => setAgentUrl(a.id, urls[a.id] ?? "")}><Save className="h-3.5 w-3.5" /></button>
                <button className="btn-ghost" title="valeur par défaut" onClick={() => { resetAgentUrl(a.id); setUrls({ ...urls, [a.id]: agentUrl(a.id) }); }}><RotateCcw className="h-3.5 w-3.5" /></button>
                <span className="w-20 text-[11px] text-muted">{urlSource(a.id)}</span>
                <span className="flex w-24 items-center gap-1.5 text-[12px] text-muted"><Dot t={health[a.id]?.online ? "ok" : health[a.id]?.url ? "bad" : "neutral"} />{health[a.id]?.online ? "en ligne" : health[a.id]?.url ? "hors ligne" : "—"}</span>
              </div>
            ))}
          </div>
          <OrchUrl />
          <p className="mt-4 text-[12px] text-muted">Ces adresses servent au NAVIGATEUR. La liaison entre agents (A2 ⇄ A6) se règle dans « Collaboration » : elle est enregistrée dans le .env de chaque agent.</p>
        </Card>
        <Card className="xl:col-span-4" title="Affichage">
          <div className="space-y-4 text-[13px]">
            <div className="flex items-center justify-between">Thème<button className="btn-ghost" onClick={toggleDark}>{dark ? "Nuit" : "Jour"}</button></div>
            <div className="flex items-center justify-between">Couleur d'accent<button className="btn-ghost" onClick={nextAccent}><span className="h-3 w-3 rounded-full bg-accent" />{accent}</button></div>
            <div className="flex items-center justify-between">Vue par rôle
              <select className="input w-auto" value={role} onChange={(e) => setRole(e.target.value as Role)}>{ROLES.map((r) => <option key={r}>{r}</option>)}</select>
            </div>
            <p className="text-[12px] text-muted">La vue « Direction » demande aux agents des rapports sans jargon (audience product) ; « Data/ML » cible un ML engineer.</p>
          </div>
        </Card>
      </div>
    </>
  );
}
