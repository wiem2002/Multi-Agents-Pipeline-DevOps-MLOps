import { AlertTriangle, Loader2, PlugZap, RefreshCw } from "lucide-react";
import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import type { ApiError } from "../lib/api";
import { tone, type Tone } from "../lib/format";

export function cx(...c: (string | false | null | undefined)[]) {
  return c.filter(Boolean).join(" ");
}

const SOLID: Record<Tone, string> = {
  ok: "bg-ok text-white", warn: "bg-warn text-black/85", bad: "bg-bad text-white",
  info: "bg-info text-white", neutral: "bg-soft text-muted border border-line",
};
const TINT: Record<Tone, string> = {
  ok: "bg-ok/10 text-ok border-ok/25", warn: "bg-warn/10 text-warn border-warn/30", bad: "bg-bad/10 text-bad border-bad/25",
  info: "bg-info/10 text-info border-info/25", neutral: "bg-soft text-muted border-line",
};
export const DOT: Record<Tone, string> = { ok: "bg-ok", warn: "bg-warn", bad: "bg-bad", info: "bg-info", neutral: "bg-muted" };

/** Badge plein, comme « Success / Critical / High » du template. */
export function Badge({ children, t, status, className }: { children?: ReactNode; t?: Tone; status?: string; className?: string }) {
  const tt = t ?? tone(status);
  return <span className={cx("inline-flex items-center rounded-md px-2 py-0.5 text-[11px] font-semibold whitespace-nowrap", SOLID[tt], className)}>{children ?? status}</span>;
}

/** Pastille teintée (statuts techniques des agents, en police mono). */
export function Pill({ children, t, status, mono = true, className }: { children?: ReactNode; t?: Tone; status?: string; mono?: boolean; className?: string }) {
  const tt = t ?? tone(status);
  return <span className={cx("inline-flex items-center gap-1 rounded-md border px-1.5 py-0.5 text-[11px] font-semibold whitespace-nowrap", mono && "font-mono", TINT[tt], className)}>{children ?? status}</span>;
}

export function Dot({ t, status, pulse }: { t?: Tone; status?: string; pulse?: boolean }) {
  return <span className={cx("inline-block h-2 w-2 rounded-full shrink-0", DOT[t ?? tone(status)], pulse && "pulse-dot")} />;
}

export function Chip({ children, className }: { children: ReactNode; className?: string }) {
  return <span className={cx("inline-flex items-center rounded-md border border-line bg-soft px-1.5 py-0.5 font-mono text-[11px]", className)}>{children}</span>;
}

export function Card({ title, sub, right, children, className, pad = true }: { title?: ReactNode; sub?: ReactNode; right?: ReactNode; children?: ReactNode; className?: string; pad?: boolean }) {
  return (
    <section className={cx("card", pad && "card-pad", className)}>
      {(title || right) && (
        <div className={cx("mb-5 flex flex-wrap items-start justify-between gap-3", !pad && "px-6 pt-6")}>
          <div className="min-w-0">
            {title && <h3 className="card-title">{title}</h3>}
            {sub && <p className="card-sub">{sub}</p>}
          </div>
          {right}
        </div>
      )}
      {children}
    </section>
  );
}

export function PageHeader({ title, sub, right }: { title: ReactNode; sub?: ReactNode; right?: ReactNode }) {
  return (
    <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
      <div>
        <h1 className="text-[26px] font-extrabold tracking-tight">{title}</h1>
        {sub && <p className="mt-1 text-[14px] text-muted">{sub}</p>}
      </div>
      {right}
    </div>
  );
}

export function Bar({ ratio, t }: { ratio?: number | null; t?: Tone }) {
  const r = Math.max(0, Math.min(1, ratio ?? 0));
  return (
    <div className="h-1.5 w-full rounded-full bg-soft">
      <div className={cx("h-1.5 rounded-full transition-all", DOT[t ?? "ok"])} style={{ width: `${Math.max(2, r * 100)}%` }} />
    </div>
  );
}

export function Spinner({ label }: { label?: string }) {
  return <div className="flex items-center gap-2 py-6 text-muted"><Loader2 className="h-4 w-4 animate-spin" />{label ?? "Chargement…"}</div>;
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="rounded-lg border border-dashed border-line px-4 py-8 text-center text-[13px] text-muted">{children}</div>;
}

export function Offline({ agent, error, onRetry }: { agent: string; error?: ApiError | null; onRetry?: () => void }) {
  const port = agent === "A6" ? 8600 : agent === "A2" ? 8601 : null;
  return (
    <div className="flex flex-col items-start gap-3 rounded-xl border border-warn/30 bg-warn/5 p-5">
      <div className="flex items-center gap-2 font-semibold text-warn"><PlugZap className="h-4 w-4" /> Agent {agent} hors ligne</div>
      <p className="text-[13px] text-muted">
        {error?.message} — lancez l'API de l'agent{port ? <> (<span className="mono">python api_{agent.toLowerCase()}.py</span>, port {port})</> : null} ou
        corrigez son adresse dans <Link to="/settings" className="text-accent underline">Paramètres</Link>.
      </p>
      {onRetry && <button className="btn-ghost" onClick={onRetry}><RefreshCw className="h-3.5 w-3.5" />Réessayer</button>}
    </div>
  );
}

export function ErrorBox({ children }: { children: ReactNode }) {
  return <div className="flex items-start gap-2 rounded-lg border border-bad/30 bg-bad/5 p-3 text-[13px] text-bad"><AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />{children}</div>;
}

export function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="block">
      <span className="mb-1 block text-[12px] font-medium text-muted">{label}</span>
      {children}
    </label>
  );
}

export function KV({ k, v }: { k: ReactNode; v: ReactNode }) {
  let renderedV = v;
  if (v !== null && typeof v === "object" && !("$$typeof" in (v as any))) {
    if ("value" in (v as any)) {
      const valStr = String((v as any).value);
      const unitStr = (v as any).unit ? ` ${(v as any).unit}` : "";
      renderedV = `${valStr}${unitStr}`;
    } else {
      try {
        renderedV = JSON.stringify(v);
      } catch {
        renderedV = "";
      }
    }
  }
  return (
    <div className="flex items-baseline justify-between gap-3 border-b border-line py-2 last:border-0">
      <span className="text-[13px] text-muted">{k}</span>
      <span className="text-right text-[13px] font-medium">{renderedV}</span>
    </div>
  );
}

export function AgentTag({ id }: { id: string }) {
  const c = id === "A2" ? "bg-teal-500/15 text-teal-600 dark:text-teal-300 border-teal-500/30"
    : id === "A6" ? "bg-green-500/15 text-green-700 dark:text-green-300 border-green-500/30"
      : "bg-soft text-muted border-line";
  return <span className={cx("inline-flex items-center rounded-md border px-1.5 py-0.5 font-mono text-[11px] font-bold", c)}>{id}</span>;
}

export function Table({ head, children }: { head: ReactNode[]; children: ReactNode }) {
  return (
    <div className="scroll-thin overflow-x-auto">
      <table className="w-full text-left text-[13px]">
        <thead>
          <tr className="border-b border-line text-[11px] uppercase tracking-wider text-muted">
            {head.map((h, i) => <th key={i} className="whitespace-nowrap px-3 py-2.5 font-semibold">{h}</th>)}
          </tr>
        </thead>
        <tbody>{children}</tbody>
      </table>
    </div>
  );
}
