"""Monde SIMULÉ de la plateforme ML vu par A6 : catalogue de services, topologie, télémétrie synthétique.

En production, ces données viendraient de Prometheus (latence, requêtes, erreurs), du feature store
(distributions), de la mémoire d'incidents et de la carte de dépendances. Ici, chaque service a un ÉTAT
(ex. latence « leak_day », budget « at_risk », drift « new_channel ») et les séries sont générées par les
fonctions des démos v3 — les outils A6 appliquent ensuite les vrais modèles (OLS, LSTM, PSI, RF, Poisson, NetworkX).

Scénario par défaut (« story ») cohérent avec A2 : le 15/10, prediction-api a subi INC-042 (conflit
scikit-learn) ; depuis, sa latence monte (fuite mémoire), son budget d'erreur est entamé, le modèle churn-xgb
reçoit une nouvelle population (campagne marketing) et les incidents DEPENDENCY se répètent.
"""
from __future__ import annotations

import os
import random
from dataclasses import dataclass, field
from datetime import date, timedelta

import numpy as np

from a6 import s01_slo_forecast as s01, s02_drift_psi_wasserstein as s02, s03_error_budget as s03
from a6 import s04_recurrence_poisson as s04, s05_cascade_networkx as s05

TODAY = date(2026, 10, 20)

CATALOG = {
    "prediction-api":    {"criticality": "high", "tier": "online", "owner": "team-ml-serving", "model": "churn-xgb",
                          "latency_slo_p95_ms": 300, "availability_slo": 0.999},
    "fraud-api":         {"criticality": "high", "tier": "online", "owner": "team-risk", "model": "fraud-lgbm",
                          "latency_slo_p95_ms": 300, "availability_slo": 0.999},
    "ranking-api":       {"criticality": "medium", "tier": "online", "owner": "team-search", "model": "ranking-lambdamart",
                          "latency_slo_p95_ms": 300, "availability_slo": 0.999},
    "web-checkout":      {"criticality": "business-critical", "tier": "online", "owner": "team-checkout", "model": None,
                          "latency_slo_p95_ms": 300, "availability_slo": 0.999},
    "feature-store":     {"criticality": "high", "tier": "platform", "owner": "team-data-platform", "model": None,
                          "latency_slo_p95_ms": 300, "availability_slo": 0.999},
    "model-registry":    {"criticality": "medium", "tier": "platform", "owner": "team-mlops", "model": None,
                          "latency_slo_p95_ms": 300, "availability_slo": 0.999},
    "training-pipeline": {"criticality": "low", "tier": "batch", "owner": "team-mlops", "model": None,
                          "latency_slo_p95_ms": None, "availability_slo": None},
    "reco-batch":        {"criticality": "low", "tier": "batch", "owner": "team-reco", "model": "reco-als",
                          "latency_slo_p95_ms": None, "availability_slo": None},
    "postgres":          {"criticality": "high", "tier": "infra", "owner": "team-dba", "model": None,
                          "latency_slo_p95_ms": None, "availability_slo": None},
    "redis":             {"criticality": "high", "tier": "infra", "owner": "team-infra", "model": None,
                          "latency_slo_p95_ms": None, "availability_slo": None},
}
EDGES = s05.EDGES + [("feature-store", "ranking-api", 0.5)]
MODEL_TO_SERVICE = {v["model"]: k for k, v in CATALOG.items() if v["model"]}

BUDGET_STATES = {                     # (requêtes, erreurs) sur 30 j, 1 h, 5 min — cf. A6-S03
    "healthy":     s03.SCENARIOS["healthy"],
    "at_risk":     s03.SCENARIOS["dossier_example"],
    "at_risk_low": ((26_000_000, 22_000), (10_000, 40), (850, 3)),
    "fast_burn":   s03.SCENARIOS["fast_burn"],
    "no_traffic":  s03.SCENARIOS["no_traffic"],
}


