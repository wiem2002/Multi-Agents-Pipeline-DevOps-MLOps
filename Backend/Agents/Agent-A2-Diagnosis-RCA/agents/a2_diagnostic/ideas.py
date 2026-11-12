"""Outils A2 des idées S03, B01, B02 et B03 (en plus de S01 RCA et S02 Mémoire + RAG, dans tools.py).

| idée | outil                     | rôle                                                                     |
|------|---------------------------|--------------------------------------------------------------------------|
| S03  | build_incident_context    | dossier d'enquête AVANT le verdict : faits, pièces, manques, contradictions |
| B01  | build_causal_graph        | graphe causal candidat (NetworkX) : changement → hypothèse → symptôme → alerte |
| B02  | recommend_next_evidence   | quelle preuve chercher pour départager deux hypothèses proches           |
| B02  | collect_evidence          | va chercher cette preuve (lecture seule) ; rank_hypotheses la rescore    |
| B03  | scout_unknown_cause       | erreur hors catalogue : famille candidate (ex. CONFIG_ERROR) ou abstention |

Toutes ces fonctions sont DÉTERMINISTES et en LECTURE SEULE : elles structurent l'enquête, le cerveau
(LLM / fine-tuné / expert) décide quand les appeler et comment s'en servir.
"""
from __future__ import annotations

import html
import json
import re
from typing import Literal

from pydantic import BaseModel, Field

from a2 import s01_root_cause_analysis as s01
from agents.a2_diagnostic.tools import (CHANGE_SOURCES, COMPAT, IncidentArgs, _case, _support, _unknown,
                                        collected_items)
from agentkit.ledger import mutating_actions
from agentkit.tools import ToolContext, tool
from common import OUT

ROLE = {"deploy": "changement", "config": "changement", "data": "changement", "ci": "changement",
        "mlflow": "lignée", "log": "symptôme", "metric": "métrique"}
CATALOG_FAMILIES = ["DEPENDENCY_CONFLICT", "RESOURCE_EXHAUSTION", "CODE_REGRESSION", "DATA_ISSUE"]
NOVEL_FAMILIES = ["CONFIG_ERROR", "INFRA_OUTAGE"]          # absentes du catalogue de règles v3
CLASSIFIER_TO_TYPE = {"DEPENDENCY": "DEPENDENCY_CONFLICT", "INFRA": "RESOURCE_EXHAUSTION", "CODE": "CODE_REGRESSION",
                      "DATA": "DATA_ISSUE"}
WEAKEN = re.compile(r"pre-existing|préexistant|unchanged|inchangé|no change|aucun changement|identical before|"
                    r"same as before|déjà présent", re.I)


def _families(text: str, families: list[str] | None = None) -> list[str]:
    fams = families or [f for f in COMPAT if f != "OTHER"]
    return [f for f in fams if any(re.search(p, text) for p in COMPAT[f])]


def _artifact(ctx: ToolContext, title: str, **content) -> None:
    arts = ctx.state.setdefault("artifacts", [])
    arts[:] = [a for a in arts if a["title"] != title] + [{"title": title, **content}]


def _save(name: str, text: str) -> str:
    out = OUT / "agents"
    out.mkdir(parents=True, exist_ok=True)
    (out / name).write_text(text, encoding="utf-8")
    return f"outputs/agents/{name}"


# ═══════════════════════════════ S03 · Contextual Incident Generation ═════════════════════════
class ContextArgs(BaseModel):
    incident_id: str
    lookback_min: int = Field(60, ge=5, le=240, description="fenêtre avant la détection, en minutes")


class Fact(BaseModel):
    evidence_id: str
    ts: str | None
    minutes_before_detection: float | None
    source: str
    role: str
    text: str


class IncidentContext(BaseModel):
    """Dossier d'enquête : ce qu'on SAIT avant de conclure (distinct du DiagnosticReport : aucun verdict)."""
    context_id: str
    incident_id: str
    question: str
    service: str
    window: dict
    facts: list[Fact]
    attachments: dict
    missing_data: list[str]
    contradictions: list[str]
    coherence: dict


@tool("build_incident_context", "Idée S03 · Assemble le DOSSIER D'ENQUÊTE de l'incident avant tout verdict : "
      "faits horodatés classés (changements, symptômes, métriques, lignée), pièces jointes (logs, lignes rares), "
      "données manquantes, contradictions et test de cohérence des preuves. Ne propose AUCUNE cause.",
      ContextArgs, category="analysis", idea="S03")
