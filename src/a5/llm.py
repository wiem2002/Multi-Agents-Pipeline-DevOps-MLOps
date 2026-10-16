"""LLM conseiller d'A5 (D-039) : choix borné du canary et rapport d'incident.

Règle n° 3 : aucun LLM ne déclenche, n'élargit ni ne valide une mutation. Le LLM peut seulement
conseiller (``CONTINUE`` / ``PAUSE`` d'un palier déjà jugé sain), expliquer (rapport), ou rendre une
décision **plus prudente**. Le prompt du canary ne contient **que des nombres** (aucun texte externe :
pas d'injection possible) ; la réponse est un JSON strict validé par Pydantic ; toute sortie invalide,
absente ou en erreur → la décision déterministe s'applique. Aucun appel réseau ici : le vrai modèle
vit dans ``a5.adapters.hf_llm`` (import paresseux).
"""

from __future__ import annotations

import json
import random
from typing import Annotated, Literal, Protocol, Self

from pydantic import Field, StrictInt, ValidationError

from a5.health import MIN_REQUESTS
from a5.schemas import (
    ActionResult,
    ContractModel,
    IdStr,
    OperationStatus,
    ReasonCode,
    RecoveryVerdict,
)

__all__ = [
    "CanaryAdvice",
    "CanaryContext",
    "FakeLlmAdvisor",
    "IncidentReport",
    "LlmAdvisor",
    "ReportContext",
    "build_canary_dataset",
    "canary_prompt",
    "label_canary",
    "parse_canary_advice",
    "report_prompt",
    "template_report",
]

Ratio = Annotated[float, Field(ge=0.0, le=1.0, allow_inf_nan=False)]
Millis = Annotated[float, Field(ge=0.0, allow_inf_nan=False)]
Percent = Annotated[StrictInt, Field(ge=1, le=100)]
CanaryDecisionWord = Literal["CONTINUE", "PAUSE"]
_MARGIN = 0.8
"""Politique prudente : PAUSE dès 80 % d'un seuil SLO (étiquette d'entraînement)."""


class CanaryContext(ContractModel):
    """Contexte d'un palier canary sain : **uniquement des nombres** (aucun texte externe dans le prompt)."""

    step_percent: Percent
    next_percent: Percent
    monitor_sec: StrictInt = Field(ge=1)
    samples: StrictInt = Field(ge=0)
    requests: StrictInt = Field(ge=0)
    error_rate: Ratio
    p95_ms: Millis
    max_error_rate: Ratio
    max_p95_ms: Annotated[float, Field(gt=0.0, allow_inf_nan=False)]


class CanaryAdvice(ContractModel):
    """Conseil borné : continuer ou mettre en pause (jamais abandonner, compenser ni promouvoir)."""

    decision: CanaryDecisionWord
    rationale: Annotated[str, Field(max_length=300)]


class ReportContext(ContractModel):
    """Contexte du rapport : codes et identifiants d'un ``ActionResult`` (jamais de paramètres d'action)."""

    action_id: IdStr
    status: OperationStatus
    reason_code: ReasonCode | None = None
    verdict: RecoveryVerdict | None = None
    before_revision: IdStr | None = None
    after_revision: IdStr | None = None
    evidence_ids: tuple[IdStr, ...] = Field(default=(), max_length=64)

    @classmethod
    def from_result(cls, result: ActionResult) -> Self:
        return cls(
            action_id=result.action_id,
            status=result.status,
            reason_code=result.reason_code,
            verdict=result.verdict,
            before_revision=result.before_revision,
            after_revision=result.after_revision,
            evidence_ids=result.evidence_ids,
        )


class IncidentReport(ContractModel):
    """Rapport destiné aux humains et aux autres agents ; ``source`` dit s'il vient du LLM ou du gabarit."""

    text: Annotated[str, Field(min_length=1, max_length=2000)]
    source: Literal["LLM", "TEMPLATE"]


