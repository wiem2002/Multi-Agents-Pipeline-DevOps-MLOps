import { useEffect } from "react";
import { useApi, type AgentId } from "../lib/api";

/** Choix du cerveau de l'agent : expert · LLM (.env) · modèle fine-tuné LoRA déjà entraîné sur le poste. */
export default function BrainSelect({ agent, value, onChange, adapter, onAdapter }: {
  agent: AgentId; value: string; onChange: (v: string) => void; adapter?: string; onAdapter?: (v: string) => void;
}) {
  const { data } = useApi(agent, "/api/brains");
  const brains: any[] = data?.brains ?? [];
  const hf = brains.find((b) => b.kind === "hf");
  useEffect(() => {
    if (!data) return;
    const ok = brains.find((b) => b.kind === value && b.available);
    if (!ok) onChange(data.default);
  }, [data]); // eslint-disable-line
  useEffect(() => {
    if (onAdapter && hf?.adapters?.length && !adapter) onAdapter(hf.adapters[0]);
  }, [hf]); // eslint-disable-line
  return (
    <div className="flex flex-wrap gap-2">
      <select className="input w-auto" value={value} onChange={(e) => onChange(e.target.value)} title="Cerveau de l'agent">
        {brains.length === 0 && <option value="expert">Expert</option>}
        {brains.map((b) => <option key={b.kind} value={b.kind} disabled={!b.available}>{b.label}{!b.available && b.missing ? " — non installé" : ""}</option>)}
      </select>
      {value === "hf" && hf?.adapters?.length > 1 && onAdapter && (
        <select className="input w-auto font-mono" value={adapter} onChange={(e) => onAdapter(e.target.value)}>
          {hf.adapters.map((a: string) => <option key={a}>{a}</option>)}
        </select>
      )}
      {value === "hf" && hf?.adapters?.length === 1 && <span className="self-center font-mono text-[12px] text-muted">{hf.adapters[0]}</span>}
    </div>
  );
}