def build_incident_context(a: ContextArgs, ctx: ToolContext) -> dict:
    c = _case(ctx, a.incident_id)
    if c is None:
        return _unknown(ctx, a.incident_id)
    ev = c["anomaly_event"]
    raw = c.get("evidence", [])
    old = s01.LOOKBACK_MIN
    s01.LOOKBACK_MIN = a.lookback_min
    try:
        ok = s01.eligible_evidence(ev, raw)
    finally:
        s01.LOOKBACK_MIN = old
    facts = [Fact(evidence_id=e["id"], ts=e["ts"], minutes_before_detection=e["delta_min"], source=e["source"],
                  role=ROLE.get(e["source"], "autre"), text=e["text"])
             for e in sorted(ok.values(), key=lambda e: -e["delta_min"])]
    scan = ctx.state.get("scan", {}).get(a.incident_id, {})
    rare = [x for x in scan.get("rare_templates", {}).get("suspect_lines", []) if isinstance(x, dict)]
    for x in rare:                                   # lignes rares de la fenêtre (non horodatées)
        if x["evidence_id"] not in ok and "ERROR" in x["raw"]:
            facts.append(Fact(evidence_id=x["evidence_id"], ts=None, minutes_before_detection=None, source="log",
                              role="symptôme (ligne rare)", text=x["raw"]))
    changes = [f for f in facts if f.role == "changement"]
    symptoms = [f for f in facts if f.role.startswith("symptôme")]
    metrics = [f for f in facts if f.role == "métrique"]

    missing = []
    if not c.get("log_window"):
        missing.append("aucune fenêtre de logs collectée : demander les logs applicatifs à A1")
    if not changes:
        missing.append("aucun changement (déploiement, configuration, données) dans la fenêtre : élargir la "
                       "fenêtre ou récupérer l'historique de déploiement")
    if not metrics:
        missing.append("aucune métrique de ressources (mémoire, CPU) : impossible de juger une saturation")
    if not any(f.source == "mlflow" for f in facts) and ev["service_id"] not in ("training-pipeline",):
        missing.append("lignée du modèle (MLflow) absente : version d'entraînement inconnue")

    contra = []
    for f in metrics:
        if re.search(r"normal range|plage normale|\(normal", f.text):
            contra.append(f"{f.evidence_id} : métrique dans sa plage normale — contre-indice pour une saturation")
    kinds = sorted({f.source for f in changes})
    if len(changes) >= 2 and len(kinds) >= 2:
        contra.append(f"plusieurs changements concurrents dans la fenêtre ({', '.join(f.evidence_id for f in changes[:4])}) "
                      f": risque de causes multiples")
    fams = sorted({fam for f in symptoms if "status=503" not in f.text
                   for fam in _families(f.text, CATALOG_FAMILIES + NOVEL_FAMILIES)})
    if len(fams) >= 2:
        contra.append(f"symptômes de familles différentes ({', '.join(fams)}) : enquête multi-causes")
    timed_sym = [f for f in symptoms if f.minutes_before_detection is not None and "ERROR" in f.text]
    if changes and timed_sym and max(f.minutes_before_detection for f in timed_sym) > \
            max(f.minutes_before_detection for f in changes):
        contra.append("une erreur précède tous les changements de la fenêtre : cause possiblement antérieure ou externe")
    excluded = [e["id"] for e in raw if e["id"] not in ok]
    if excluded:
        contra.append(f"preuves hors fenêtre écartées (postérieures ou trop anciennes) : {', '.join(excluded[:5])}")

    known = {e["id"] for e in raw} | {r["id"] for r in c.get("log_window", [])}
    checks = {"identifiants existants": all(f.evidence_id in known for f in facts),
              "aucune preuve postérieure à la détection": all((f.minutes_before_detection or 0) >= 0 for f in facts),
              "fenêtre respectée": all(f.minutes_before_detection is None or f.source in s01.LINEAGE_SOURCES
                                       or f.minutes_before_detection <= a.lookback_min for f in facts),
              "aucun doublon": len({f.evidence_id for f in facts}) == len(facts)}
    dossier = IncidentContext(
        context_id=f"CTX-{a.incident_id}", incident_id=a.incident_id, service=ev["service_id"],
        question=f"Pourquoi {ev['service_id']} présente-t-il {ev['signal']}={ev['value']} (normal {ev['baseline']}) ?",
        window={"lookback_min": a.lookback_min, "detected_at": ev["detected_at"], "severity": ev["severity"],
                "environment": ev["environment"]},
        facts=facts, attachments={"log_window_lines": len(c.get("log_window", [])), "rare_log_lines": len(rare),
                                  "sources": sorted({f.source for f in facts})},
        missing_data=missing, contradictions=contra, coherence={"ok": all(checks.values()), "checks": checks})
    ctx.state.setdefault("context", {})[a.incident_id] = dossier.model_dump()
    _save(f"A2_{a.incident_id}_context.json", json.dumps(dossier.model_dump(), indent=2, ensure_ascii=False))
    md = [f"**{dossier.context_id}** · {dossier.question}", "", "**Faits (du plus ancien au plus récent)**"]
    md += [f"- `{f.evidence_id}` [{f.role}, {f.source}"
           + (f", -{f.minutes_before_detection:g} min" if f.minutes_before_detection is not None else "") + f"] {f.text}"
           for f in facts]
    md += ["", "**Données manquantes**"] + ([f"- {m}" for m in missing] or ["- aucune"])
    md += ["", "**Points de vigilance / contradictions**"] + ([f"- {x}" for x in contra] or ["- aucun"])
    md += ["", f"**Test de cohérence :** {'OK' if dossier.coherence['ok'] else 'ÉCHEC'} — "
           + ", ".join(f"{k} {'✓' if v else '✗'}" for k, v in checks.items())]
    _artifact(ctx, "Idée S03 · Dossier d'incident (IncidentContext)", md="\n".join(md))
    return {"context_id": dossier.context_id, "question": dossier.question,
            "facts": [f.model_dump(exclude={"ts"}) for f in facts],
            "counts": {"changes": len(changes), "symptoms": len(symptoms), "metrics": len(metrics)},
            "missing_data": missing, "contradictions": contra, "coherence": dossier.coherence,
            "headline": f"dossier {dossier.context_id} : {len(facts)} faits ({len(changes)} changement(s), "
                        f"{len(symptoms)} symptôme(s), {len(metrics)} métrique(s)) · {len(missing)} manque(s) · "
                        f"{len(contra)} point(s) de vigilance · cohérence {'OK' if dossier.coherence['ok'] else 'ÉCHEC'}"}