# Idée B02 — flux de données qui alimentent chaque modèle : contrat de fraîcheur (âge max, minutes) + criticité.
FEEDS = {
    "churn-xgb": [("crm_daily_export", ["tenure_days", "plan_type"], 1500, True),
                  ("sessions_agg_1h", ["sessions_7d", "last_login_days"], 90, True),
                  ("campaign_flags", ["campaign"], 1500, False)],
    "fraud-lgbm": [("orders_stream", ["basket_amount", "items_count"], 15, True),
                   ("account_profile_daily", ["account_age_days"], 1500, True),
                   ("device_reputation", ["device_score"], 360, False)],
    "ranking-lambdamart": [("item_popularity_1h", ["popularity_1h", "ctr_24h"], 90, True),
                           ("inventory_snapshot", ["in_stock"], 60, True),
                           ("user_embeddings_daily", ["user_vec_norm"], 1500, False)],
    "reco-als": [("interactions_daily", ["interactions_30d"], 1500, True)],
}
# Idée B03 — topologie de secours (lecture seule) : région primaire / région de secours.
REGIONS = ("eu-west-1", "eu-central-1")
STATEFUL = {"postgres", "redis", "feature-store", "model-registry"}
RTO_TARGET_MIN = {"business-critical": 15, "high": 30, "medium": 60, "low": 240}


@dataclass
class ServiceState:
    latency: str = "stable"          # stable | degrading | leak_day
    budget: str = "healthy"          # cf. BUDGET_STATES
    drift: str = "stable"            # stable | new_channel | corr_change | small_sample
    recurrence: dict = field(default_factory=dict)   # catégorie → nb d'incidents récents (30 j)
    seed: int = 7
    freshness: str = "fresh"         # fresh | aging | stale_noncritical | stale_critical   (idée B02)
    recovery: str = "ready"          # ready | lagging | stale_drill | no_secondary         (idée B03)


def story_states() -> dict[str, ServiceState]:
    st = {s: ServiceState() for s in CATALOG}
    st["prediction-api"] = ServiceState(latency="leak_day", budget="at_risk", drift="new_channel",
                                        recurrence={"DEPENDENCY": 3})
    st["fraud-api"] = ServiceState(latency="stable", budget="healthy", drift="corr_change", recurrence={"INFRA": 0})
    st["ranking-api"] = ServiceState(latency="stable", budget="healthy", drift="stable", recurrence={"DATA": 1},
                                     freshness="stale_critical")   # tout est vert… sauf des données figées
    st["redis"] = ServiceState(recovery="no_secondary")             # cache non répliqué en région de secours
    st["model-registry"] = ServiceState(recovery="stale_drill")     # exercice de bascule trop ancien
    st["prediction-api"].recovery = "lagging"                       # capacité de secours sous-dimensionnée
    return st


