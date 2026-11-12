export type Tone = "ok" | "warn" | "bad" | "info" | "neutral";

const BAD = new Set(["PAGE", "SLO_BREACH_LIKELY", "CRITICAL", "HOLD", "RECOVERY_NOT_READY", "CASCADE_SUSPECTED",
  "BLAST_RADIUS_CRITICAL", "STALE_INPUT_RISK", "SEV1", "critical", "rejected", "error", "REJECTED_BY_VALIDATOR",
  "BRAIN_ERROR", "UNREACHABLE", "A6_UNAVAILABLE", "A2_UNAVAILABLE"]);
const WARN = new Set(["AT_RISK", "SLO_RISK", "DRIFT_SUSPECTED", "HIGH_RECURRENCE_RISK", "MODERATE_RECURRENCE_RISK",
  "STALENESS_RISK", "RECOVERY_DEGRADED", "HIGH", "MEDIUM", "PROCEED_WITH_GUARDRAILS", "HUMAN_REVIEW", "SEV2",
  "pending", "degraded", "UNCONFIRMED", "INSUFFICIENT_EVIDENCE", "OPEN_INCIDENTS", "UNVALIDATED", "BUDGET_EXCEEDED",
  "NO_ACTION", "running", "queued", "BLAST_RADIUS_CONTAINED", "LOW_EVIDENCE"]);
const OK = new Set(["STABLE", "HEALTHY", "FRESH", "RECOVERY_READY", "LOW", "PROCEED", "ASSESSMENT_READY", "validated",
  "healthy", "OK", "ok", "done", "RECORDED", "VALIDATED", "SLO_OK", "LOW_RECURRENCE_RISK", "NO_OPEN_INCIDENT", "SENT",
  "DIAGNOSIS_PROPOSED", "NO_CASCADE", "SEV3", "SEV4"]);

export function tone(status?: string | null): Tone {
  if (!status) return "neutral";
  if (BAD.has(status)) return "bad";
  if (WARN.has(status)) return "warn";
  if (OK.has(status)) return "ok";
  return "neutral";
}

export const SEVERITY_LABEL: Record<string, string> = { SEV1: "Critical", SEV2: "High", SEV3: "Medium", SEV4: "Low" };

export const HEALTH_LABEL: Record<string, string> = { healthy: "Sain", degraded: "Dégradé", critical: "Critique" };

export const REVIEW_LABEL: Record<string, string> = { pending: "En attente de revue", validated: "Validé (HITL)", rejected: "Rejeté" };

export const KIND_LABEL: Record<string, string> = {
  latency: "Latence (S01)", error_budget: "Budget d'erreur (S01)", drift: "Drift (S02)", freshness: "Fraîcheur (B02)",
  recovery: "Reprise (B03)", recurrence: "Récurrence (B01)", cascade: "Cascade (S03)",
};

export function ago(iso?: string | null): string {
  if (!iso) return "";
  const t = new Date(iso.length === 10 ? iso + "T12:00:00Z" : iso).getTime();
  if (isNaN(t)) return iso;
  const s = Math.max(0, (Date.now() - t) / 1000);
  if (s < 60) return "à l'instant";
  if (s < 3600) return `il y a ${Math.round(s / 60)} min`;
  if (s < 86400) return `il y a ${Math.round(s / 3600)} h`;
  return `il y a ${Math.round(s / 86400)} j`;
}

/**
 * Extrait la valeur brute ou scalaire d'un champ ou d'un objet de métrique/provenance
 * (ex: { value: 120, unit: "secondes", provenance: "measured" } -> 120)
 */
export function val<T = any>(v: any, fallback: any = ""): T {
  if (v === null || v === undefined) return fallback;
  if (typeof v === "object") {
    if ("value" in v) return val((v as any).value, fallback);
    return fallback;
  }
  return v;
}

export function numVal(v: any, fallback: number = 0): number {
  if (v === null || v === undefined) return fallback;
  if (typeof v === "number") return isNaN(v) ? fallback : v;
  if (typeof v === "object" && "value" in v) return numVal((v as any).value, fallback);
  const n = Number(v);
  return isNaN(n) ? fallback : n;
}

export function strVal(v: any, fallback: string = ""): string {
  if (v === null || v === undefined) return fallback;
  if (typeof v === "string") return v;
  if (typeof v === "number") return String(v);
  if (typeof v === "object" && "value" in v) return strVal((v as any).value, fallback);
  if (typeof v === "object") {
    try {
      if (Array.isArray(v)) return JSON.stringify(v);
      return fallback;
    } catch {
      return fallback;
    }
  }
  return String(v);
}

export function fmt(v: any, digits = 1): string {
  const unwrapped = val(v, null);
  if (unwrapped === null || unwrapped === undefined || unwrapped === "") return "—";
  if (typeof unwrapped === "number") {
    return Number.isInteger(unwrapped)
      ? unwrapped.toLocaleString("fr-FR")
      : unwrapped.toLocaleString("fr-FR", { maximumFractionDigits: digits });
  }
  return String(unwrapped);
}

export function short(s: string, n = 140) {
  return s && s.length > n ? s.slice(0, n - 1) + "…" : s;
}