# ═══════════════════════════════ B01 · Causal Evidence Graph ══════════════════════════════════
@tool("build_causal_graph", "Idée B01 · Construit le GRAPHE CAUSAL CANDIDAT (NetworkX) à partir des hypothèses "
      "scorées par rank_hypotheses : changement → « pourrait contribuer à » → hypothèse → « expliquerait » → "
      "symptôme → alerte. Chaque arête porte ses preuves, sa justification et un statut (SOUTENU / NON PROUVÉ / "
      "CORRÉLATION) ; un validateur vérifie l'absence de cycle et l'ordre temporel. Corrélation ≠ causalité.",
      IncidentArgs, category="analysis", idea="B01")
def build_causal_graph(a: IncidentArgs, ctx: ToolContext) -> dict:
    import networkx as nx
    c = _case(ctx, a.incident_id)
    if c is None:
        return _unknown(ctx, a.incident_id)
    ranking = ctx.state.get("ranking")
    if not ranking or ranking.get("incident_id") != a.incident_id or not ranking.get("ranked"):
        return {"error": "aucune hypothèse scorée : appelle rank_hypotheses avant build_causal_graph"}
    ev = c["anomaly_event"]
    evidence = s01.eligible_evidence(ev, c.get("evidence", []) + collected_items(ctx, a.incident_id))
    window = {r["id"]: r["message"] for r in c.get("log_window", [])}
    G = nx.DiGraph()
    alert = f"{a.incident_id}-ALERT"
    G.add_node(alert, kind="alert", label=f"Alerte A1 · {ev['signal']}={ev['value']}")

    def text_of(i):
        return evidence[i]["text"] if i in evidence else window.get(i, "")

    def add_ev(i):
        if i in G:
            return
        e = evidence.get(i)
        src = e["source"] if e else "log"
        kind = "change" if src in CHANGE_SOURCES or src in s01.LINEAGE_SOURCES else "metric" if src == "metric" else "symptom"
        G.add_node(i, kind=kind, label=f"{i} · {text_of(i)[:58]}", delta=e["delta_min"] if e else None, source=src)

    for h in ranking["ranked"]:
        hid = f"H{h['rank']}"
        G.add_node(hid, kind="hypothesis", label=f"{hid} {h['type']} ({h['support_share']})", type=h["type"],
                   share=h["support_share"])
        pats = COMPAT.get(h["type"], [])
        for i in h["evidence_ids"]:
            add_ev(i)
            txt = text_of(i)
            match = next((p for p in pats if re.search(p, txt)), None)
            node = G.nodes[i]
            single = _support({"type": h["type"], "evidence_ids": [i]},
                              evidence | {k: {"id": k, "source": "log", "text": v, "delta_min": None}
                                          for k, v in window.items() if k not in evidence})
            sup = round(min(1.0, single), 2)
            if node["kind"] == "change":
                G.add_edge(i, hid, relation="pourrait contribuer à", evidence_ids=[i], support=sup,
                           status="SOUTENU" if match else "NON PROUVÉ",
                           why=(f"motif « {match} » compatible avec {h['type']}" if match else
                                f"changement dans la fenêtre, sans motif caractéristique de {h['type']}")
                           + (f" ; {node['delta']:g} min avant l'alerte" if node.get("delta") is not None else ""))
            else:
                G.add_edge(hid, i, relation="expliquerait", evidence_ids=[i], support=sup,
                           status="SOUTENU" if match else "NON PROUVÉ",
                           why=f"motif « {match} » attendu pour {h['type']}" if match else
                           "symptôme cité sans motif caractéristique")
        for i in h.get("counter_evidence_ids", []):
            add_ev(i)
            G.nodes[i]["counter"] = True
            G.add_edge(i, hid, relation="affaiblit", evidence_ids=[i], support=0.5, status="CONTRE-PREUVE",
                       why="observation qui réduit le soutien de cette hypothèse (soutien ÷ 2)")
    for n, d in list(G.nodes(data=True)):
        if d["kind"] in ("symptom", "metric") and not (d.get("counter") and G.out_degree(n) and
                                                       all(G.edges[n, w]["status"] == "CONTRE-PREUVE" for w in G.successors(n))):
            G.add_edge(n, alert, relation="précède", evidence_ids=[n], support=1.0, status="CORRÉLATION",
                       why="observé avant la détection" if d.get("delta") is not None else "ligne de la fenêtre d'incident")

    # ── validateur du graphe ───────────────────────────────────────────────────────────────
    known = set(evidence) | set(window)
    violations = []
    for u, v, d in G.edges(data=True):
        cu, cv = G.nodes[u], G.nodes[v]
        if cu.get("kind") == "change" and cv.get("kind") == "hypothesis":
            for w in G.successors(v):
                dw = G.nodes[w]
                if dw.get("delta") is not None and cu.get("delta") is not None and dw["delta"] > cu["delta"]:
                    violations.append(f"{u} ({cu['delta']:g} min) est postérieur au symptôme {w} ({dw['delta']:g} min)")
    checks = {"acyclique (DAG)": nx.is_directed_acyclic_graph(G),
              "chaque arête cite une preuve existante": all(all(i in known for i in d["evidence_ids"])
                                                             for _, _, d in G.edges(data=True)),
              "ordre temporel cause → symptôme": not violations,
              "aucune arête présentée comme prouvée": all(d["status"] != "PROUVÉ" for _, _, d in G.edges(data=True))}

    # ── chaînes candidates par hypothèse (comparaison des branches) ─────────────────────────
    chains = []
    for h in ranking["ranked"]:
        hid = f"H{h['rank']}"
        ins = [(u, G.edges[u, hid]) for u in G.predecessors(hid) if G.edges[u, hid]["status"] != "CONTRE-PREUVE"]
        outs = [(w, G.edges[hid, w]) for w in G.successors(hid)]
        best_in = max(ins, key=lambda x: x[1]["support"], default=(None, None))
        best_out = max(outs, key=lambda x: x[1]["support"], default=(None, None))
        path = [p for p in (best_in[0], hid, best_out[0], alert if best_out[0] else None) if p]
        weakest = min([x[1]["support"] for x in (best_in, best_out) if x[1]] or [0.0])
        unproven = [f"{u}→{v}" for u, v in zip(path, path[1:]) if G.edges[u, v]["status"] == "NON PROUVÉ"]
        chains.append({"hypothesis": hid, "type": h["type"], "path": path,
                       "strength": round(weakest * h["support_share"], 2), "unproven_links": unproven,
                       "has_cause_node": best_in[0] is not None})
    chains.sort(key=lambda x: -x["strength"])
    svg = render_svg(G, a.incident_id, chains)
    path = _save(f"A2_{a.incident_id}_causal_graph.svg", svg)
    ctx.state.setdefault("graph", {})[a.incident_id] = {"chains": chains, "checks": checks, "svg": path}
    _artifact(ctx, "Idée B01 · Graphe causal candidat", svg=svg)
    edges = [{"from": u, "to": v, "relation": d["relation"], "status": d["status"], "support": d["support"],
              "why": d["why"]} for u, v, d in G.edges(data=True)]
    top = chains[0]
    return {"nodes": G.number_of_nodes(), "edges": edges, "chains": chains, "validator": checks,
            "temporal_violations": violations, "svg_file": path,
            "note": "graphe de CANDIDATS : une arête SOUTENUE reste une hypothèse, pas une causalité démontrée",
            "headline": f"graphe {G.number_of_nodes()} nœuds / {G.number_of_edges()} arêtes · branche la plus forte "
                        f"{top['type']} ({top['strength']}) : {' → '.join(top['path'])} · validateur "
                        f"{'OK' if all(checks.values()) else 'ÉCHEC'}"}


