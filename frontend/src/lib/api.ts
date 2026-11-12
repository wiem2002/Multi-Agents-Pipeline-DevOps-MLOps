import { useCallback, useEffect, useRef, useState } from "react";

/** Registre des agents de l'architecture AgentDeploy v2.0. Un agent devient « en ligne » dès qu'une URL
 *  est renseignée (Paramètres ou .env) et que son API répond sur /health. A2 et A6 sont livrés ; les autres
 *  membres de l'équipe n'ont qu'à exposer /health (+ /request) pour apparaître ici. */
export type AgentId = "A1" | "A2" | "A3" | "A4" | "A5" | "A6" | "A7";

export const AGENTS: { id: AgentId; name: string; role: string; port?: number; color: string; live?: boolean }[] = [
  { id: "A1", name: "Observability & Detection", role: "Collecte · normalisation · détection d'anomalies", port: 8603, color: "#2563eb", live: true },
  { id: "A2", name: "Diagnosis & RCA", role: "Corrélation · RAG · causes probables", port: 8601, color: "#0d9488", live: true },
  { id: "A3", name: "Code Repair", role: "Patches · YAML · dépendances · tests", port: 8606, color: "#7c3aed", live: true },
  { id: "A4", name: "Action Planning & Risk", role: "Plan d'action · scoring · rollback plan", color: "#ea580c" },
  { id: "A5", name: "Execution & Recovery", role: "Canary · rollback · vérification", port: 8604, color: "#2563eb", live: true },
  { id: "A6", name: "Reliability & Drift", role: "Drift · prédiction · SLO · résilience", port: 8600, color: "#16a34a", live: true },
  { id: "A7", name: "CI/CD Efficiency & FinOps", role: "Performance · coût · optimisation", port: 8602, color: "#f97316", live: true },
];

const KEY = "agentdeploy.urls";
const env = (import.meta as any).env || {};

function defaultUrl(id: AgentId): string {
  const fromEnv = env[`VITE_${id}_URL`];
  if (fromEnv) return fromEnv;
  const a = AGENTS.find((x) => x.id === id);
  if (!a?.port) return "";
  const host = location.hostname || "127.0.0.1";
  const proto = location.protocol === "https:" ? "https:" : "http:";
  return `${proto}//${host}:${a.port}`;
}

function readSaved(): Partial<Record<AgentId, string>> {
  try { return JSON.parse(localStorage.getItem(KEY) || "{}"); } catch { return {}; }
}

/** Adresses apprises auprès des agents eux-mêmes : A6 connaît A2 (A2_URL) et A2 connaît A6 (A6_URL).
 *  → la console servie par A6 chez Wissem trouve toute seule l'agent A2 chez Wissal (et inversement). */
const discovered: Partial<Record<AgentId, string>> = {};

function normalize(url: string): string {
  try {
    const u = new URL(url);
    const loop = ["127.0.0.1", "localhost", "0.0.0.0"];
    // « 127.0.0.1 » vu par l'agent = sa propre machine ; si la page est ouverte depuis une autre machine, on prend son hôte
    if (loop.includes(u.hostname) && !loop.includes(location.hostname) && location.hostname) u.hostname = location.hostname;
    return u.toString().replace(/\/$/, "");
  } catch { return url; }
}

export function agentUrl(id: AgentId): string {
  const saved = readSaved();
  return (saved[id] ?? discovered[id] ?? defaultUrl(id)).replace(/\/$/, "");
}

export function urlSource(id: AgentId): "paramètres" | "découverte" | "défaut" {
  if (readSaved()[id] !== undefined) return "paramètres";
  return discovered[id] ? "découverte" : "défaut";
}

export async function discoverPeers() {
  let changed = false;
  const pairs: [AgentId, AgentId][] = [
    ["A6", "A2"], ["A2", "A6"], ["A2", "A7"], ["A6", "A7"], ["A7", "A2"], ["A7", "A6"],
    ["A1", "A6"], ["A1", "A7"], ["A6", "A1"], ["A7", "A1"], ["A2", "A1"],
    ["A3", "A2"], ["A2", "A3"], ["A3", "A7"], ["A7", "A3"], ["A3", "A5"]
  ];
  for (const [me, peer] of pairs) {
    if (readSaved()[peer] !== undefined) continue;
    try {
      const l = await api<any>(me, "/api/link", { timeout: 3000 });
      const peerInfo = l?.peers?.[peer] || (l?.peer?.agent === peer ? l.peer : null) || (l?.peer_a7?.agent === peer ? l.peer_a7 : null) || (l?.peer_a1?.agent === peer ? l.peer_a1 : null);
      const url = peerInfo?.reachable && peerInfo.url ? normalize(peerInfo.url) : null;
      if (url && url !== agentUrl(peer)) {
        try { await fetch(url + "/health", { signal: AbortSignal.timeout(2500) }); } catch { continue; }   // joignable depuis CE navigateur ?
        discovered[peer] = url;
        changed = true;
      }
    } catch { /* agent hors ligne : on garde l'adresse par défaut */ }
  }
  if (changed) window.dispatchEvent(new Event("agentdeploy:urls"));
}

export function setAgentUrl(id: AgentId, url: string) {
  const saved = readSaved();
  saved[id] = url.trim().replace(/\/$/, "");
  try { localStorage.setItem(KEY, JSON.stringify(saved)); } catch { /* navigation privée */ }
  window.dispatchEvent(new Event("agentdeploy:urls"));
}

