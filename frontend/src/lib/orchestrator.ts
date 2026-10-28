import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError } from "./api";

/** Client de l'orchestrateur LangGraph (port 8605, D-043/D-045).
 *  Toute route /api/* exige le jeton opérateur (en-tête X-AgentDeploy-Token). Le jeton est gardé en
 *  sessionStorage (effacé à la fermeture de l'onglet), jamais dans l'URL ni dans localStorage. */
const URL_KEY = "agentdeploy.orch.url";
const TOKEN_KEY = "agentdeploy.orch.token";
const TOKEN_HEADER = "X-AgentDeploy-Token";

/** Le jeton part avec chaque requête : l'adresse doit être la boucle locale ou l'hôte qui sert cette page. */
export function isAllowedOrchUrl(url: string): boolean {
  try {
    const u = new URL(url);
    const hosts = ["127.0.0.1", "localhost", "[::1]", location.hostname].filter(Boolean);
    return (u.protocol === "http:" || u.protocol === "https:") && hosts.includes(u.hostname)
      && (u.pathname === "/" || u.pathname === "") && !u.search && !u.username;
  } catch { return false; }
}

export function orchUrl(): string {
  try {
    const saved = localStorage.getItem(URL_KEY);
    if (saved && isAllowedOrchUrl(saved)) return saved.replace(/\/$/, "");
  } catch { /* navigation privée */ }
  const env = (import.meta as any).env || {};
  if (env.VITE_ORCH_URL && isAllowedOrchUrl(String(env.VITE_ORCH_URL))) return String(env.VITE_ORCH_URL).replace(/\/$/, "");
  return `http://${location.hostname || "127.0.0.1"}:8605`;
}

/** Enregistre l'adresse (vide = défaut) ; renvoie false si elle est refusée. */
export function setOrchUrl(url: string): boolean {
  const v = url.trim().replace(/\/$/, "");
  if (v && !isAllowedOrchUrl(v)) return false;
  try { v ? localStorage.setItem(URL_KEY, v) : localStorage.removeItem(URL_KEY); } catch { /* */ }
  window.dispatchEvent(new Event("agentdeploy:orch"));
  return true;
}

export function orchToken(): string {
  try { return sessionStorage.getItem(TOKEN_KEY) || ""; } catch { return ""; }
}

export function setOrchToken(token: string) {
  try { token ? sessionStorage.setItem(TOKEN_KEY, token.trim()) : sessionStorage.removeItem(TOKEN_KEY); } catch { /* */ }
  window.dispatchEvent(new Event("agentdeploy:orch"));
}

export async function orch<T = any>(path: string, init?: RequestInit & { json?: any; timeout?: number }): Promise<T> {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), init?.timeout ?? 30000);
  const base = orchUrl();
  try {
    const headers: Record<string, string> = { [TOKEN_HEADER]: orchToken(), ...((init?.headers as Record<string, string>) || {}) };
    if (init?.json !== undefined) headers["Content-Type"] = "application/json";
    const r = await fetch(base + path, {
      ...init,
      signal: ctrl.signal,
      headers,
      body: init?.json !== undefined ? JSON.stringify(init.json) : init?.body,
      method: init?.method ?? (init?.json !== undefined || init?.body ? "POST" : "GET"),
    });
    if (!r.ok) {
      let msg = `${r.status}`;
      try { const b = await r.json(); msg = typeof b.detail === "string" ? b.detail : JSON.stringify(b.detail ?? b); } catch { /* */ }
      if (r.status === 401) msg = "jeton opérateur absent ou invalide (voir ci-dessus)";
      throw new ApiError(msg, r.status);
    }
    return (await r.json()) as T;
  } catch (e: any) {
    if (e instanceof ApiError) throw e;
    throw new ApiError(`orchestrateur injoignable (${base})`, 0, true);
  } finally {
    clearTimeout(timer);
  }
}

/** Envoie une archive zip brute (Content-Type application/zip, nom dans X-Filename). */
export function uploadZip(file: File) {
  return orch("/api/sources/zip", {
    method: "POST", body: file, timeout: 120000,
    headers: { "Content-Type": "application/zip", "X-Filename": file.name.slice(0, 200) },
  });
}

/** GET avec rechargement périodique ; rechargé quand l'URL ou le jeton changent. */
export function useOrch<T = any>(path: string | null, interval?: number) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [tick, setTick] = useState(0);
  const alive = useRef(true);
  const reload = useCallback(() => setTick((t) => t + 1), []);
  useEffect(() => {
    const h = () => reload();
    window.addEventListener("agentdeploy:orch", h);
    return () => window.removeEventListener("agentdeploy:orch", h);
  }, [reload]);
  useEffect(() => {
    alive.current = true;
    if (!path) return;
    let timer: any;
    const run = async () => {
      try { const d = await orch<T>(path); if (alive.current) { setData(d); setError(null); } }
      catch (e: any) { if (alive.current) setError(e); }
      if (interval && alive.current) timer = setTimeout(run, interval);
    };
    run();
    return () => { alive.current = false; clearTimeout(timer); };
  }, [path, tick, interval]);
  return { data, error, reload, setData };
}