class LlmAdvisor(Protocol):
    """Port du LLM conseiller."""

    def advise_canary(self, ctx: CanaryContext) -> CanaryAdvice: ...

    def write_report(self, ctx: ReportContext) -> str: ...


class FakeLlmAdvisor:
    """Faux LLM déterministe (tests) : décision fixe, panne simulée, ou sortie brute analysée comme un vrai modèle."""

    def __init__(
        self,
        decision: CanaryDecisionWord = "CONTINUE",
        *,
        fail: bool = False,
        raw: str | None = None,
        report: str = "Rapport simulé.",
    ) -> None:
        self.decision = decision
        self.fail = fail
        self.raw = raw
        self.report = report
        self.calls: list[str] = []

    def advise_canary(self, ctx: CanaryContext) -> CanaryAdvice | None:
        self.calls.append("advise_canary")
        if self.fail:
            raise RuntimeError("LLM simulé hors service")
        if self.raw is not None:
            return parse_canary_advice(self.raw)
        return CanaryAdvice(decision=self.decision, rationale="décision simulée")

    def write_report(self, ctx: ReportContext) -> str:
        self.calls.append("write_report")
        return self.report


# --------------------------------------------------------------------------- prompts
_CANARY_INSTRUCTION = (
    "Tu es le conseiller prudent d'un agent qui déploie un canary. Le palier courant a déjà passé les garde-fous "
    "automatiques. Décide seulement s'il faut CONTINUE (passer au palier suivant) ou PAUSE (s'arrêter pour une "
    "revue humaine). Choisis PAUSE si un ratio de seuil vaut au moins 0.8 ou si le ratio de volume est "
    "inférieur à 1, sinon CONTINUE. Réponds uniquement par un objet JSON : "
    '{"decision": "CONTINUE" ou "PAUSE", "rationale": "une phrase courte"}.'
)


def canary_prompt(ctx: CanaryContext) -> str:
    """Prompt déterministe : consigne fixe + nombres du contexte (rien d'autre)."""
    return (
        f"{_CANARY_INSTRUCTION}\n"
        f"Palier courant (%) : {ctx.step_percent}\n"
        f"Palier suivant (%) : {ctx.next_percent}\n"
        f"Durée d'observation (s) : {ctx.monitor_sec}\n"
        f"Échantillons : {ctx.samples}\n"
        f"Requêtes : {ctx.requests}\n"
        f"Taux d'erreur : {ctx.error_rate}\n"
        f"Taux d'erreur maximal (SLO) : {ctx.max_error_rate}\n"
        f"Latence p95 (ms) : {ctx.p95_ms}\n"
        f"Latence p95 maximale (SLO, ms) : {ctx.max_p95_ms}\n"
        # Ratios précalculés (toujours des nombres) : PAUSE si un ratio de seuil ≥ 0.8 ou si volume < 1.
        f"Ratio erreur / seuil : {ctx.error_rate / ctx.max_error_rate if ctx.max_error_rate else 1.0:.3f}\n"
        f"Ratio latence / seuil : {ctx.p95_ms / ctx.max_p95_ms:.3f}\n"
        f"Ratio volume / minimum : {ctx.requests / (2 * MIN_REQUESTS):.3f}\n"
    )


def report_prompt(ctx: ReportContext) -> str:
    """Prompt déterministe du rapport : codes et identifiants seulement."""
    return (
        "Rédige en français, en 3 à 5 phrases factuelles, le rapport d'une opération de remédiation. "
        "N'invente rien : appuie-toi uniquement sur les champs suivants.\n"
        f"Action : {ctx.action_id}\n"
        f"Statut : {ctx.status.value}\n"
        f"Motif : {ctx.reason_code.value if ctx.reason_code else 'aucun'}\n"
        f"Verdict : {ctx.verdict.value if ctx.verdict else 'aucun'}\n"
        f"Révision avant : {ctx.before_revision or 'inconnue'}\n"
        f"Révision après : {ctx.after_revision or 'inconnue'}\n"
        f"Preuves : {', '.join(ctx.evidence_ids) or 'aucune'}\n"
    )