class World:
    def __init__(self, states: dict[str, ServiceState] | None = None, name: str = "story",
                 fast: bool | None = None) -> None:
        self.name = name
        self.states = states or story_states()
        self.fast = (os.getenv("AGENTDEPLOY_FAST") == "1") if fast is None else fast
        self.extra_incidents: list[dict] = []          # mémoire partagée alimentée par A2
        self._cache: dict = {}
        self._history = None

    # ── topologie ────────────────────────────────────────────────────────────────────────
    def graph(self):
        import networkx as nx
        G = nx.DiGraph()
        G.add_weighted_edges_from(EDGES)
        G.add_nodes_from(CATALOG)
        return G

    def neighbours(self, service: str) -> tuple[list[str], list[str]]:
        G = self.graph()
        if service not in G:
            return [], []
        return sorted(G.predecessors(service)), sorted(G.successors(service))

    # ── séries de télémétrie ─────────────────────────────────────────────────────────────
    def latency_series(self, service: str) -> np.ndarray:
        st = self.states.get(service, ServiceState())
        key = ("lat", service, st.latency, st.seed)
        if key not in self._cache:
            if st.latency == "leak_day":
                from a6.s01b_lstm_forecast import make_day
                y = make_day(seed=4 + st.seed % 3)
            else:
                y = s01.make_series("degrading" if st.latency == "degrading" else "stable", seed=st.seed)
            self._cache[key] = y
        return self._cache[key]

    def budget_counters(self, service: str):
        return BUDGET_STATES[self.states.get(service, ServiceState()).budget]

    def drift_data(self, service: str):
        st = self.states.get(service, ServiceState())
        if st.drift == "corr_change":
            return s02.make_corr_drift(seed=11 + st.seed % 5)
        if st.drift == "small_sample":
            return s02.make_data(st.seed, n_prod=50)
        return s02.make_data(st.seed, drift=st.drift == "new_channel")

    def incident_history(self) -> list[dict]:
        """Historique (180 j) : A6-S04 pour le décor + incidents récents imposés par l'état + incidents A2."""
        if self._history is None:
            hist = [h for h in s04.make_history() if date.fromisoformat(h["date"]) < TODAY - timedelta(30)]
            rng = random.Random(sum(s.seed for s in self.states.values()))
            k = 500
            for svc, st in self.states.items():
                for cat, n in st.recurrence.items():
                    for j in range(n):
                        if self.name == "story" and svc == "prediction-api" and cat == "DEPENDENCY" and j == 0:
                            # INC-042 (diagnostiqué par A2 le 15/10) fait partie des incidents récents
                            hist.append({"id": "INC-042", "date": "2026-10-15", "service": svc, "category": cat})
                            continue
                        k += 1
                        d = TODAY - timedelta(days=rng.randint(1, 28))
                        hist.append({"id": f"INC-{k}", "date": d.isoformat(), "service": svc, "category": cat})
            self._history = sorted(hist, key=lambda h: h["date"])
        from agentkit import memory as ltm            # incidents validés par un humain (mémoire persistante)
        persisted = [{"id": v["incident_id"], "date": v["date"], "service": v["service"], "category": v["category"],
                      "validated": True} for v in ltm.validated() if v.get("date")]
        merged = {h["id"]: h for h in self._history + persisted + self.extra_incidents}   # A2 peut republier un incident connu
        return sorted(merged.values(), key=lambda h: h["date"])

    # ── idée B02 : âge des flux de features ────────────────────────────────────────────────
    def feeds(self, service: str) -> list[dict]:
        model = CATALOG.get(service, {}).get("model")
        st = self.states.get(service, ServiceState())
        rng = np.random.default_rng(st.seed * 31 + len(service))
        rows = []
        crit = [i for i, f in enumerate(FEEDS.get(model, [])) if f[3]]
        non = [i for i, f in enumerate(FEEDS.get(model, [])) if not f[3]]
        target = {"aging": crit[:1], "stale_critical": crit[:1], "stale_noncritical": non[:1] or crit[:1]}.get(st.freshness, [])
        for i, (feed, feats, contract, critical) in enumerate(FEEDS.get(model, [])):
            if i in target and st.freshness == "aging":
                ratio = float(rng.uniform(0.85, 0.97))
            elif i in target:
                ratio = float(rng.uniform(3.0, 8.0))
            else:
                ratio = float(rng.uniform(0.15, 0.6))
            frozen = i in target and st.freshness.startswith("stale")
            values = {}
            for f in feats:                          # 200 dernières valeurs servies au modèle
                v = np.full(200, round(float(rng.normal(50, 10)), 2)) if frozen else rng.normal(50, 10, 200).round(2)
                values[f] = v
            rows.append({"feed": feed, "features": feats, "contract_min": contract, "critical": critical,
                         "age_min": round(ratio * contract), "values": values})
        return rows

    # ── idée B03 : profil de reprise (région de secours) ──────────────────────────────────
    def recovery_profile(self, service: str) -> dict:
        st = self.states.get(service, ServiceState())
        tier = CATALOG[service]["tier"]
        prim = {"online": 6, "platform": 3, "infra": 3, "batch": 2}[tier]
        prof = {"service": service, "secondary": st.recovery != "no_secondary", "replicas_primary": prim,
                "replicas_secondary": prim if st.recovery != "lagging" else max(1, prim // 3),
                "last_drill_days": 210 if st.recovery == "stale_drill" else 35, "stateful": service in STATEFUL}
        if service in STATEFUL:
            prof |= {"replication": "async", "lag_s": 120 if st.recovery == "lagging" else 3, "lag_slo_s": 30}
        if not prof["secondary"]:
            prof["replicas_secondary"] = 0
        return prof

    def cached(self, key, fn):
        if key not in self._cache:
            self._cache[key] = fn()
        return self._cache[key]


def resolve_service(name: str) -> str | None:
    n = name.strip().lower()
    if n in CATALOG:
        return n
    if n in MODEL_TO_SERVICE:
        return MODEL_TO_SERVICE[n]
    for s in CATALOG:
        if s.replace("-", "") == n.replace("-", "").replace(" ", ""):
            return s
    return None
