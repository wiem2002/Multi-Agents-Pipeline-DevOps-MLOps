"""Graphe LangGraph de la boucle de remédiation : A2 → A4 (provisoire) → Policy/HITL → A5 (D-043).

    diagnose ─► read_target ─► plan ─► hitl ⏸ ─┬─► authorize ─► execute ─► FIN
       │             │           │             └─► reject ─► FIN
       └─────────────┴───────────┴─► FIN (statut explicite : agent injoignable, aucun plan…)

- ``diagnose`` : vrai A2 (intents ``incident`` puis ``diagnosis``) ;
- ``read_target`` : vrai A5 (intent ``target_state``, lecture seule) ;
- ``plan`` : nœud A4 provisoire, déterministe (``planner.propose``) ;
- ``hitl`` : ``interrupt`` LangGraph — le graphe s'arrête et attend la décision humaine (persistée
  par le checkpointer : survit au redémarrage) ;
- ``authorize`` : Policy émet l'``ApprovedAction`` liée au payload ; ``execute`` : vrai A5.

Entrée facultative (D-045) : une **source** (dépôt Git ou zip, ``orchestrator.sources``) jointe au flux.
Elle n'est qu'un contexte : ``plan`` la compare à la cible (``MATCH`` / ``MISMATCH`` / ``NO_MANIFEST``)
(ou ``UNKNOWN`` si l'index est tronqué) et l'humain voit ce contrôle avant de décider ; elle ne choisit ni
n'élargit jamais la cible.

Aucun LLM dans ce graphe : chaque transition est une règle lisible. Concurrence : un verrou **par
flux** (attente bornée), jamais de verrou global tenu pendant un appel réseau (revue I1 H2).
"""

from __future__ import annotations

import operator
import re
import secrets
import sqlite3
import threading
from collections.abc import Callable
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any, Iterator, TypedDict

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command, interrupt

from a5.clock import Clock

from orchestrator.clients import AgentClient, AgentUnavailableError
from orchestrator.planner import NoPlan, Proposal, lead_hypothesis, propose
from orchestrator.policy import REVIEWER_PATTERN, PolicyStore
from orchestrator.sources import SourceStore

__all__ = [
    "DEFAULT_CATALOG",
    "Deps",
    "FlowBusyError",
    "FlowConflictError",
    "FlowNotFoundError",
    "FlowState",
    "InvalidRequestError",
    "Orchestrator",
    "build_graph",
]

_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")
_REVIEWER = re.compile(REVIEWER_PATTERN)
_DNS = re.compile(r"^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$")
_MAX_ERR = 300
_REFUSED = frozenset({"DENIED", "EXPIRED", "STALE_TARGET"})  # statuts A5 garantis sans mutation (D-002)
_LOCK_WAIT_S = 5.0
DEFAULT_CATALOG: dict[str, dict[str, str]] = {"prediction-api": {"namespace": "mlops", "deployment": "prediction-api"}}


class FlowState(TypedDict, total=False):
    """État du flux ; ``events`` est cumulatif (réducteur ``operator.add``)."""

    flow_id: str
    incident_id: str
    status: str
    incident: dict[str, Any]
    diagnosis: dict[str, Any]
    target: dict[str, str]
    live: dict[str, Any]
    proposal: dict[str, Any]
    no_plan_reason: str
    decision: dict[str, Any]
    approved_action: dict[str, Any]
    a5_status: str
    result: dict[str, Any]
    infra_mode: str
    error: str
    source: dict[str, Any]
    source_check: dict[str, str]
    events: Annotated[list[dict[str, Any]], operator.add]


@dataclass
class Deps:
    """Dépendances injectées dans les nœuds (clients HTTP, Policy, catalogue des services, horloge, sources)."""

    a2: AgentClient
    a5: AgentClient
    policy: PolicyStore
    clock: Clock
    catalog: dict[str, dict[str, str]] = field(default_factory=lambda: dict(DEFAULT_CATALOG))
    sources: SourceStore | None = None


def _short(text: object) -> str:
    """Message d'un agent distant, tronqué avant d'être stocké et affiché."""
    return str(text)[:_MAX_ERR]