def _wrap2(text: str, width: int) -> tuple[str, str]:
    """Coupe un libellé en deux lignes sur des frontières de mots."""
    words, l1 = text.split(), ""
    while words and len(l1) + len(words[0]) + 1 <= width:
        l1 += (" " if l1 else "") + words.pop(0)
    if not l1:
        return text[:width], text[width:2 * width]
    rest = " ".join(words)
    return l1, rest if len(rest) <= width else rest[:width - 1].rsplit(" ", 1)[0] + " …"


def render_svg(G, iid: str, chains: list[dict]) -> str:
    """Rendu SVG reproductible (colonnes : changements | hypothèses | symptômes | alerte), sans dépendance."""
    cols = {"change": 0, "hypothesis": 1, "symptom": 2, "metric": 2, "alert": 3}
    by_col: dict[int, list] = {0: [], 1: [], 2: [], 3: []}
    for n, d in G.nodes(data=True):
        by_col[cols[d["kind"]]].append(n)
    for k in by_col:
        by_col[k].sort()
    W, colw, boxw, boxh, gap = 1000, 250, 220, 46, 18
    H = max(len(v) for v in by_col.values()) * (boxh + gap) + 90
    pos = {}
    for k, nodes in by_col.items():
        top = 60 + (H - 60 - len(nodes) * (boxh + gap)) / 2
        for j, n in enumerate(nodes):
            pos[n] = (15 + k * colw, top + j * (boxh + gap))
    fill = {"change": "#e8f0fe", "hypothesis": "#fef3e2", "symptom": "#fde8e8", "metric": "#eef7ee", "alert": "#ede7f6"}
    stroke = {"SOUTENU": "#1a73e8", "NON PROUVÉ": "#9aa0a6", "CORRÉLATION": "#c5221f", "CONTRE-PREUVE": "#e37400"}
    best = set(zip(chains[0]["path"], chains[0]["path"][1:])) if chains else set()
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="100%" '
           f'style="font-family:system-ui,sans-serif;max-width:{W}px">',
           '<defs><marker id="ar" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="9" markerHeight="9" '
           'markerUnits="userSpaceOnUse" orient="auto-start-reverse"><path d="M0,0L10,5L0,10z" fill="#5f6368"/></marker></defs>',
           f'<text x="15" y="22" font-size="15" font-weight="700" fill="#202124">Graphe causal candidat · {html.escape(iid)}</text>']
    for k, t in enumerate(["Changements", "Hypothèses (score)", "Symptômes / métriques", "Alerte"]):
        out.append(f'<text x="{15 + k * colw}" y="46" font-size="12" fill="#5f6368">{t}</text>')
    for u, v, d in G.edges(data=True):
        if pos[u][0] > pos[v][0]:                       # contre-preuve : arête dessinée de droite à gauche
            x1, y1 = pos[u][0], pos[u][1] + boxh / 2
            x2, y2 = pos[v][0] + boxw, pos[v][1] + boxh / 2 + 8
            bend = -40
        else:
            x1, y1 = pos[u][0] + boxw, pos[u][1] + boxh / 2
            x2, y2 = pos[v][0], pos[v][1] + boxh / 2
            bend = 40
        dash = ' stroke-dasharray="6 4"' if d["status"] in ("NON PROUVÉ", "CONTRE-PREUVE") else ""
        wdt = 3.2 if (u, v) in best else 1.6
        out.append(f'<path d="M{x1},{y1} C{x1 + bend},{y1} {x2 - bend},{y2} {x2},{y2}" fill="none" '
                   f'stroke="{stroke[d["status"]]}" stroke-width="{wdt}"{dash} marker-end="url(#ar)">'
                   f'<title>{html.escape(d["relation"] + " · " + d["status"] + " · " + d["why"])}</title></path>')
    for n, d in G.nodes(data=True):
        x, y = pos[n]
        label = d["label"]
        l1, l2 = _wrap2(label, 33)
        out.append(f'<g><rect x="{x}" y="{y}" width="{boxw}" height="{boxh}" rx="9" fill="{fill[d["kind"]]}" '
                   f'stroke="#5f6368" stroke-width="0.8"/><text x="{x + 8}" y="{y + 19}" font-size="11.5" fill="#202124">'
                   f'{html.escape(l1)}</text><text x="{x + 8}" y="{y + 35}" font-size="11.5" fill="#3c4043">'
                   f'{html.escape(l2)}</text><title>{html.escape(label)}</title></g>')
    ly = H - 14
    for j, (k, col) in enumerate(stroke.items()):
        dash = ' stroke-dasharray="6 4"' if k in ("NON PROUVÉ", "CONTRE-PREUVE") else ""
        out.append(f'<line x1="{15 + j * 190}" y1="{ly - 4}" x2="{45 + j * 190}" y2="{ly - 4}" stroke="{col}" '
                   f'stroke-width="2.5"{dash}/>'
                   f'<text x="{52 + j * 190}" y="{ly}" font-size="11.5" fill="#3c4043">{k}</text>')
    out.append(f'<text x="{15 + 4 * 190}" y="{ly}" font-size="11.5" fill="#3c4043">trait épais = branche la plus forte</text>')
    out.append("</svg>")
    return "".join(out)


