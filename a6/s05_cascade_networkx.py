"""A6-S05 — Prévision du risque de panne en cascade (graphe NetworkX + propagation noisy-OR).

INPUT  : graphe orienté des dépendances (arc A → B = « B dépend de A »), poids = criticité du lien
         (probabilité que la panne de A dégrade B), service en panne signalé par A1
CODE   : 1. nx.descendants(G, source) = services exposés en aval
         2. propagation en ordre topologique (noisy-OR) :
              risque(B) = 1 − Π_{parents A} (1 − risque(A) × poids(A→B))
         3. chemin le plus probable (Dijkstra sur −log(poids)) comme évidence topologique
         if/else : service inconnu → UNKNOWN_TOPOLOGY ; pas de descendant → NO_CASCADE ; graphe cyclique → erreur
OUTPUT : CascadeRiskReport {services à risque classés, risque, chemin, criticité}

Pourquoi un graphe et pas un modèle ML ? Les pannes en cascade sont rares (peu de données
d'apprentissage) mais la topologie est connue : un modèle structurel est explicable et testable.
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

import networkx as nx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import OUT, AgentMessage, banner, save  # noqa: E402

RISK_TAU = 0.30

# Topologie SYNTHÉTIQUE de la plateforme ML (arc = "est utilisé par")
EDGES = [
    ("postgres", "feature-store", 0.9),
    ("redis", "feature-store", 0.7),
    ("feature-store", "prediction-api", 0.85),
    ("feature-store", "fraud-api", 0.8),
    ("feature-store", "training-pipeline", 0.4),
    ("model-registry", "prediction-api", 0.3),
    ("model-registry", "fraud-api", 0.3),
    ("prediction-api", "web-checkout", 0.6),
    ("fraud-api", "web-checkout", 0.5),
    ("prediction-api", "reco-batch", 0.2),
]
CRITICALITY = {"web-checkout": "business-critical", "fraud-api": "high", "prediction-api": "high",
               "training-pipeline": "low", "reco-batch": "low"}


def build_graph() -> nx.DiGraph:
    G = nx.DiGraph()
    G.add_weighted_edges_from(EDGES)
    return G


def cascade_risk(G: nx.DiGraph, failed: str, p_fail: float = 1.0) -> AgentMessage:
    model = "NetworkX DiGraph · descendants + propagation noisy-OR en ordre topologique · Dijkstra(−log w)"

    def msg(status, **payload):
        return AgentMessage(source_agent="A6", idea_id="A6-S05", message_type="CascadeRiskReport",
                            input_id=failed, status=status, model=model, payload=payload)

    if not G.has_node(failed):                                                  # ── if/else n°1
        return msg("UNKNOWN_TOPOLOGY", reason=f"'{failed}' absent du graphe de dépendances")
    if not nx.is_directed_acyclic_graph(G):
        return msg("ERROR", reason="graphe cyclique : orientation des arcs à documenter")
    impacted = nx.descendants(G, failed)
    if not impacted:                                                            # ── if/else n°2
        return msg("NO_CASCADE", reason="aucun service ne dépend de ce service", at_risk_services=[])

    risk = {failed: p_fail}
    for node in nx.topological_sort(G):
        if node == failed or node not in impacted:
            continue
        survive = 1.0
        for parent in G.predecessors(node):
            survive *= 1 - risk.get(parent, 0.0) * G[parent][node]["weight"]
        risk[node] = 1 - survive

    H = G.copy()
    for u, v, d in H.edges(data=True):
        d["cost"] = -math.log(d["weight"])
    ranked = []
    for node in sorted(impacted, key=lambda n: risk[n], reverse=True):
        path = nx.dijkstra_path(H, failed, node, weight="cost")
        ranked.append({"service": node, "risk": round(risk[node], 3), "criticality": CRITICALITY.get(node, "n/a"),
                       "path": " → ".join(path), "hops": len(path) - 1,
                       "flag": "AT_RISK" if risk[node] >= RISK_TAU else "WATCH"})
    return msg("CASCADE_SUSPECTED", failed_service=failed, p_fail_source=p_fail, at_risk_services=ranked,
               edge_semantics="A → B : B dépend de A ; poids = P(dégradation de B | panne de A), à valider avec les équipes",
               action="aucune — rapport transmis à l'orchestrateur / A4",
               limits="dépendance ≠ panne certaine ; poids estimés, pas appris")


def plot(G: nx.DiGraph, m: AgentMessage) -> Path:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    risk = {d["service"]: d["risk"] for d in m.payload.get("at_risk_services", [])}
    risk[m.input_id] = 1.0
    layers = {n: 0 for n in G}
    for n in nx.topological_sort(G):
        for s in G.successors(n):
            layers[s] = max(layers[s], layers[n] + 1)
    nx.set_node_attributes(G, layers, "layer")
    pos = nx.multipartite_layout(G, subset_key="layer")
    cmap = plt.get_cmap("OrRd")
    colors = ["#c53030" if n == m.input_id else cmap(0.15 + 0.75 * risk.get(n, 0)) if n in risk else "#e2e8f0"
              for n in G]
    fig, ax = plt.subplots(figsize=(10, 4.2))
    nx.draw_networkx_edges(G, pos, ax=ax, arrows=True, edge_color="#a0aec0", arrowsize=12,
                           width=[1 + 2 * d["weight"] for *_, d in G.edges(data=True)], node_size=2600)
    nx.draw_networkx_nodes(G, pos, ax=ax, node_color=colors, node_size=2600, edgecolors="#4a5568")
    nx.draw_networkx_labels(G, pos, ax=ax, font_size=7,
                            labels={n: f"{n}\n{risk[n]:.2f}" if n in risk else n for n in G})
    ax.set_title(f"Panne de {m.input_id} : risque propagé (rouge = source)", fontsize=10)
    ax.axis("off")
    fig.tight_layout()
    path = OUT / "A6-S05_cascade.png"
    fig.savefig(path, dpi=130)
    plt.close(fig)
    return path


def main() -> dict:
    banner("A6-S05 · Risque de panne en cascade (NetworkX)")
    G, out = build_graph(), {}
    for svc in ["feature-store", "reco-batch", "kafka"]:
        m = cascade_risk(G, svc)
        save(m, f"A6-S05_{svc}")
        print(f"\n[panne de {svc}] → {m.status}")
        for d in m.payload.get("at_risk_services", []):
            print(f"   {d['flag']:<8} {d['service']:<18} risque={d['risk']:<6} ({d['criticality']}) via {d['path']}")
        if m.payload.get("reason"):
            print(f"   {m.payload['reason']}")
        out[svc] = m
    print(f"\nGraphique : {plot(G, out['feature-store'])}")
    return out


if __name__ == "__main__":
    main()
