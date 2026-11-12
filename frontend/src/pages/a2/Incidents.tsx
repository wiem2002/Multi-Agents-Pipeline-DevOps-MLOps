import { FlaskConical } from "lucide-react";
import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { Badge, Card, Chip, ErrorBox, Offline, PageHeader, Pill, Spinner, Table } from "../../components/ui";
import { api, useApi } from "../../lib/api";
import { ago, REVIEW_LABEL, SEVERITY_LABEL, strVal } from "../../lib/format";

export default function Incidents() {
  const inc = useApi<any[]>("A2", "/api/incidents", { interval: 15000 });
  const fam = useApi("A2", "/api/families");
  const nav = useNavigate();
  const [family, setFamily] = useState("");
  const [service, setService] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const simulate = async () => {
    setErr(null);
    try {
      const r = await api("A2", "/api/incidents/simulate", { json: { family: family || undefined, service: service || undefined } });
      nav(`/a2/incidents/${r.id}`);
    } catch (e: any) { setErr(e.message); }
  };
  return (
    <>
      <PageHeader title="Incidents · A2" sub="Alertes A1 (AnomalyEvent) avec preuves horodatées et fenêtre de logs. Cliquez un incident pour le diagnostiquer."
        right={
          <div className="flex flex-wrap items-center gap-2">
            <select className="input w-auto" value={family} onChange={(e) => setFamily(e.target.value)}>
              <option value="">famille aléatoire</option>{(fam.data?.families ?? []).map((f: string) => <option key={f}>{f}</option>)}
            </select>
            <select className="input w-auto font-mono" value={service} onChange={(e) => setService(e.target.value)}>
              <option value="">service aléatoire</option>{(fam.data?.services ?? []).map((f: string) => <option key={f}>{f}</option>)}
            </select>
            <button className="btn-primary" onClick={simulate}><FlaskConical className="h-4 w-4" />Simuler un incident</button>
          </div>
        } />
      {err && <div className="mb-4"><ErrorBox>{err}</ErrorBox></div>}
      <Card pad={false}>
        {inc.error ? <div className="p-6"><Offline agent="A2" error={inc.error} onRetry={inc.reload} /></div> : !inc.data ? <div className="p-6"><Spinner /></div> : (
          <Table head={["Incident", "Service", "Signal", "Sévérité", "Env.", "Détecté", "Diagnostic A2", "Revue humaine"]}>
            {inc.data.map((i) => (
              <tr key={i.id} onClick={() => nav(`/a2/incidents/${i.id}`)} className="cursor-pointer border-b border-line last:border-0 hover:bg-soft/60">
                <td className="px-3 py-3">
                  <div className="font-mono font-semibold">{i.id}</div>
                  {i.label && <div className="max-w-[280px] truncate text-[12px] text-muted">{i.label}</div>}
                </td>
                <td className="px-3 py-3 font-mono text-[12px]">{strVal(i.service)}</td>
                <td className="px-3 py-3 font-mono text-[12px]">{strVal(i.signal)} = {strVal(i.value)} <span className="text-muted">(normal {strVal(i.baseline)})</span></td>
                <td className="px-3 py-3"><Badge t={i.severity === "SEV1" ? "bad" : i.severity === "SEV2" ? "warn" : "info"}>{SEVERITY_LABEL[strVal(i.severity)] ?? strVal(i.severity)}</Badge></td>
                <td className="px-3 py-3 text-muted">{strVal(i.environment)}</td>
                <td className="px-3 py-3 text-muted">{ago(strVal(i.detected_at))}</td>
                <td className="px-3 py-3">{i.diagnosis ? <div className="flex flex-col gap-1"><Pill status={i.diagnosis.status} />{i.diagnosis.root_cause && <Chip>{i.diagnosis.root_cause}</Chip>}</div> : <span className="text-[12px] text-muted">à faire</span>}</td>
                <td className="px-3 py-3">{i.review ? <Pill status={i.review} mono={false}>{REVIEW_LABEL[i.review]}</Pill> : <span className="text-[12px] text-muted">—</span>}</td>
              </tr>
            ))}
          </Table>
        )}
      </Card>
    </>
  );
}
