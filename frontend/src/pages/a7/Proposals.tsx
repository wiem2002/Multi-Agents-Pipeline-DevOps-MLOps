import {
  Check, CheckCircle2, ChevronDown, ChevronRight, Clock, DollarSign,
  Filter, Flame, HelpCircle, Layers, RefreshCw, Shield, ShieldAlert, Sparkles, X, Zap
} from "lucide-react";
import { useMemo, useState } from "react";
import { Badge, Card, Chip, Dot, Empty, ErrorBox, Offline, PageHeader, Pill, Spinner } from "../../components/ui";
import { api, useApi } from "../../lib/api";

export default function Proposals() {
  const [filter, setFilter] = useState<string>("all");
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [rejectReason, setRejectReason] = useState<string>("");
  const [rejectingId, setRejectingId] = useState<string | null>(null);

  const { data, error, loading, reload } = useApi<any[]>("A7", "/api/proposals", { interval: 8000 });

  const filtered = useMemo(() => {
    if (!data) return [];
    if (filter === "all") return data;
    if (filter === "pending") return data.filter((p) => p.status === "pending");
    if (filter === "auto") return data.filter((p) => p.status === "auto_executable");
    if (filter === "approved") return data.filter((p) => p.status === "approved" || p.status === "applied");
    if (filter === "rejected") return data.filter((p) => p.status === "rejected");
    return data;
  }, [data, filter]);

  const approve = async (eventId: string) => {
    setBusyId(eventId);
    try {
      await api("A7", `/api/proposals/${eventId}/approve`, {
        json: { reviewer: "DevOps Engineer (HITL)" },
      });
      reload();
    } catch (e: any) {
      alert("Erreur lors de la validation : " + e.message);
    } finally {
      setBusyId(null);
    }
  };

  const reject = async (eventId: string) => {
    setBusyId(eventId);
    try {
      await api("A7", `/api/proposals/${eventId}/reject`, {
        json: { reason: rejectReason || "Rejeté par l'opérateur", reviewer: "DevOps Engineer (HITL)" },
      });
      setRejectingId(null);
      setRejectReason("");
      reload();
    } catch (e: any) {
      alert("Erreur lors du rejet : " + e.message);
    } finally {
      setBusyId(null);
    }
  };

  const counts = useMemo(() => {
    if (!data) return { all: 0, pending: 0, auto: 0, approved: 0, rejected: 0 };
    return {
      all: data.length,
      pending: data.filter((p) => p.status === "pending").length,
      auto: data.filter((p) => p.status === "auto_executable").length,
      approved: data.filter((p) => p.status === "approved" || p.status === "applied").length,
      rejected: data.filter((p) => p.status === "rejected").length,
    };
  }, [data]);

  return (
    <>
      <PageHeader
        title="Propositions & Gouvernance HITL · Agent A7"
        sub="Contrats A2A OptimizationProposal transmis à l'orchestrateur. Les actions à fort impact nécessitent une approbation humaine (Policy / Human-In-The-Loop)."
        right={
          <button onClick={reload} className="btn-secondary text-[12px]">
            <RefreshCw className="h-3.5 w-3.5" /> Actualiser
          </button>
        }
      />

      {error && <Offline agent="A7" error={error} onRetry={reload} />}

      {/* Filter Tabs */}
      <div className="mb-5 flex flex-wrap items-center gap-2 border-b border-line pb-3">
        {[
          { id: "all", label: "Toutes les propositions", count: counts.all },
          { id: "pending", label: "En attente HITL", count: counts.pending, alert: counts.pending > 0 },
          { id: "auto", label: "Auto-exécutables", count: counts.auto },
          { id: "approved", label: "Validées", count: counts.approved },
          { id: "rejected", label: "Rejetées", count: counts.rejected },
        ].map((tab) => (
          <button
            key={tab.id}
            type="button"
            onClick={() => setFilter(tab.id)}
            className={`flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-[13px] font-medium transition ${
              filter === tab.id
                ? "bg-accent text-white"
                : "bg-soft/40 text-muted hover:bg-soft hover:text-ink"
            }`}
          >
            <span>{tab.label}</span>
            <span
              className={`rounded-full px-1.5 py-0.2 font-mono text-[11px] ${
                filter === tab.id ? "bg-white/20 text-white" : "bg-soft text-muted"
              }`}
            >
              {tab.count}
            </span>
          </button>
        ))}
      </div>

      {/* Proposal Cards List */}
      {loading && !data ? (
        <Spinner label="Chargement des propositions A2A..." />
      ) : filtered.length === 0 ? (
        <Empty>Aucune proposition correspondant à ce filtre.</Empty>
      ) : (
        <div className="space-y-4">
          {filtered.map((p) => {
            const isExpanded = expandedId === p.event_id;
            const isRejecting = rejectingId === p.event_id;
            const isBusy = busyId === p.event_id;
            const isAuto = p.status === "auto_executable";
            const isPending = p.status === "pending";
            const isApproved = p.status === "approved" || p.status === "applied";
            const isRejected = p.status === "rejected";

            return (
              <Card key={p.event_id} className="transition hover:border-line">
                <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
                  {/* Left Info */}
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <Chip className="bg-accent/15 font-mono text-[11px] font-bold text-accent-hi">
                        {p.proposal_type}
                      </Chip>
                      <span className="font-mono text-[11px] text-muted">ID: {p.event_id.slice(0, 8)}</span>
                      <Badge
                        t={
                          isApproved ? "ok" : isRejected ? "bad" : isAuto ? "neutral" : "warn"
                        }
                      >
                        {isApproved ? "Approuvé" : isRejected ? "Rejeté" : isAuto ? "Auto-Exécutable" : "Attente Revue HITL"}
                      </Badge>
                      <span className="text-[11px] text-muted">
                        Source: <span className="font-mono">{p.source_agent || "A7"}</span>
                      </span>
                    </div>

                    <h3 className="mt-2 text-base font-semibold text-ink">
                      {p.payload?.recommendation || p.payload?.title || p.proposal_type}
                    </h3>

                    {/* Expected Gains Grid */}
                    <div className="mt-3 flex flex-wrap items-center gap-3 text-[12px]">
                      <div className="flex items-center gap-1 text-ok">
                        <DollarSign className="h-4 w-4" />
                        <span>Économie : <b>+{Math.round(p.expected_gain?.cost_pct || 0)}%</b></span>
                      </div>
                      <div className="flex items-center gap-1 text-accent-hi">
                        <Clock className="h-4 w-4" />
                        <span>Gain durée : <b>+{Math.round(p.expected_gain?.time_pct || 0)}%</b></span>
                      </div>
                      <div className="flex items-center gap-1 text-info">
                        <Flame className="h-4 w-4" />
                        <span>CO2 évité : <b>{Math.round(p.expected_gain?.co2_g || 0)} g</b></span>
                      </div>
                      <div className="text-muted">
                        Confiance : <b>{Math.round((p.confidence || 0) * 100)}%</b>
                      </div>
                      <div className="text-muted">
                        Risque : <b className={p.risk > 0.4 ? "text-warn" : "text-ok"}>{Math.round((p.risk || 0) * 100)}%</b>
                      </div>
                    </div>

                    {/* Evidence List */}
                    {p.evidence?.length > 0 && (
                      <div className="mt-2 text-[12px] text-muted">
                        <b className="text-ink">Preuves / Règle : </b>
                        {p.evidence.join(" · ")}
                      </div>
                    )}
                  </div>

                  {/* Right Actions */}
                  <div className="flex shrink-0 items-center gap-2">
                    {isPending && (
                      <>
                        <button
                          type="button"
                          disabled={isBusy}
                          onClick={() => approve(p.event_id)}
                          className="btn-primary text-[12px]"
                        >
                          <Check className="h-3.5 w-3.5" /> Approuver (HITL)
                        </button>
                        <button
                          type="button"
                          disabled={isBusy}
                          onClick={() => setRejectingId(isRejecting ? null : p.event_id)}
                          className="btn-ghost text-[12px] text-bad hover:bg-bad/10"
                        >
                          <X className="h-3.5 w-3.5" /> Rejeter
                        </button>
                      </>
                    )}
                    <button
                      type="button"
                      onClick={() => setExpandedId(isExpanded ? null : p.event_id)}
                      className="btn-ghost p-1.5 text-muted hover:text-ink"
                      title="Détails du payload"
                    >
                      <ChevronDown
                        className={`h-4 w-4 transition-transform ${isExpanded ? "rotate-180" : ""}`}
                      />
                    </button>
                  </div>
                </div>

                {/* Rejection input box */}
                {isRejecting && (
                  <div className="mt-3 flex items-center gap-2 rounded-lg border border-bad/30 bg-bad/5 p-2.5">
                    <input
                      className="input font-mono text-[12px]"
                      placeholder="Motif du rejet..."
                      value={rejectReason}
                      onChange={(e) => setRejectReason(e.target.value)}
                    />
                    <button
                      type="button"
                      disabled={isBusy}
                      onClick={() => reject(p.event_id)}
                      className="btn-primary bg-bad text-[12px] hover:bg-bad/90"
                    >
                      Confirmer Rejet
                    </button>
                    <button
                      type="button"
                      onClick={() => setRejectingId(null)}
                      className="btn-ghost text-[12px]"
                    >
                      Annuler
                    </button>
                  </div>
                )}

                {/* Collapsible Payload JSON & Diff */}
                {isExpanded && (
                  <div className="mt-4 border-t border-line pt-3">
                    <div className="mb-2 text-[12px] font-semibold text-muted">Contrat A2A (Payload complet) :</div>
                    <pre className="scroll-thin max-h-60 overflow-y-auto rounded-lg border border-line/60 bg-soft/40 p-3 font-mono text-[11px] text-ink">
                      {JSON.stringify(p, null, 2)}
                    </pre>
                  </div>
                )}
              </Card>
            );
          })}
        </div>
      )}
    </>
  );
}