# ═══════════════════════════════ B02 · Next-Best-Evidence Investigator ════════════════════════
CHECKS = {
    "pod_events": {"title": "lire les événements Kubernetes des pods (describe / get events, lecture seule)",
                   "informs": {"RESOURCE_EXHAUSTION": "OOMKilled répétés, limite mémoire atteinte",
                               "INFRA_OUTAGE": "nœud NotReady, évictions, sondes en échec"}},
    "memory_history": {"title": "comparer l'usage mémoire sur 7 jours avant / après le dernier changement",
                       "informs": {"RESOURCE_EXHAUSTION": "saut de consommation APRÈS le changement (sinon : saturation "
                                                          "chronique, pas la nouveauté de l'incident)",
                                   "CODE_REGRESSION": "fuite progressive depuis le déploiement"}},
    "image_packages": {"title": "lire la liste des paquets de l'image en service (pip freeze / SBOM)",
                       "informs": {"DEPENDENCY_CONFLICT": "version installée ≠ version d'entraînement, API retirée"}},
    "worker_error_split": {"title": "répartir les erreurs par worker et par phase (démarrage vs requêtes)",
                           "informs": {"DEPENDENCY_CONFLICT": "TOUS les workers échouent dès l'import, au démarrage",
                                       "RESOURCE_EXHAUSTION": "échecs isolés sous charge, workers qui démarrent bien",
                                       "CODE_REGRESSION": "échecs sur un seul chemin de code, démarrage normal"}},
    "code_diff": {"title": "lire le diff du dernier déploiement (git show, lecture seule)",
                  "informs": {"CODE_REGRESSION": "signature ou logique modifiée sur la fonction en erreur"}},
    "feature_schema_diff": {"title": "comparer le schéma des features servies au schéma d'entraînement",
                            "informs": {"DATA_ISSUE": "colonne retirée / renommée, NaN nouveaux"}},
    "config_diff": {"title": "comparer la configuration (valeurs Helm, ConfigMap, Secret) avant / après",
                    "informs": {"CONFIG_ERROR": "clé supprimée ou renommée, chemin modifié"}},
}


