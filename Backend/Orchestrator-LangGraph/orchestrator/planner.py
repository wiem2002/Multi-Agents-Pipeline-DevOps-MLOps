"""Nœud A4 **provisoire** (en attendant le vrai agent A4 — D-043).

Table déterministe, sans LLM : ``DiagnosisReport`` de A2 + état live lu par A5 → proposition de
rollback vers la révision précédente, ou ``NoPlan`` (escalade humaine). Ce module **ne calcule pas
de risque** (rôle de A4) : la proposition le dit explicitement. Il sera remplacé par un appel HTTP
au vrai A4 sans rien changer côté A5.

Familles prises en charge : ``CODE_REGRESSION`` et ``DEPENDENCY_CONFLICT`` (le dernier déploiement
a introduit le défaut → revenir à la révision précédente, digest épinglé). Toute autre famille,
notamment ``CONFIG_ERROR`` (un rollback ne corrige pas un secret renommé), n'a aucun plan automatique.

Recoupements (revue sécurité I1 M4) : l'incident du rapport doit être celui du flux, et la cible lue
par A5 celle du catalogue. L'identifiant de proposition est propre au flux (revue I1 H3) : un rejet ou
une autorisation expirée ne bloque jamais un flux suivant sur le même incident.
"""

from __future__ import annotations

import math
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

__all__ = ["MIN_SUPPORT", "ROLLBACK_FAMILIES", "NoPlan", "Proposal", "lead_hypothesis", "propose"]

ROLLBACK_FAMILIES = frozenset({"CODE_REGRESSION", "DEPENDENCY_CONFLICT"})
MIN_SUPPORT = 0.5
MAX_DURATION_S = 120
SLO_TARGETS: dict[str, int | float] = {"max_error_rate": 0.01, "max_p95_ms": 500}


class Proposal(BaseModel):
    """``ActionProposal`` minimale (rollback) soumise à la porte Policy/HITL."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    proposal_id: str
    source: str = "A4-PROVISIONAL"
    incident_id: str
    hypothesis_type: str
    support_share: float
    rationale: str
    risk: str = "non calculé (A4 absent : nœud provisoire)"
    action_type: str = "ROLLBACK_DEPLOYMENT"
    playbook_id: str = "rollback_deployment"
    target: dict[str, str]
    expected_current_revision: str
    rollback_revision: str
    rollback_digest: str
    expected_uid: str
    expected_resource_version: str
    scope: dict[str, Any]
    max_duration_s: int = MAX_DURATION_S
    # max_p95_ms reste un entier (contrat A5 strict)
    slo_targets: dict[str, int | float] = Field(default_factory=lambda: dict(SLO_TARGETS))


class NoPlan(BaseModel):
    """Aucun plan automatique : la raison est affichée à l'humain."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    reason: str


def lead_hypothesis(report: object) -> dict[str, Any] | None:
    """Hypothèse de rang minimal ; absente, mal formée ou **ex aequo** → ``None`` (rien d'ambigu)."""
    if not isinstance(report, dict):
        return None
    hyps = report.get("hypotheses")
    if not isinstance(hyps, list) or not hyps or not all(isinstance(h, dict) for h in hyps):
        return None
    ranked = [h for h in hyps if isinstance(h.get("rank"), int) and not isinstance(h.get("rank"), bool)]
    if not ranked:
        return None
    best = min(h["rank"] for h in ranked)
    leads = [h for h in ranked if h["rank"] == best]
    return leads[0] if len(leads) == 1 else None


def _share(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        return None
    return float(value) if 0.0 <= value <= 1.0 else None


def propose(
    report: dict[str, Any],
    live: dict[str, Any],
    *,
    flow_id: str,
    incident_id: str,
    expected_target: dict[str, str],
) -> Proposal | NoPlan:
    """Proposition déterministe ; toute donnée manquante, ambiguë ou incohérente → ``NoPlan``."""
    if not isinstance(report, dict) or not isinstance(live, dict):
        return NoPlan(reason="diagnostic ou état de la cible illisible")
    if report.get("incident_id") != incident_id:
        return NoPlan(reason="le diagnostic A2 porte sur un autre incident que ce flux")
    lead = lead_hypothesis(report)
    if lead is None:
        return NoPlan(reason="aucune hypothèse de tête exploitable (absente ou ex aequo) : escalade humaine")
    htype = lead.get("type")
    if htype not in ROLLBACK_FAMILIES:
        return NoPlan(reason=f"famille {str(htype)[:40]} : aucun playbook automatique, escalade humaine")
    share = _share(lead.get("support_share"))
    if share is None or share < MIN_SUPPORT:
        return NoPlan(reason=f"soutien de l'hypothèse insuffisant (< {MIN_SUPPORT}) : escalade humaine")
    if report.get("service_id") != live.get("deployment"):
        return NoPlan(reason="le service diagnostiqué ne correspond pas à la cible lue par A5")
    where = {k: live.get(k) for k in ("env", "namespace", "deployment")}
    if where != expected_target:
        return NoPlan(reason="la cible lue par A5 ne correspond pas à la cible demandée")

    current = live.get("revision")
    revisions = live.get("available_revisions")
    digests = live.get("revision_digests")
    uid, rv = live.get("uid"), live.get("resource_version")
    if not (isinstance(revisions, list) and isinstance(digests, dict) and isinstance(uid, str) and isinstance(rv, str)):
        return NoPlan(reason="état de la cible incomplet (révisions, digests, uid ou resourceVersion)")
    if current not in revisions or revisions.index(current) == 0:
        return NoPlan(reason="aucune révision antérieure connue vers laquelle revenir")
    previous = revisions[revisions.index(current) - 1]
    digest = digests.get(previous)
    if not isinstance(digest, str):
        return NoPlan(reason="digest de la révision précédente inconnu : rollback non épinglable")

    try:
        return Proposal(
            proposal_id=f"PROP-{flow_id}",
            incident_id=incident_id,
            hypothesis_type=htype,
            support_share=share,
            rationale=f"{htype} (soutien {share:.2f}) : revenir de {current} à {previous}, digest épinglé.",
            target={**expected_target, "revision": previous},
            expected_current_revision=current,
            rollback_revision=previous,
            rollback_digest=digest,
            expected_uid=uid,
            expected_resource_version=rv,
            scope={"envs": [expected_target["env"]], "namespaces": [expected_target["namespace"]], "max_targets": 1},
        )
    except ValidationError:
        return NoPlan(reason="état de la cible mal typé (révision ou digest non textuel)")
