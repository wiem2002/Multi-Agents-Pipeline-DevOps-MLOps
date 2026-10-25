import { ArrowLeft, ShieldCheck } from "lucide-react";
import { Link, useNavigate, useParams } from "react-router-dom";
import LatencyChart from "../../components/LatencyChart";
import { AgentTag, Bar, Card, Chip, Dot, Empty, KV, Offline, PageHeader, Pill, Spinner, Table } from "../../components/ui";
import { useApi } from "../../lib/api";
import { fmt, HEALTH_LABEL, KIND_LABEL, REVIEW_LABEL } from "../../lib/format";

export default function ServiceDetail() {
  const { id } = useParams();
  const d = useApi("A6", `/api/services/${id}`);
  const nav = useNavigate();
  if (d.error) return <Offline agent="A6" error={d.error} onRetry={d.reload} />;
  if (!d.data) return <Spinner label="Calcul des signaux A6…" />;
  const { profile, summary, signals, latency_series, incidents, history, a2_view } = d.data;
  const b = signals.error_budget, dr = signals.drift, fr = signals.freshness, rc = signals.recovery, re = signals.recurrence;
  const ask = summary.model
    ? `Peut-on déployer une nouvelle version de ${summary.model} sur ${id} aujourd'hui ?`
    : `Comment va ${id} ? Fais un bilan de santé.`;
  return (
    <>
      <Link to="/a6/services" className="mb-3 inline-flex items-center gap-1 text-[13px] text-muted hover:text-ink"><ArrowLeft className="h-4 w-4" />Services</Link>
      <PageHeader title={<span className="font-mono">{id}</span>}
        sub={<span className="flex flex-wrap items-center gap-2"><Dot status={summary.health} />{HEALTH_LABEL[summary.health]} · plancher de risque <Pill status={summary.risk_floor} /> · {profile.criticality} · {profile.tier} · {profile.owner}</span>}
        right={<button className="btn-primary" onClick={() => nav(`/a6/assess?q=${encodeURIComponent(ask)}`)}><ShieldCheck className="h-4 w-4" />Évaluer avec A6</button>} />

      <div className="grid gap-5 xl:grid-cols-12">
        <Card className="xl:col-span-8" title="Latence p95 et prévision" sub={signals.latency?.headline ?? "Pas de SLO de latence (service batch / infra)"}>
          {latency_series ? <LatencyChart series={latency_series} height={280} /> : <Empty>Ce service n'a pas d'objectif de latence.</Empty>}
        </Card>
        <Card className="xl:col-span-4" title="Profil" sub="Catalogue + graphe de dépendances">
          <KV k="Modèle servi" v={<span className="font-mono">{profile.model ?? "—"}</span>} />
          <KV k="SLO latence p95" v={profile.latency_slo_p95_ms ? `${profile.latency_slo_p95_ms} ms` : "—"} />
          <KV k="SLO disponibilité" v={profile.availability_slo ?? "—"} />
          <KV k="Dépend de" v={<span className="flex flex-wrap justify-end gap-1">{profile.depends_on.map((x: string) => <Link key={x} to={`/a6/services/${x}`}><Chip>{x}</Chip></Link>)}</span>} />
          <KV k="Utilisé par" v={<span className="flex flex-wrap justify-end gap-1">{profile.used_by.map((x: string) => <Link key={x} to={`/a6/services/${x}`}><Chip>{x}</Chip></Link>)}</span>} />
          <div className="mt-4 space-y-1 text-[12px] text-muted">{summary.risk_reasons.map((r: string) => <div key={r}>• {r}</div>)}</div>
        </Card>

        {b && (
          <Card className="xl:col-span-4" title="Budget d'erreur" sub={b.headline} right={<Pill status={b.status} />}>
            <div className="mb-1 flex justify-between text-[13px]"><span>Budget restant</span><b className="font-mono">{fmt(b.budget_remaining_pct)} %</b></div>
            <Bar ratio={b.budget_remaining_pct / 100} t={b.budget_remaining_pct < 25 ? "bad" : b.budget_remaining_pct < 60 ? "warn" : "ok"} />
            <div className="mt-4">
              <KV k="Burn rate 5 min" v={<span className="font-mono">{b.burn_rate_5m}</span>} />
              <KV k="Burn rate 1 h" v={<span className="font-mono">{b.burn_rate_1h}</span>} />
              <KV k="Épuisement si constant" v={b.hours_to_exhaustion_if_constant ? `${fmt(b.hours_to_exhaustion_if_constant)} h` : "—"} />
            </div>
          </Card>
        )}
        {dr && (
          <Card className="xl:col-span-4" title="Drift des features" sub={dr.headline} right={<Pill status={dr.status} />}>
            <Table head={["Feature", "PSI", "W1 norm."]}>
              {(dr.features ?? []).map((f: any) => (
                <tr key={f.feature} className="border-b border-line last:border-0" title={f.status}>
                  <td className="px-3 py-2 font-mono">{f.feature}</td><td className="px-3 py-2"><Pill status={f.status}>{f.psi}</Pill></td>
                  <td className="px-3 py-2 font-mono">{f.w1_norm}</td>
                </tr>
              ))}
            </Table>
            {dr.classifier_auc != null && <p className="mt-3 text-[12px] text-muted">Classifieur RF prod/référence : AUC {dr.classifier_auc} · {dr.caveat}</p>}
          </Card>
        )}
        {fr && (
          <Card className="xl:col-span-4" title="Fraîcheur des données" sub={fr.headline} right={<Pill status={fr.status} />}>
            {(fr.feeds ?? []).map((f: any) => (
              <div key={f.feed} className="mb-3">
                <div className="flex justify-between text-[13px]"><span className="font-mono">{f.feed}{f.critical ? " *" : ""}</span><span className="font-mono">{f.age_min} / {f.contract_min} min</span></div>
                <Bar ratio={Math.min(1, f.age_over_contract / 2)} t={f.status === "STALE" ? "bad" : f.age_over_contract > 0.8 ? "warn" : "ok"} />
                {f.frozen_features?.length > 0 && <div className="mt-1 text-[11px] text-bad">valeurs figées : {f.frozen_features.join(", ")}</div>}
              </div>
            ))}
            <p className="text-[11px] text-muted">* flux critique pour le modèle</p>
          </Card>
        )}
        {rc && (
          <Card className="xl:col-span-6" title="Préparation à la reprise (perte de région)" sub={rc.headline} right={<Pill status={rc.status} />}>
            <KV k="RTO estimé / objectif" v={`${fmt(rc.est_rto_min)} / ${rc.rto_target_min} min`} />
            <KV k="Dépendances bloquantes" v={rc.blocking_dependencies?.length ? rc.blocking_dependencies.join(", ") : "aucune"} />
            <ul className="mt-3 space-y-1 text-[13px]">{(rc.degraded_reasons ?? []).map((r: string) => <li key={r}>• {r}</li>)}</ul>
          </Card>
        )}
        <Card className="xl:col-span-6" title="Incidents du service (60 j)" sub={re ? re.headline : incidents.headline} right={re && <Pill status={re.status} />}>
          {incidents.incidents?.length ? (
            <div className="space-y-2">
              {incidents.incidents.slice().reverse().map((i: any) => (
                <div key={i.id} className="flex items-center justify-between gap-2 text-[13px]">
                  <span className="font-mono">{i.id}</span><Chip>{i.category}</Chip>
                  <span className="text-muted">{i.date}</span>
                  {i.validated ? <Pill t="ok">validé HITL</Pill> : i.received_from ? <Pill t="info">reçu de A2</Pill> : <span className="w-20" />}
                </div>
              ))}
            </div>
          ) : <Empty>Aucun incident récent.</Empty>}
        </Card>

        <Card className="xl:col-span-6" title={<span className="flex items-center gap-2">Vu par A2 <AgentTag id="A2" /></span>} sub="Requête A6 → A2 à distance (intention service_status)">
          {!a2_view ? <Empty>A2_URL n'est pas configurée sur l'agent A6 (page Collaboration).</Empty>
            : a2_view.status === "A2_UNAVAILABLE" ? <Empty>{a2_view.headline}</Empty> : (
              <>
                <p className="mb-3 text-[13px]">{a2_view.headline}</p>
                {(a2_view.open_incidents ?? []).map((i: any) => (
                  <Link key={i.id} to={`/a2/incidents/${i.id}`} className="mb-2 flex items-center justify-between gap-2 rounded-lg border border-line px-3 py-2 text-[13px] hover:border-accent/50">
                    <span className="font-mono">{i.id}</span><span className="text-muted">{i.signal}</span>
                    {i.diagnosis ? <Chip>{i.diagnosis.root_cause}</Chip> : <span className="text-muted">non diagnostiqué</span>}
                    <span className="text-[12px] text-muted">{REVIEW_LABEL[i.review] ?? ""}</span>
                  </Link>
                ))}
              </>
            )}
        </Card>
        <Card className="xl:col-span-6" title="Évaluations passées" sub="Mémoire longue durée d'A6 (tendance)">
          {history.length ? (
            <Table head={["Date", "Tâche", "Risque", "Déploiement", "Signaux"]}>
              {history.slice().reverse().map((h: any, i: number) => (
                <tr key={i} className="border-b border-line last:border-0">
                  <td className="px-3 py-2 text-muted">{h.date}</td><td className="px-3 py-2">{h.task_type}</td>
                  <td className="px-3 py-2"><Pill status={h.risk_level} /></td>
                  <td className="px-3 py-2">{h.deploy_recommendation ? <Pill status={h.deploy_recommendation} /> : "—"}</td>
                  <td className="px-3 py-2 font-mono text-[11px] text-muted">{(h.alert_signals ?? []).join(", ")}</td>
                </tr>
              ))}
            </Table>
          ) : <Empty>Aucune évaluation en mémoire pour ce service.</Empty>}
        </Card>
        <Card className="xl:col-span-12" title="Tous les signaux (JSON des outils A6)" sub="Ce que le cerveau de l'agent lit à chaque appel d'outil">
          <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
            {Object.entries(signals).map(([k, v]: any) => (
              <details key={k} className="rounded-lg border border-line p-3">
                <summary className="flex cursor-pointer items-center justify-between gap-2 text-[13px] font-semibold">{KIND_LABEL[k] ?? k}<Pill status={v.status} /></summary>
                <pre className="scroll-thin mt-2 max-h-64 overflow-auto font-mono text-[11px]">{JSON.stringify(v, null, 2)}</pre>
              </details>
            ))}
          </div>
        </Card>
      </div>
    </>
  );
}
