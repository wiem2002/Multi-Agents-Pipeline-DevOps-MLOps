import { RefreshCw } from "lucide-react";
import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { Card, Dot, Offline, PageHeader, Pill, Spinner, Table } from "../../components/ui";
import { api, useApi } from "../../lib/api";
import { HEALTH_LABEL, KIND_LABEL } from "../../lib/format";

export default function Services() {
  const ov = useApi("A6", "/api/overview");
  const nav = useNavigate();
  const [busy, setBusy] = useState(false);
  const refresh = async () => {
    setBusy(true);
    try { ov.setData(await api("A6", "/api/overview?refresh=true", { timeout: 90000 })); } finally { setBusy(false); }
  };
  return (
    <>
      <PageHeader title="Services & SLO" sub="Signaux calculés par A6 : latence (OLS/LSTM), budget d'erreur, drift (PSI/Wasserstein/RF), fraîcheur, reprise, récurrence"
        right={<button className="btn-ghost" onClick={refresh} disabled={busy}><RefreshCw className={busy ? "h-4 w-4 animate-spin" : "h-4 w-4"} />Recalculer</button>} />
      <Card pad={false}>
        {ov.error ? <div className="p-6"><Offline agent="A6" error={ov.error} onRetry={ov.reload} /></div> : !ov.data ? <div className="p-6"><Spinner /></div> : (
          <Table head={["Service", "Santé", "Plancher de risque", "Criticité", "Type", "Modèle", "Alertes"]}>
            {ov.data.services.map((s: any) => (
              <tr key={s.service} onClick={() => nav(`/a6/services/${s.service}`)} className="cursor-pointer border-b border-line last:border-0 hover:bg-soft/60">
                <td className="px-3 py-3 font-mono font-semibold">{s.service}</td>
                <td className="px-3 py-3"><span className="flex items-center gap-2"><Dot status={s.health} />{HEALTH_LABEL[s.health]}</span></td>
                <td className="px-3 py-3"><Pill status={s.risk_floor} /></td>
                <td className="px-3 py-3">{s.criticality}</td>
                <td className="px-3 py-3 text-muted">{s.tier}</td>
                <td className="px-3 py-3 font-mono text-[12px] text-muted">{s.model ?? "—"}</td>
                <td className="px-3 py-3">
                  <div className="flex flex-wrap gap-1">
                    {s.alerts.length === 0 && <span className="text-[12px] text-muted">aucune</span>}
                    {s.alerts.map((a: any) => <span key={a.kind} title={`${KIND_LABEL[a.kind] ?? a.kind} — ${a.headline}`}><Pill status={a.status} /></span>)}
                  </div>
                </td>
              </tr>
            ))}
          </Table>
        )}
      </Card>
    </>
  );
}