def check_source(source: dict[str, Any] | None, target: dict[str, str]) -> dict[str, str] | None:
    """La source déclare-t-elle la cible ? Contrôle d'information seulement : il ne change jamais la cible."""
    if not source:
        return None
    summary = source.get("summary", {})
    index = summary.get("workload_index") or []
    if not index:
        return {"status": "NO_MANIFEST", "detail": "la source ne déclare aucun Deployment/StatefulSet/DaemonSet"}
    ns, name = target["namespace"], target["deployment"]
    if f"{ns}/{name}" in index:
        return {"status": "MATCH", "detail": _short(f"{ns}/{name} déclaré dans la source")}
    if f"*/{name}" in index:  # manifeste sans namespace : appliqué dans le namespace courant
        return {"status": "MATCH", "detail": _short(f"{name} déclaré dans la source (sans namespace explicite)")}
    if summary.get("workload_index_truncated"):
        return {"status": "UNKNOWN", "detail": "trop de workloads dans la source pour conclure : vérifier à la main"}
    return {"status": "MISMATCH",
            "detail": _short(f"la source ne déclare pas {target['namespace']}/{target['deployment']} : "
                             "vérifier qu'il s'agit du bon dépôt avant d'approuver")}


def build_graph(deps: Deps, checkpointer: BaseCheckpointSaver) -> CompiledStateGraph:
    """Compile le graphe avec le checkpointer fourni (SQLite en service, mémoire en test)."""

    def ev(node: str, detail: str) -> list[dict[str, Any]]:
        return [{"at": deps.clock.now().isoformat().replace("+00:00", "Z"), "node": node, "detail": _short(detail)}]

    def diagnose(state: FlowState) -> FlowState:
        iid = state["incident_id"]
        try:
            incident = deps.a2.ask("incident", {"incident_id": iid})
            if incident.get("status") != "OK":
                return {"status": "UNKNOWN_INCIDENT", "events": ev("diagnose", f"A2 ne connaît pas {iid}")}
            diag = deps.a2.ask("diagnosis", {"incident_id": iid})
        except AgentUnavailableError as exc:
            return {"status": "A2_UNAVAILABLE", "error": _short(exc), "events": ev("diagnose", str(exc))}
        report = diag.get("report")
        if not isinstance(report, dict):
            return {"status": "NO_DIAGNOSIS", "incident": incident, "events": ev("diagnose", "aucun diagnostic A2")}
        return {
            "status": "DIAGNOSED",
            "incident": incident,
            "diagnosis": report,
            "events": ev("diagnose", f"A2 : diagnostic {diag.get('status')} pour {iid}"),
        }

    def read_target(state: FlowState) -> FlowState:
        service = state["incident"].get("service")
        env = state["incident"].get("environment")
        entry = deps.catalog.get(service) if isinstance(service, str) else None
        if entry is None:
            return {"status": "UNKNOWN_SERVICE", "events": ev("read_target", f"service {service!s} absent du catalogue")}
        if not isinstance(env, str) or not _DNS.fullmatch(env):
            return {"status": "INVALID_TARGET", "events": ev("read_target", "environnement A2 invalide")}
        target = {"env": env, "namespace": entry["namespace"], "deployment": entry["deployment"]}
        try:
            res = deps.a5.ask("target_state", target)
        except AgentUnavailableError as exc:
            return {"status": "A5_UNAVAILABLE", "target": target, "error": _short(exc),
                    "events": ev("read_target", str(exc))}
        if res.get("status") != "OK" or not isinstance(res.get("target_state"), dict):
            return {"status": "TARGET_UNAVAILABLE", "target": target,
                    "events": ev("read_target", f"A5 : {res.get('status')}")}
        live = res["target_state"]
        return {
            "status": "TARGET_READ",
            "target": target,
            "live": live,
            "infra_mode": _short(res.get("infra_mode")),
            "events": ev("read_target", f"A5 : {target['deployment']} en {live.get('revision')} ({res.get('infra_mode')})"),
        }

    def already_acted(state: FlowState) -> str | None:
        """Raison d'escalade si un AUTRE flux a (peut-être) déjà modifié la cible pour cet incident."""
        others = [r for r in deps.policy.executions_for(state["incident_id"]) if r["flow_id"] != state["flow_id"]]
        if not others:
            return None
        last = others[-1]
        what = (f"{last['before_rev']} → {last['after_rev']}" if last["before_rev"] and last["after_rev"]
                else "effet incertain")
        return (f"une action a déjà été appliquée pour cet incident (flux {last['flow_id']}, {last['outcome']}, "
                f"{what}) : escalade humaine")

    def plan(state: FlowState) -> FlowState:
        # Un incident déjà traité (ou peut-être traité) ne reçoit plus de plan automatique : A2 peut le voir
        # encore ouvert après une remédiation, et revenir une révision de plus serait une erreur (I1, D-043).
        check = check_source(state.get("source"), state["target"])
        extra: FlowState = {} if check is None else {"source_check": check}
        src_ev = [] if check is None else ev("plan", f"source {check['status']} : {check['detail']}")
        if (reason := already_acted(state)) is not None:
            return {**extra, "status": "NO_PLAN", "no_plan_reason": reason, "events": src_ev + ev("plan", reason)}
        res = propose(state["diagnosis"], state["live"], flow_id=state["flow_id"], incident_id=state["incident_id"],
                      expected_target=state["target"])
        if isinstance(res, NoPlan):
            return {**extra, "status": "NO_PLAN", "no_plan_reason": res.reason, "events": src_ev + ev("plan", res.reason)}
        return {
            **extra,
            "status": "AWAITING_HUMAN",
            "proposal": res.model_dump(),
            "events": src_ev + ev("plan", f"A4 provisoire : {res.rationale} En attente de décision humaine."),
        }

    def hitl(state: FlowState) -> FlowState:
        decision = interrupt({"kind": "approval_required", "proposal": state["proposal"]})
        valid = (
            isinstance(decision, dict)
            and isinstance(decision.get("approve"), bool)
            and isinstance(decision.get("reviewer"), str)
            and bool(_REVIEWER.fullmatch(decision["reviewer"]))
        )
        if not valid:  # fail closed : une décision illisible vaut refus
            decision = {"approve": False, "reviewer": "orchestrator", "comment": "décision illisible"}
        verb = "approuvé" if decision["approve"] else "rejeté"
        return {
            "decision": {"approve": decision["approve"], "reviewer": decision["reviewer"],
                         "comment": str(decision.get("comment", ""))[:500]},
            "events": ev("hitl", f"{verb} par {decision['reviewer']}"),
        }

    def reject(state: FlowState) -> FlowState:
        d = state["decision"]
        try:
            deps.policy.reject(Proposal(**state["proposal"]), approver=d["reviewer"], comment=d["comment"])
        except (PermissionError, ValueError) as exc:
            return {"status": "POLICY_ERROR", "error": _short(exc), "events": ev("reject", str(exc))}
        return {"status": "REJECTED", "events": ev("reject", "aucune action : rejet humain enregistré par Policy")}

    def authorize(state: FlowState) -> FlowState:
        # Revérifié juste avant d'autoriser : un autre flux du même incident a pu agir pendant l'attente humaine.
        if (reason := already_acted(state)) is not None:
            return {"status": "POLICY_ERROR", "error": _short(reason), "events": ev("authorize", reason)}
        try:
            action = deps.policy.approve(Proposal(**state["proposal"]), approver=state["decision"]["reviewer"])
        except (PermissionError, ValueError) as exc:
            return {"status": "POLICY_ERROR", "error": _short(exc), "events": ev("authorize", str(exc))}
        return {
            "status": "AUTHORIZED",
            "approved_action": action,
            "events": ev("authorize", f"Policy : {action['approval_ref']} jusqu'à {action['approval_expires_at']}"),
        }

    def record(state: FlowState, outcome: str, before: object = None, after: object = None) -> None:
        deps.policy.record_execution(
            flow_id=state["flow_id"], incident_id=state["incident_id"], outcome=outcome,
            before_rev=before if isinstance(before, str) else None, after_rev=after if isinstance(after, str) else None,
        )

    def execute(state: FlowState) -> FlowState:
        try:
            res = deps.a5.ask("execute", state["approved_action"])
        except AgentUnavailableError as exc:
            # A5 a pu agir : relancer la même action est sûr (idempotence A5), jamais une autre.
            record(state, "A5_UNCERTAIN")
            return {"status": "A5_UNCERTAIN", "error": _short(exc), "events": ev("execute", f"{exc} — relance possible")}
        if res.get("status") == "ERROR":  # erreur interne A5 : effet possible → incertain, rejouable
            record(state, "A5_UNCERTAIN")
            return {"status": "A5_UNCERTAIN", "error": _short(res.get("error")),
                    "events": ev("execute", "A5 : erreur interne — relance possible")}
        if not isinstance(res.get("result"), dict):
            return {"status": "A5_ERROR", "error": _short(res.get("error")),
                    "events": ev("execute", f"A5 : {res.get('status')}")}
        result = res["result"]
        # Tout résultat qui n'est pas un refus net (aucune mutation) est inscrit : révision changée, échec,
        # escalade ou état inconnu peuvent tous avoir touché la cible.
        if result.get("status") not in _REFUSED:
            record(state, str(result.get("status")), result.get("before_revision"), result.get("after_revision"))
        return {
            "status": "DONE",
            "a5_status": _short(result.get("status")),
            "result": result,
            "infra_mode": _short(res.get("infra_mode")),
            "events": ev("execute", f"A5 : {result.get('status')} (verdict {result.get('verdict')}, {res.get('infra_mode')})"),
        }

    def when(expected: str, nxt: str) -> Callable[[FlowState], str]:
        return lambda s: nxt if s.get("status") == expected else END

    g = StateGraph(FlowState)
    for name, fn in (("diagnose", diagnose), ("read_target", read_target), ("plan", plan), ("hitl", hitl),
                     ("reject", reject), ("authorize", authorize), ("execute", execute)):
        g.add_node(name, fn)
    g.add_edge(START, "diagnose")
    g.add_conditional_edges("diagnose", when("DIAGNOSED", "read_target"), ["read_target", END])
    g.add_conditional_edges("read_target", when("TARGET_READ", "plan"), ["plan", END])
    g.add_conditional_edges("plan", when("AWAITING_HUMAN", "hitl"), ["hitl", END])
    g.add_conditional_edges("hitl", lambda s: "authorize" if s["decision"]["approve"] else "reject", ["authorize", "reject"])
    g.add_edge("reject", END)
    g.add_conditional_edges("authorize", when("AUTHORIZED", "execute"), ["execute", END])
    g.add_edge("execute", END)
    return g.compile(checkpointer=checkpointer)


