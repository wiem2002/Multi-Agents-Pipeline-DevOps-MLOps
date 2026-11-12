import {
  Activity, Bell, Bot, ChevronDown, ChevronLeft, ClipboardCheck, Cpu, FileSearch, GitBranch, Gauge, History, Layers, LayoutDashboard,
  LogOut, Menu, Moon, Network, Palette, Plus, Search, Settings, ShieldCheck, Siren, Sun, Waypoints, Wrench, X, Zap,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { NavLink, useLocation, useNavigate } from "react-router-dom";
import { useAgentsHealth, useApi } from "../lib/api";
import { ROLES, usePrefs, type Role } from "../lib/prefs";
import { cx, Dot } from "./ui";

type Item = { to: string; label: string; icon: any; badge?: number | null; agent?: "A1" | "A2" | "A3" | "A5" | "A6" | "A7" };

function useCounts() {
  const ov1 = useApi("A1", "/api/overview", { interval: 15000 });
  const ov = useApi("A6", "/api/overview", { interval: 30000 });
  const rv = useApi("A2", "/api/review", { interval: 15000 });
  const inc = useApi<any[]>("A2", "/api/incidents", { interval: 30000 });
  const ov3 = useApi("A3", "/api/overview", { interval: 15000 });
  const ov7 = useApi("A7", "/api/overview", { interval: 15000 });
  return {
    a1Anomalies: ov1.data?.anomalies_count ?? null,
    critical: ov.data?.counts?.critical ?? null,
    services: ov.data?.services ?? [],
    pending: Array.isArray(rv.data?.pending) ? rv.data.pending.length : null,
    openIncidents: Array.isArray(inc.data) ? inc.data.filter((i) => i && i.review !== "validated").length : null,
    incidents: Array.isArray(inc.data) ? inc.data : [],
    pendingRows: Array.isArray(rv.data?.pending) ? rv.data.pending : [],
    a3Patches: ov3.data?.total_patches ?? null,
    proposalsCount: ov7.data?.pending_hitl ?? null,
  };
}

export default function Layout({ children }: { children: ReactNode }) {
  const [collapsed, setCollapsed] = useState(false);
  const [mobile, setMobile] = useState(false);
  const counts = useCounts();
  const health = useAgentsHealth();
  const loc = useLocation();
  useEffect(() => setMobile(false), [loc.pathname]);

  const sections: { title: string; items: Item[] }[] = [
    { title: "Overview", items: [
      { to: "/", label: "Tableau de bord", icon: LayoutDashboard },
      { to: "/agents", label: "Agents", icon: Bot },
      { to: "/collab", label: "Collaboration Multi-Agents", icon: Waypoints },
    ] },
    { title: "Observabilité · A1", items: [
      { to: "/a1/observability", label: "Métriques & OTel", icon: Activity, agent: "A1" },
      { to: "/a1/anomalies", label: "Anomalies & Alertes", icon: Siren, badge: counts.a1Anomalies, agent: "A1" },
      { to: "/a1/evaluation", label: "Évaluation", icon: ShieldCheck, agent: "A1" },
      { to: "/a1/sources", label: "Sources Brutes (8)", icon: Layers, agent: "A1" },
    ] },
    { title: "Fiabilité · A6", items: [
      { to: "/a6/services", label: "Services & SLO", icon: Gauge, badge: counts.critical, agent: "A6" },
      { to: "/a6/assess", label: "Évaluation", icon: ShieldCheck, agent: "A6" },
      { to: "/a6/cascade", label: "Cascade de panne", icon: Network, agent: "A6" },
      { to: "/a6/history", label: "Historique", icon: History, agent: "A6" },
    ] },
    { title: "Diagnostic · A2", items: [
      { to: "/a2/incidents", label: "Incidents", icon: Siren, badge: counts.openIncidents, agent: "A2" },
      { to: "/a2/review", label: "Revue humaine", icon: ClipboardCheck, badge: counts.pending, agent: "A2" },
    ] },
    { title: "Réparation de Code · A3", items: [
      { to: "/a3/repair", label: "Réparation & Sandbox", icon: Wrench, badge: counts.a3Patches, agent: "A3" },
    ] },
    { title: "Exécution & Reprise · A5", items: [
      { to: "/a5/remediation", label: "Remédiation orchestrée", icon: GitBranch, agent: "A5" },
    ] },
    { title: "CI/CD & FinOps · A7", items: [
      { to: "/a7/optimizer", label: "Analyseur & M1-M7", icon: Cpu, agent: "A7" },
      { to: "/a7/proposals", label: "Propositions & HITL", icon: Zap, badge: counts.proposalsCount, agent: "A7" },
      { to: "/a7/finops", label: "Modules FinOps", icon: Gauge, agent: "A7" },
    ] },
    { title: "Gouvernance", items: [
      { to: "/traces", label: "Traces & audit", icon: FileSearch },
      { to: "/settings", label: "Paramètres", icon: Settings },
    ] },
  ];

  return (
    <div className="flex h-full">
      {mobile && <div className="fixed inset-0 z-30 bg-black/50 lg:hidden" onClick={() => setMobile(false)} />}
      <aside className={cx(
        "fixed inset-y-0 left-0 z-40 flex flex-col border-r border-sideline bg-side text-sideink transition-all lg:static",
        collapsed ? "w-[72px]" : "w-[260px]", mobile ? "translate-x-0" : "-translate-x-full lg:translate-x-0",
      )}>
        <div className="flex h-16 items-center gap-3 px-4">
          <div className="grid h-9 w-9 shrink-0 place-items-center rounded-lg bg-accent text-white"><Zap className="h-5 w-5" /></div>
          {!collapsed && (
            <div className="leading-tight">
              <div className="text-[15px] font-bold text-white">AgentDeploy</div>
              <div className="text-[10px] font-semibold tracking-[0.18em] text-sidemuted">MLOPS · V2.0</div>
            </div>
          )}
          <button className="ml-auto lg:hidden" onClick={() => setMobile(false)}><X className="h-5 w-5" /></button>
        </div>
        <button onClick={() => setCollapsed((c) => !c)} title="Réduire"
          className="absolute -right-3 top-[78px] hidden h-6 w-6 place-items-center rounded-full border border-sideline bg-side text-sidemuted hover:text-white lg:grid">
          <ChevronLeft className={cx("h-3.5 w-3.5 transition", collapsed && "rotate-180")} />
        </button>
        <nav className="side-scroll flex-1 overflow-y-auto px-3 pb-4">
          {sections.map((s) => <NavSection key={s.title} title={s.title} items={s.items} collapsed={collapsed} health={health} />)}
        </nav>
        <div className="flex items-center gap-3 border-t border-sideline px-4 py-3">
          <div className="grid h-9 w-9 shrink-0 place-items-center rounded-full bg-accent/20 text-[12px] font-bold text-accent-hi">AD</div>
          {!collapsed && (
            <>
              <div className="min-w-0 flex-1 leading-tight">
                <div className="truncate text-[13px] font-semibold text-white">Équipe AgentDeploy</div>
                <div className="text-[11px] text-sidemuted">Esprit · 5DS5</div>
              </div>
              <LogOut className="h-4 w-4 text-sidemuted" />
            </>
          )}
        </div>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <Topbar onMenu={() => setMobile(true)} counts={counts} />
        <main className="scroll-thin flex-1 overflow-y-auto">
          <div className="mx-auto max-w-[1600px] px-4 py-6 sm:px-6 lg:px-7">{children}</div>
        </main>
      </div>
    </div>
  );
}

function NavSection({ title, items, collapsed, health }: { title: string; items: Item[]; collapsed: boolean; health: any }) {
  const [open, setOpen] = useState(true);
  return (
    <div className="mt-4">
      {!collapsed && (
        <button onClick={() => setOpen((o) => !o)} className="mb-1 flex w-full items-center justify-between px-2 py-1 text-[10px] font-semibold uppercase tracking-[0.14em] text-sidemuted">
          {title}<ChevronDown className={cx("h-3.5 w-3.5 transition", !open && "-rotate-90")} />
        </button>
      )}
      {open && items.map((it) => (
        <NavLink key={it.to} to={it.to} end={it.to === "/"} title={it.label}
          className={({ isActive }) => cx(
            "group mb-0.5 flex items-center gap-3 rounded-lg px-3 py-2.5 text-[14px] font-medium transition",
            isActive ? "bg-accent/15 text-accent-hi" : "text-sideink/85 hover:bg-white/5 hover:text-white",
          )}>
          <it.icon className="h-[18px] w-[18px] shrink-0" strokeWidth={1.8} />
          {!collapsed && <span className="flex-1 truncate">{it.label}</span>}
          {!collapsed && it.agent && health[it.agent] && !health[it.agent].online && <span className="text-[10px] text-sidemuted">hors ligne</span>}
          {!collapsed && !!it.badge && <span className="grid h-5 min-w-5 place-items-center rounded-full bg-accent/20 px-1.5 text-[11px] font-semibold text-accent-hi">{it.badge}</span>}
        </NavLink>
      ))}
    </div>
  );
}

function Topbar({ onMenu, counts }: { onMenu: () => void; counts: ReturnType<typeof useCounts> }) {
  const { dark, toggleDark, nextAccent, role, setRole } = usePrefs();
  const nav = useNavigate();
  const [bell, setBell] = useState(false);
  const alerts = [
    ...counts.services.filter((s: any) => s.health === "critical").map((s: any) => ({ to: `/a6/services/${s.service}`, text: `${s.service} : risque ${s.risk_floor}`, t: "bad" })),
    ...counts.pendingRows.map((p: any) => ({ to: "/a2/review", text: `${p.incident_id} : diagnostic à valider`, t: "warn" })),
  ];
  return (
    <header className="sticky top-0 z-20 flex h-16 items-center gap-3 border-b border-line bg-bg/85 px-4 backdrop-blur sm:px-6">
      <button className="lg:hidden" onClick={onMenu}><Menu className="h-5 w-5" /></button>
      <SearchBox counts={counts} />
      <div className="ml-auto flex items-center gap-1.5">
        <select value={role} onChange={(e) => setRole(e.target.value as Role)} title="Vue par rôle (adapte les réponses des agents)"
          className="hidden rounded-lg border border-line bg-card px-2 py-1.5 text-[12px] font-medium md:block">
          {ROLES.map((r) => <option key={r} value={r}>Vue : {r}</option>)}
        </select>
        <button className="btn-primary ml-1" onClick={() => nav("/a6/assess")}><Plus className="h-4 w-4" /><span className="hidden sm:inline">Nouvelle analyse</span></button>
        <div className="mx-2 hidden h-6 w-px bg-line sm:block" />
        <IconBtn title={dark ? "Mode jour" : "Mode nuit"} onClick={toggleDark}>{dark ? <Sun className="h-[18px] w-[18px]" /> : <Moon className="h-[18px] w-[18px]" />}</IconBtn>
        <IconBtn title="Couleur d'accent" onClick={nextAccent}><Palette className="h-[18px] w-[18px]" /></IconBtn>
        <div className="relative">
          <IconBtn title="Alertes" onClick={() => setBell((b) => !b)}>
            <Bell className="h-[18px] w-[18px]" />
            {alerts.length > 0 && <span className="absolute right-1.5 top-1.5 h-2 w-2 rounded-full bg-bad" />}
          </IconBtn>
          {bell && (
            <div className="card absolute right-0 top-11 w-80 p-2 shadow-xl" onMouseLeave={() => setBell(false)}>
              <div className="px-2 py-1.5 text-[12px] font-semibold text-muted">Alertes ({alerts.length})</div>
              {alerts.length === 0 && <div className="px-2 py-3 text-[13px] text-muted">Rien à signaler.</div>}
              {alerts.slice(0, 8).map((a, i) => (
                <button key={i} onClick={() => { setBell(false); nav(a.to); }} className="flex w-full items-center gap-2 rounded-md px-2 py-2 text-left text-[13px] hover:bg-soft">
                  <Dot t={a.t as any} /><span className="truncate">{a.text}</span>
                </button>
              ))}
            </div>
          )}
        </div>
        <div className="ml-1 grid h-9 w-9 place-items-center rounded-full bg-accent/15 text-[12px] font-bold text-accent" title={`Vue ${role}`}>{role.slice(0, 2).toUpperCase()}</div>
      </div>
    </header>
  );
}

function IconBtn({ children, ...p }: any) {
  return <button {...p} className="relative grid h-9 w-9 place-items-center rounded-lg text-muted hover:bg-soft hover:text-ink">{children}</button>;
}

const PAGES = [
  { to: "/", label: "Tableau de bord" }, { to: "/agents", label: "Agents" }, { to: "/collab", label: "Collaboration A2 ⇄ A6" },
  { to: "/a6/services", label: "Services & SLO" }, { to: "/a6/assess", label: "Évaluation A6" }, { to: "/a6/cascade", label: "Cascade de panne" },
  { to: "/a6/history", label: "Historique A6" }, { to: "/a2/incidents", label: "Incidents A2" }, { to: "/a2/review", label: "Revue humaine" },
  { to: "/traces", label: "Traces & audit" }, { to: "/settings", label: "Paramètres" },
];

function SearchBox({ counts }: { counts: ReturnType<typeof useCounts> }) {
  const [q, setQ] = useState("");
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLInputElement>(null);
  const nav = useNavigate();
  useEffect(() => {
    const h = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") { e.preventDefault(); ref.current?.focus(); setOpen(true); }
    };
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, []);
  const results = useMemo(() => {
    const s = q.trim().toLowerCase();
    const all = [
      ...PAGES.map((p) => ({ ...p, kind: "page" })),
      ...counts.services.map((x: any) => ({ to: `/a6/services/${x.service}`, label: x.service, kind: "service A6" })),
      ...counts.incidents.map((x: any) => ({ to: `/a2/incidents/${x.id}`, label: `${x.id} · ${x.service}`, kind: "incident A2" })),
    ];
    return (s ? all.filter((r) => r.label.toLowerCase().includes(s)) : all.slice(0, 8)).slice(0, 10);
  }, [q, counts.services, counts.incidents]);
  const go = (to: string) => { setOpen(false); setQ(""); ref.current?.blur(); nav(to); };
  return (
    <div className="relative w-full max-w-[290px]">
      <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-muted" />
      <input ref={ref} value={q} onChange={(e) => { setQ(e.target.value); setOpen(true); }} onFocus={() => setOpen(true)}
        onBlur={() => setTimeout(() => setOpen(false), 150)}
        onKeyDown={(e) => { if (e.key === "Enter" && results[0]) go(results[0].to); if (e.key === "Escape") ref.current?.blur(); }}
        placeholder="Rechercher…" className="w-full rounded-lg border border-line bg-card py-2 pl-9 pr-12 text-[13px] outline-none focus:border-accent" />
      <kbd className="absolute right-2 top-2 rounded border border-line bg-soft px-1.5 text-[10px] text-muted">⌘K</kbd>
      {open && results.length > 0 && (
        <div className="card absolute left-0 top-11 z-30 w-[360px] p-1.5 shadow-xl">
          {results.map((r) => (
            <button key={r.to + r.label} onMouseDown={() => go(r.to)} className="flex w-full items-center justify-between gap-3 rounded-md px-2.5 py-2 text-left text-[13px] hover:bg-soft">
              <span className="truncate">{r.label}</span><span className="shrink-0 text-[11px] text-muted">{r.kind}</span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

export const ICONS = { Activity, Cpu, GitBranch };
