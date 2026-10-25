import { Link } from "react-router-dom";
import { Card, Chip, Empty, Offline, PageHeader, Pill, Spinner, Table } from "../../components/ui";
import { useApi } from "../../lib/api";

export default function History() {
  const h = useApi<any[]>("A6", "/api/history", { interval: 20000 });
  const inc = useApi<any[]>("A6", "/api/incidents", { interval: 20000 });
  return (
    <>
      <PageHeader title="Historique · A6" sub="Mémoire longue durée : évaluations acceptées (memory/a6_assessments.jsonl) et mémoire d'incidents partagée alimentée par A2." />
      <div className="grid gap-5 xl:grid-cols-12">
        <Card className="xl:col-span-7" title="Évaluations" sub="Chaque évaluation acceptée par le validateur est mémorisée (tendance d'un service)" pad={false}>
          <div className="px-6 pb-6">
            {h.error ? <Offline agent="A6" error={h.error} /> : !h.data ? <Spinner /> : h.data.length === 0 ? <Empty>Aucune évaluation encore : lancez-en une depuis « Évaluation ».</Empty> : (
              <Table head={["Date", "Service", "Tâche", "Risque", "Déploiement", "Signaux d'alerte"]}>
                {h.data.map((r, i) => (
                  <tr key={i} className="border-b border-line last:border-0">
                    <td className="px-3 py-2.5 text-muted">{r.date}</td>
                    <td className="px-3 py-2.5 font-mono"><Link className="hover:text-accent" to={`/a6/services/${r.service}`}>{r.service}</Link></td>
                    <td className="px-3 py-2.5">{r.task_type}</td>
                    <td className="px-3 py-2.5"><Pill status={r.risk_level} /></td>
                    <td className="px-3 py-2.5">{r.deploy_recommendation ? <Pill status={r.deploy_recommendation} /> : "—"}</td>
                    <td className="px-3 py-2.5 font-mono text-[11px] text-muted">{(r.alert_signals ?? []).join(", ")}</td>
                  </tr>
                ))}
              </Table>
            )}
          </div>
        </Card>
        <Card className="xl:col-span-5" title="Mémoire d'incidents (60 j)" sub="Historique S04 + incidents reçus de A2 (validés ou non)" pad={false}>
          <div className="px-6 pb-6">
            {inc.error ? <Offline agent="A6" error={inc.error} /> : !inc.data ? <Spinner /> : (
              <Table head={["Incident", "Date", "Service", "Catégorie", "Origine"]}>
                {inc.data.map((r) => (
                  <tr key={r.id} className="border-b border-line last:border-0">
                    <td className="px-3 py-2 font-mono">{r.id}</td><td className="px-3 py-2 text-muted">{r.date}</td>
                    <td className="px-3 py-2 font-mono text-[12px]">{r.service}</td><td className="px-3 py-2"><Chip>{r.category}</Chip></td>
                    <td className="px-3 py-2">{r.validated ? <Pill t="ok">A2 · validé</Pill> : r.received_from ? <Pill t="info">A2 · session</Pill> : <span className="text-[12px] text-muted">historique</span>}</td>
                  </tr>
                ))}
              </Table>
            )}
          </div>
        </Card>
      </div>
    </>
  );
}