def template_report(ctx: ReportContext) -> str:
    """Rapport de repli déterministe, sans LLM."""
    reason = f", motif {ctx.reason_code.value}" if ctx.reason_code else ""
    verdict = f", verdict {ctx.verdict.value}" if ctx.verdict else ""
    revisions = (
        f" Révision : {ctx.before_revision or 'inconnue'} → {ctx.after_revision or 'inconnue'}."
        if ctx.before_revision or ctx.after_revision
        else ""
    )
    evidence = ", ".join(ctx.evidence_ids) or "aucune"
    text = f"Action {ctx.action_id} : statut {ctx.status.value}{reason}{verdict}.{revisions} Preuves : {evidence}."
    return text[:2000]


# --------------------------------------------------------------------------- analyse stricte
def _no_duplicates(pairs: list[tuple[str, object]]) -> dict[str, object]:
    keys = [k for k, _ in pairs]
    if len(keys) != len(set(keys)):
        raise ValueError("clé JSON dupliquée")
    return dict(pairs)


def parse_canary_advice(text: str) -> CanaryAdvice | None:
    """Premier objet JSON du texte, validé strictement ; toute anomalie → ``None`` (décision déterministe)."""
    if not isinstance(text, str):
        return None
    decoder = json.JSONDecoder(object_pairs_hook=_no_duplicates)
    start = text.find("{")
    while start != -1:
        try:
            obj, _ = decoder.raw_decode(text, start)
        except ValueError:
            start = text.find("{", start + 1)
            continue
        if not isinstance(obj, dict):
            return None
        try:
            return CanaryAdvice.model_validate(obj)
        except ValidationError:
            return None
    return None


# --------------------------------------------------------------------------- étiquette et données
def label_canary(ctx: CanaryContext) -> CanaryDecisionWord:
    """Politique prudente servant d'étiquette d'entraînement (proche d'un seuil ou volume faible → PAUSE)."""
    if ctx.error_rate >= _MARGIN * ctx.max_error_rate:
        return "PAUSE"
    if ctx.p95_ms >= _MARGIN * ctx.max_p95_ms:
        return "PAUSE"
    if ctx.requests < 2 * MIN_REQUESTS:
        return "PAUSE"
    return "CONTINUE"


_RATIONALES = {"CONTINUE": "OK", "PAUSE": "Prudence"}
"""Justifications courtes : le jeton de décision pèse davantage dans l'apprentissage (D-039, 1er essai : effondrement)."""


def build_canary_dataset(n: int, seed: int) -> list[dict[str, object]]:
    """Jeu d'entraînement synthétique déterministe : contexte, prompt, étiquette prudente, réponse JSON cible."""
    rng = random.Random(seed)  # noqa: S311 - données synthétiques, pas de cryptographie
    steps = (1, 5, 10, 20, 25, 50, 100)
    rows: list[dict[str, object]] = []
    for _ in range(n):
        i = rng.randrange(len(steps) - 1)
        max_error_rate = rng.choice((0.005, 0.01, 0.02, 0.05))
        max_p95_ms = float(rng.choice((200, 300, 500, 800, 1000)))
        ctx = CanaryContext(
            step_percent=steps[i],
            next_percent=steps[rng.randrange(i + 1, len(steps))],
            monitor_sec=rng.choice((30, 60, 120, 300)),
            samples=rng.randrange(5, 200),
            requests=rng.randrange(0, 2000),
            error_rate=round(rng.uniform(0.0, max_error_rate), 4),
            p95_ms=round(rng.uniform(50.0, max_p95_ms), 1),
            max_error_rate=max_error_rate,
            max_p95_ms=max_p95_ms,
        )
        label = label_canary(ctx)
        rows.append({
            "context": ctx.model_dump(),
            "prompt": canary_prompt(ctx),
            "label": label,
            "response": json.dumps({"decision": label, "rationale": _RATIONALES[label]}, ensure_ascii=False),
        })
    return rows