class InvalidRequestError(ValueError):
    """Entrée refusée ; le message est sûr à renvoyer tel quel au client."""


class FlowNotFoundError(LookupError):
    """Flux inconnu."""


class FlowConflictError(Exception):
    """Opération impossible dans l'état courant du flux (ex. décision alors qu'aucune n'est attendue)."""


class FlowBusyError(FlowConflictError):
    """Le flux est déjà en cours de traitement (verrou non obtenu dans le délai)."""


class Orchestrator:
    """Façade du graphe : démarrer, décider, relancer, consulter (un appel au graphe à la fois **par flux**)."""

    def __init__(self, deps: Deps, checkpointer: BaseCheckpointSaver, index_path: Path) -> None:
        self.deps = deps
        self.graph = build_graph(deps, checkpointer)
        self._locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()
        self._index = Path(index_path)
        self._index.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self._index)) as conn, conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS flows (thread_id TEXT PRIMARY KEY, incident_id TEXT NOT NULL,"
                " created_at TEXT NOT NULL)"
            )

    @staticmethod
    def _cfg(thread_id: str) -> dict[str, Any]:
        return {"configurable": {"thread_id": thread_id}}

    @contextmanager
    def _flow_lock(self, thread_id: str) -> Iterator[None]:
        with self._locks_guard:
            lock = self._locks.setdefault(thread_id, threading.Lock())
        if not lock.acquire(timeout=_LOCK_WAIT_S):
            raise FlowBusyError("flux déjà en cours de traitement, réessayer plus tard")
        try:
            yield
        finally:
            lock.release()

    def start(self, incident_id: str, source_id: str | None = None) -> dict[str, Any]:
        if not isinstance(incident_id, str) or not _ID.fullmatch(incident_id):
            raise InvalidRequestError("incident_id invalide")
        initial: FlowState = {}
        if source_id is not None:
            source = self.deps.sources.get(source_id) if self.deps.sources is not None else None
            if source is None:
                raise InvalidRequestError("source inconnue")
            initial["source"] = source
        thread_id = f"flow-{incident_id}-{secrets.token_hex(4)}"
        with self._flow_lock(thread_id):
            # Indexé avant l'exécution : un flux interrompu par une panne reste retrouvable.
            with closing(sqlite3.connect(self._index)) as conn, conn:
                conn.execute(
                    "INSERT INTO flows (thread_id, incident_id, created_at) VALUES (?, ?, ?)",
                    (thread_id, incident_id, self.deps.clock.now().isoformat()),
                )
            self.graph.invoke({**initial, "flow_id": thread_id, "incident_id": incident_id, "events": []},
                              self._cfg(thread_id))
        return self._require(thread_id)

    def _awaiting(self, thread_id: str) -> bool:
        snap = self.graph.get_state(self._cfg(thread_id))
        return any(t.interrupts for t in snap.tasks)

    def _require(self, thread_id: str) -> dict[str, Any]:
        view = self.view(thread_id)
        if view is None:
            raise FlowNotFoundError("flux inconnu")
        return view

    def decide(self, thread_id: str, *, approve: bool, reviewer: str, comment: str = "") -> dict[str, Any]:
        self._require(thread_id)
        with self._flow_lock(thread_id):
            if not self._awaiting(thread_id):
                raise FlowConflictError("aucune décision humaine attendue sur ce flux")
            resume = {"approve": approve, "reviewer": reviewer, "comment": comment}
            self.graph.invoke(Command(resume=resume), self._cfg(thread_id))
        return self._require(thread_id)

    def retry(self, thread_id: str, *, requested_by: str = "operator") -> dict[str, Any]:
        """Relance l'exécution **de la même** ``ApprovedAction`` après un résultat A5 incertain."""
        self._require(thread_id)
        with self._flow_lock(thread_id):
            if self._require(thread_id)["status"] != "A5_UNCERTAIN":
                raise FlowConflictError("relance possible seulement après un résultat A5 incertain")
            now = self.deps.clock.now().isoformat().replace("+00:00", "Z")
            event = {"at": now, "node": "retry", "detail": _short(f"relance de la même action demandée par {requested_by}")}
            self.graph.update_state(self._cfg(thread_id), {"status": "AUTHORIZED", "error": "", "events": [event]},
                                    as_node="authorize")
            self.graph.invoke(None, self._cfg(thread_id))
        return self._require(thread_id)

    def view(self, thread_id: str) -> dict[str, Any] | None:
        snap = self.graph.get_state(self._cfg(thread_id))
        values = dict(snap.values or {})
        if not values:
            return None
        awaiting = any(t.interrupts for t in snap.tasks)
        incident = values.get("incident") or {}
        diagnosis = values.get("diagnosis") or {}
        source = values.get("source") or {}
        return {
            "thread_id": thread_id,
            "incident_id": values.get("incident_id"),
            "source_id": source.get("source_id"),
            "source": source or None,
            "source_check": values.get("source_check"),
            "status": values.get("status"),
            "awaiting_human": awaiting,
            "service": incident.get("service"),
            "environment": incident.get("environment"),
            # Provenance des entrées : A2 signale ses incidents simulés ; jamais masqué.
            "a2_incident_simulated": incident.get("simulated"),
            "a2_limits": diagnosis.get("limits"),
            # Même hypothèse que celle qui fonde la proposition (aucune si ex aequo).
            "lead_hypothesis": lead_hypothesis(diagnosis),
            "target": values.get("target"),
            "live_revision": (values.get("live") or {}).get("revision"),
            "proposal": values.get("proposal"),
            "no_plan_reason": values.get("no_plan_reason"),
            "decision": values.get("decision"),
            "approval_ref": (values.get("approved_action") or {}).get("approval_ref"),
            "a5_status": values.get("a5_status"),
            "result": values.get("result"),
            "infra_mode": values.get("infra_mode"),
            "error": values.get("error") or None,
            "events": values.get("events", []),
        }

    def list_flows(self) -> list[dict[str, Any]]:
        with closing(sqlite3.connect(self._index)) as conn:
            tids = [r[0] for r in conn.execute("SELECT thread_id FROM flows ORDER BY rowid DESC LIMIT 50")]
        rows = []
        for tid in tids:
            v = self.view(tid)
            if v is not None:
                rows.append({k: v[k] for k in ("thread_id", "incident_id", "source_id", "status", "awaiting_human",
                                               "a5_status", "infra_mode")})
        return rows
