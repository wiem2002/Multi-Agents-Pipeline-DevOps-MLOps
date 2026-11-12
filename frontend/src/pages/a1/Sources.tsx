import { Activity, Box, Database, FileCode, FolderGit2, Layers, RefreshCw, Server, ShieldCheck, Terminal } from "lucide-react";
import { useState } from "react";
import { AgentTag, Badge, Card, Chip, Dot, Empty, ErrorBox, Offline, PageHeader, Pill, Spinner } from "../../components/ui";
import { useApi } from "../../lib/api";
import { strVal } from "../../lib/format";

export default function Sources() {
  const sources = useApi<any>("A1", "/api/multi-source", { interval: 15000 });
  const [activeTab, setActiveTab] = useState<string>("all");

  const d = sources.data;

  return (
    <>
      <PageHeader
        title="Données Brutes Multi-Sources (8 Flux d'Entrée A1)"
        sub="Ingestion unifiée selon l'architecture AgentDeploy : Logs, Métriques, Traces OpenTelemetry, Événements de déploiement, Artefacts, Code Git, Pipelines CI/CD et Contexte Métier & SLAs."
      />

      {sources.error ? (
        <Offline agent="A1" error={sources.error} onRetry={sources.reload} />
      ) : !d ? (
        <Spinner label="Chargement des 8 flux télémétriques..." />
      ) : (
        <div className="space-y-6">
          {/* Grid of the 8 Sources */}
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <SourceCard
              icon={Server}
              title="1. Métriques Système & MLOps"
              badge="Temps réel"
              desc={`p95: ${d.metrics?.p95_ms ?? 0.16}ms · PSI: ${d.metrics?.psi ?? 0.04} · RAM: ${d.metrics?.peak_mib ?? 1.9}MiB`}
            />
            <SourceCard
              icon={Activity}
              title="2. Traces OpenTelemetry"
              badge={`${d.traces?.length ?? 0} spans OTLP`}
              desc="Semantic conventions OTel SDK Python 1.45.1"
            />
            <SourceCard
              icon={Terminal}
              title="3. Logs & Alertes"
              badge={`${d.logs?.length ?? 0} logs récents`}
              desc="Événements d'alerting et stacktraces d'erreurs"
            />
            <SourceCard
              icon={RefreshCw}
              title="4. Événements de Déploiement"
              badge={`${d.events?.length ?? 0} deploys`}
              desc="Déploiements et commits déployés en production"
            />
            <SourceCard
              icon={Box}
              title="5. Artefacts & Configs"
              badge="YAML / NPY"
              desc="train.yaml, requirements.txt, reference_features"
            />
            <SourceCard
              icon={FolderGit2}
              title="6. Code Git & Diffs"
              badge={`${d.code?.recent_commits?.length ?? 0} commits`}
              desc="Historique commits, messages, auteurs et fichiers"
            />
            <SourceCard
              icon={FileCode}
              title="7. Pipelines CI/CD"
              badge={d.pipelines?.runner ?? "ubuntu-latest"}
              desc={d.pipelines?.workflow ?? "ci.yml"}
            />
            <SourceCard
              icon={ShieldCheck}
              title="8. Contexte Métier & SLAs"
              badge={d.business_context?.tier ?? "Tier-1"}
              desc={`SLO ${d.business_context?.sla_availability_slo ?? "99.95%"} · ${d.business_context?.service ?? "mlservice"}`}
            />
          </div>

          {/* Detailed Inspector for Sources */}
          <div className="grid gap-6 xl:grid-cols-2">
            <Card title="Derniers Événements & Déploiements Observés" sub="obs/events.jsonl normalisés">
              <div className="scroll-thin max-h-72 space-y-2 overflow-y-auto text-[12px]">
                {d.events?.length === 0 ? <Empty>Aucun événement.</Empty> : d.events?.map((e: any, i: number) => (
                  <div key={i} className="flex items-center justify-between rounded-lg border border-line bg-soft/20 p-2.5 font-mono text-[11px]">
                    <span className="font-bold text-ink">{e.commit?.slice(0, 8) || "DEPLOY"}</span>
                    <span className="text-muted truncate max-w-[200px]">{e.payload}</span>
                    <span className="text-accent">{e.ts?.slice(11, 19)}</span>
                  </div>
                ))}
              </div>
            </Card>

            <Card title="Contexte Métier & Accords de Niveau de Service (SLA)" sub="Exigences métier pour l'évaluation des règles">
              <div className="space-y-3 text-[12px]">
                <div className="flex justify-between border-b border-line pb-2">
                  <span className="text-muted">Domaine métier :</span>
                  <b className="text-ink">{d.business_context?.business_domain}</b>
                </div>
                <div className="flex justify-between border-b border-line pb-2">
                  <span className="text-muted">Criticité du Service :</span>
                  <b className="text-accent">{d.business_context?.tier}</b>
                </div>
                <div className="flex justify-between border-b border-line pb-2">
                  <span className="text-muted">Objectif de Latence SLA p95 :</span>
                  <b className="font-mono text-ink">≤ {d.business_context?.sla_p95_target_ms} ms</b>
                </div>
                <div className="flex justify-between border-b border-line pb-2">
                  <span className="text-muted">Disponibilité minimale requise :</span>
                  <b className="font-mono text-ok">{d.business_context?.sla_availability_slo}</b>
                </div>
                <div className="flex justify-between">
                  <span className="text-muted">Pipeline CI/CD sous monitoring :</span>
                  <b className="font-mono text-ink">{strVal(d.pipelines?.workflow, "ci.yml")} ({strVal(d.pipelines?.runner, "ubuntu-latest")})</b>
                </div>
              </div>
            </Card>
          </div>
        </div>
      )}
    </>
  );
}

function SourceCard({ icon: Icon, title, badge, desc }: { icon: any; title: string; badge: string; desc: string }) {
  return (
    <div className="rounded-xl border border-line bg-card p-4 shadow-sm hover:border-accent/40 transition">
      <div className="flex items-center justify-between">
        <div className="grid h-8 w-8 place-items-center rounded-lg bg-accent/10 text-accent">
          <Icon className="h-4 w-4" />
        </div>
        <span className="rounded bg-soft px-2 py-0.5 font-mono text-[10px] font-bold text-muted">{badge}</span>
      </div>
      <div className="mt-3 font-bold text-[13px] text-ink">{title}</div>
      <div className="mt-1 text-[11px] text-muted line-clamp-2">{desc}</div>
    </div>
  );
}