@tool("recommend_next_evidence", "Idée B02 · Quand deux hypothèses restent proches (TOO_CLOSE), classe les "
      "vérifications en LECTURE SEULE selon leur valeur discriminante : ce qu'on verrait si l'hypothèse A est la "
      "bonne, ce qu'on verrait si c'est B, et si la source est accessible. Appelle ensuite collect_evidence.",
      IncidentArgs, category="analysis", idea="B02")
def recommend_next_evidence(a: IncidentArgs, ctx: ToolContext) -> dict:
    c = _case(ctx, a.incident_id)
    if c is None:
        return _unknown(ctx, a.incident_id)
    ranking = ctx.state.get("ranking")
    if not ranking or ranking.get("incident_id") != a.incident_id or not ranking.get("ranked"):
        return {"error": "appelle rank_hypotheses d'abord : il faut des hypothèses à départager"}
    top = [h["type"] for h in ranking["ranked"][:2]]
    available = set(c.get("on_demand", {}))
    done = {x["check"] for x in ctx.state.get("collected_checks", [])}
    recs = []
    for cid, chk in CHECKS.items():
        hit = [t for t in top if t in chk["informs"]]
        if not hit:
            continue
        value = 1.0 if len(hit) == 2 else 0.7 if len(top) == 2 else 0.5
        recs.append({"check": cid, "action": chk["title"], "discriminating_value": value,
                     "if_" + hit[0]: chk["informs"][hit[0]],
                     **({"if_" + hit[1]: chk["informs"][hit[1]]} if len(hit) > 1 else {}),
                     "data_available": cid in available, "already_collected": cid in done})
    recs.sort(key=lambda r: (r["already_collected"], not r["data_available"], -r["discriminating_value"]))
    assert not mutating_actions([r["action"] for r in recs])          # garde-fou : rien que de la lecture
    best = [r for r in recs if r["data_available"] and not r["already_collected"]][:3]
    return {"competing": top, "verdict_before": ranking["verdict"], "margin_before": ranking.get("margin"),
            "recommended": recs[:5], "next": [r["check"] for r in best],
            "headline": (f"pour départager {' vs '.join(top)} : " + ", ".join(r["check"] for r in best)
                         if best else f"aucune source supplémentaire accessible pour départager {' vs '.join(top)}")}