export function resetAgentUrl(id: AgentId) {
  const saved = readSaved();
  delete saved[id];
  try { localStorage.setItem(KEY, JSON.stringify(saved)); } catch { /* */ }
  window.dispatchEvent(new Event("agentdeploy:urls"));
}

export class ApiError extends Error {
  constructor(message: string, public status = 0, public offline = false) { super(message); }
}

export async function api<T = any>(id: AgentId, path: string, init?: RequestInit & { json?: any; timeout?: number }): Promise<T> {
  const base = agentUrl(id);
  if (!base) throw new ApiError(`${id} non configuré`, 0, true);
  const ctrl = new AbortController();
  const defaultTimeout = 120000; // 120s pour les inférences LLM, analyses multi-agents et RAG
  const timer = setTimeout(() => ctrl.abort(), init?.timeout ?? defaultTimeout);
  try {
    const r = await fetch(base + path, {
      ...init,
      signal: ctrl.signal,
      headers: { "Content-Type": "application/json", ...(init?.headers || {}) },
      body: init?.json !== undefined ? JSON.stringify(init.json) : init?.body,
      method: init?.method ?? (init?.json !== undefined ? "POST" : "GET"),
    });
    if (!r.ok) {
      let msg = `${r.status}`;
      try { const b = await r.json(); msg = b.detail || b.error || msg; } catch { /* */ }
      throw new ApiError(String(msg), r.status);
    }
    return (await r.json()) as T;
  } catch (e: any) {
    if (e instanceof ApiError) throw e;
    if (e?.name === "AbortError") {
      throw new ApiError(`Délai d'attente dépassé (timeout) lors de l'appel à ${id} (${base}${path})`, 408, false);
    }
    throw new ApiError(`${id} injoignable (${base})`, 0, true);
  } finally {
    clearTimeout(timer);
  }
}

export function fileUrl(id: AgentId, path: string) {
  return agentUrl(id) + path;
}

/** Requête GET avec rechargement périodique optionnel. */
export function useApi<T = any>(id: AgentId, path: string | null, opts: { interval?: number } = {}) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [loading, setLoading] = useState(!!path);
  const [tick, setTick] = useState(0);
  const alive = useRef(true);

  const reload = useCallback(() => setTick((t) => t + 1), []);

  useEffect(() => {
    const h = () => reload();
    window.addEventListener("agentdeploy:urls", h);
    return () => window.removeEventListener("agentdeploy:urls", h);
  }, [reload]);

  useEffect(() => {
    alive.current = true;
    if (!path) { setLoading(false); return; }
    let timer: any;
    const run = async (first: boolean) => {
      if (first) setLoading(true);
      try {
        const d = await api<T>(id, path, { timeout: 30000 });
        if (alive.current) { setData(d); setError(null); }
      } catch (e: any) {
        if (alive.current) setError(e);
      } finally {
        if (alive.current) setLoading(false);
      }
      if (opts.interval && alive.current) timer = setTimeout(() => run(false), opts.interval);
    };
    run(true);
    return () => { alive.current = false; clearTimeout(timer); };
  }, [id, path, tick, opts.interval]);

  return { data, error, loading, reload, setData };
}

/** Santé de tous les agents configurés (rafraîchie toutes les 10 s). */
export function useAgentsHealth() {
  const [state, setState] = useState<Record<string, { online: boolean; url: string; latency?: number }>>({});
  const [tick, setTick] = useState(0);
  useEffect(() => {
    const h = () => setTick((t) => t + 1);
    window.addEventListener("agentdeploy:urls", h);
    return () => window.removeEventListener("agentdeploy:urls", h);
  }, []);
  useEffect(() => {
    let alive = true;
    let timer: any;
    const run = async () => {
      const out: Record<string, { online: boolean; url: string; latency?: number }> = {};
      await Promise.all(AGENTS.map(async (a) => {
        const url = agentUrl(a.id);
        if (!url) { out[a.id] = { online: false, url }; return; }
        const t0 = performance.now();
        try { await api(a.id, "/health", { timeout: 3000 }); out[a.id] = { online: true, url, latency: Math.round(performance.now() - t0) }; }
        catch { out[a.id] = { online: false, url }; }
      }));
      if (alive) setState(out);
      timer = setTimeout(run, 10000);
    };
    run();
    return () => { alive = false; clearTimeout(timer); };
  }, [tick]);
  return state;
}

/** Suit un job d'agent (trace en direct) jusqu'à sa fin. */
export function useJob(agent: AgentId, jobId: string | null) {
  const [job, setJob] = useState<any>(null);
  const [events, setEvents] = useState<any[]>([]);
  useEffect(() => {
    setEvents([]);
    setJob(null);
    if (!jobId) return;
    let alive = true;
    let since = 0;
    let timer: any;
    const poll = async () => {
      try {
        const j = await api(agent, `/api/jobs/${jobId}?since=${since}`);
        if (!alive) return;
        since += j.events.length;
        if (j.events.length) setEvents((prev) => [...prev, ...j.events]);
        setJob(j);
        if (j.status === "done" || j.status === "error") return;
      } catch (e) {
        if (!alive) return;
      }
      timer = setTimeout(poll, 600);
    };
    poll();
    return () => { alive = false; clearTimeout(timer); };
  }, [agent, jobId]);
  return { job, events };
}