class CollectArgs(BaseModel):
    incident_id: str
    check: Literal[tuple(CHECKS)] = Field(description="identifiant de la vérification (cf. recommend_next_evidence)")


@tool("collect_evidence", "Idée B02 · Exécute une vérification en LECTURE SEULE et renvoie les nouvelles preuves "
      "(avec identifiants citables) et leur portée indicative : quelles hypothèses elles soutiennent ou "
      "affaiblissent. Les nouvelles preuves deviennent utilisables dans rank_hypotheses (evidence_ids ou "
      "counter_evidence_ids).", CollectArgs, category="analysis", idea="B02")
def collect_evidence(a: CollectArgs, ctx: ToolContext) -> dict:
    c = _case(ctx, a.incident_id)
    if c is None:
        return _unknown(ctx, a.incident_id)
    items = c.get("on_demand", {}).get(a.check)
    ctx.state.setdefault("collected_checks", []).append({"check": a.check, "found": bool(items)})
    if not items:
        return {"status": "NO_DATA", "check": a.check,
                "headline": f"{a.check} : source non accessible pour {a.incident_id} (rien de nouveau)"}
    have = ctx.state.setdefault("collected", {}).setdefault(a.incident_id, [])
    out = []
    for e in items:
        if e["id"] not in {x["id"] for x in have}:
            have.append(e)
        fams = _families(e["text"])
        weak = bool(WEAKEN.search(e["text"]))
        out.append({"id": e["id"], "source": e["source"], "text": e["text"],
                    "bearing": {"supports": [] if weak else fams, "weakens": fams if weak else []}})
    return {"status": "COLLECTED", "check": a.check, "new_evidence": out,
            "note": "portée indicative calculée par règles ; c'est à toi de l'intégrer puis de rescorer",
            "headline": f"{a.check} : {len(out)} preuve(s) — " + "; ".join(
                f"{x['id']} " + (f"soutient {','.join(x['bearing']['supports'])}" if x["bearing"]["supports"] else
                                 f"affaiblit {','.join(x['bearing']['weakens'])}" if x["bearing"]["weakens"] else "neutre")
                for x in out)}


# ═══════════════════════════════ B03 · Unknown Root-Cause Scout ═══════════════════════════════
class ScoutArgs(BaseModel):
    incident_id: str
    error_text: str = Field(description="la ligne d'erreur principale, copiée telle quelle")


@tool("scout_unknown_cause", "Idée B03 · Pour une erreur que le catalogue de signatures ne reconnaît pas (ou que le "
      "classifieur range dans une famille douteuse) : croise le message, la chronologie et les runbooks (RAG) pour "
      "proposer une famille HORS CATALOGUE (ex. CONFIG_ERROR) comme simple hypothèse à scorer, ou justifier une "
      "abstention. Ne modifie aucune configuration.", ScoutArgs, category="analysis", idea="B03")
def scout_unknown_cause(a: ScoutArgs, ctx: ToolContext) -> dict:
    from a2.s04_failure_classification import get_model
    c = _case(ctx, a.incident_id)
    if c is None:
        return _unknown(ctx, a.incident_id)
    ev = c["anomaly_event"]
    eligible = s01.eligible_evidence(ev, c.get("evidence", []))
    window = {r["id"]: r["message"] for r in c.get("log_window", [])}
    err_id = next((i for i, e in eligible.items() if e["source"] == "log" and a.error_text[:60] in e["text"]),
                  next((i for i, m in window.items() if a.error_text[:60] in m), None))
    cls = get_model().classify(a.error_text, "scout")
    label, score = cls.payload.get("label"), cls.payload.get("score")
    in_catalogue = [t for t, sig in s01.SIGNATURES.items() if any(re.search(p, a.error_text) for p in sig["patterns"])]
    novel = _families(a.error_text, NOVEL_FAMILIES)
    hits = ctx.services["kb"].search(a.error_text, k=3, doc_type="runbook")
    rb = [{"doc_id": h["doc_id"], "categories": h.get("categories", []), "title": h["title"]} for h in hits]
    basis, paired = [], []
    cand = novel[0] if novel else None
    if not cand:                                     # le RAG peut suggérer la famille même si le message est neutre
        for h in rb:
            if "CONFIG" in h["categories"]:
                cand = "CONFIG_ERROR"
                break
    if cand:
        fam_cat = {"CONFIG_ERROR": "CONFIG", "INFRA_OUTAGE": "INFRA"}[cand]
        if novel:
            basis.append(f"message compatible avec {cand} (motif : "
                         f"{next(p for p in COMPAT[cand] if re.search(p, a.error_text))})")
        rb_match = [h["doc_id"] for h in rb if fam_cat in h["categories"]]
        if rb_match:
            basis.append(f"runbook(s) de la famille {fam_cat} retrouvé(s) par le RAG : {', '.join(rb_match)}")
        paired = [i for i, e in eligible.items() if i != err_id and (e["source"] == "config" or
                                                                     any(re.search(p, e["text"]) for p in COMPAT[cand]))]
        if paired:
            basis.append(f"changement apparié dans la fenêtre : {', '.join(paired)}")
    mapped = CLASSIFIER_TO_TYPE.get(label or "")
    disagreement = None
    if mapped and cand and mapped != cand:
        dep_change = any(_families(e["text"], [mapped]) for i, e in eligible.items() if e["source"] in CHANGE_SOURCES)
        disagreement = (f"le classifieur propose {label} ({score}) mais " +
                        ("un changement compatible existe : à garder en concurrence" if dep_change else
                         f"aucun changement de type {mapped} dans la fenêtre : probable erreur hors distribution"))
    if cand and len(basis) >= 2 and err_id:
        status = "NOVEL_FAMILY_CANDIDATE"
        hyp = {"type": cand, "evidence_ids": [err_id] + paired[:3],
               "statement": {"CONFIG_ERROR": "Un changement de configuration (variable, chemin ou secret) a cassé le "
                                             "démarrage du service (suspecté)",
                             "INFRA_OUTAGE": "Une dépendance d'infrastructure est devenue injoignable (suspecté)"}[cand]}
    elif in_catalogue:
        status, hyp = "IN_CATALOGUE", None
    else:
        status, hyp = "NO_NOVEL_FAMILY", None
    return {"status": status, "error_evidence_id": err_id, "classifier": {"label": label, "score": score},
            "catalogue_families": in_catalogue, "candidate_family": cand if status == "NOVEL_FAMILY_CANDIDATE" else None,
            "basis": basis, "classifier_disagreement": disagreement, "runbooks": rb, "proposed_hypothesis": hyp,
            "caveat": "famille hors catalogue = HYPOTHÈSE à scorer et à faire valider par un humain",
            "headline": {"NOVEL_FAMILY_CANDIDATE": f"famille hors catalogue candidate : {cand} ({len(basis)} indices)",
                         "IN_CATALOGUE": f"erreur couverte par le catalogue ({', '.join(in_catalogue)})",
                         "NO_NOVEL_FAMILY": "aucune famille candidate solide : abstention justifiée"}[status]}


IDEA_TOOLS = [build_incident_context, build_causal_graph, recommend_next_evidence, collect_evidence,
              scout_unknown_cause]
