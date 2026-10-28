"""S05 — vérification du rétablissement (D-007, D-028, D-029).

« Action exécutée » n'est pas « incident résolu ». ``HealthVerifier`` ne rend
``RECOVERED`` que si l'état observé correspond à l'approbation (révision, digest
épinglé, replicas prêts) **et** si la télémétrie respecte le SLO sur
``REQUIRED_WINDOWS`` fenêtres consécutives, après stabilisation, avec assez
d'échantillons **et** de trafic. Toute absence de donnée donne ``INCONCLUSIVE``.

Les attentes passent par ``Clock.sleep`` (aucune attente réelle en test).
``FakePrometheus`` remplace Prometheus dans le MVP (aucun réseau).
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Protocol

from a5.clock import Clock
from a5.schemas import (
    ApprovedAction,
    HealthDeviation,
    MetricsSample,
    RecoveryReport,
    RecoveryVerdict,
    RollbackDeploymentAction,
    SloTargets,
    Target,
    TargetState,
    WindowCheck,
)
from a5.verifier import VerificationOutcome

__all__ = [
    "MIN_REQUESTS",
    "MIN_SAMPLES",
    "REQUIRED_WINDOWS",
    "STABILIZATION_S",
    "WINDOW_S",
    "FakePrometheus",
    "HealthVerifier",
    "MetricsSource",
]

_log = logging.getLogger(__name__)

MIN_SAMPLES = 30
"""Échantillons minimum par fenêtre pour juger (sinon INCONCLUSIVE / LOW_SAMPLES)."""
MIN_REQUESTS = 30
"""Requêtes minimum par fenêtre : sans trafic, l'absence d'erreur ne prouve rien (LOW_SAMPLES)."""
REQUIRED_WINDOWS = 3
"""Fenêtres saines consécutives exigées pour RECOVERED."""
WINDOW_S = 30
"""Durée d'une fenêtre d'observation (secondes)."""
STABILIZATION_S = 30
"""Attente avant la première fenêtre (secondes) ; les fenêtres qui suivent révèlent tout incident."""

_MAX_WINDOWS = 10
_EMPTY = MetricsSample(samples=0, requests=0, error_rate=0.0, p95_ms=0.0)

# Preuves textuelles (stables : citées dans les reçus et les tests).
EV_READY_OK, EV_READY_FAIL = "READY-OK", "READY-FAIL"
EV_DIGEST_OK, EV_DIGEST_MISMATCH, EV_DIGEST_UNPINNED = "DIGEST-OK", "DIGEST-MISMATCH", "DIGEST-UNPINNED"


def _key(target: Target) -> str:
    return f"{target.env}/{target.namespace}/{target.deployment}"


def _require_int(name: str, value: object, minimum: int) -> int:
    """Entier strict (ni bool, ni float, ni NaN) supérieur ou égal à ``minimum``."""
    if type(value) is not int or value < minimum:
        raise ValueError(f"{name} doit être un entier ≥ {minimum}")
    return value


class MetricsSource(Protocol):
    """Port de télémétrie : une fenêtre agrégée pour une cible."""

    def window(self, target: Target, duration_s: int) -> MetricsSample: ...


class FakePrometheus:
    """Source de métriques simulée : une fenêtre consommée par appel, puis des fenêtres vides."""

    def __init__(self, windows: Sequence[MetricsSample] | None, *, fail_with: Exception | None = None) -> None:
        self._windows = list(windows or ())
        self._fail_with = fail_with
        self._calls: list[tuple[str, int]] = []

    @property
    def calls(self) -> tuple[tuple[str, int], ...]:
        return tuple(self._calls)

    def window(self, target: Target, duration_s: int) -> MetricsSample:
        self._calls.append((_key(target), duration_s))
        if self._fail_with is not None:
            raise self._fail_with
        return self._windows.pop(0) if self._windows else _EMPTY


@dataclass
class _Observation:
    """Fenêtres lues, écarts cumulés et panne éventuelle de la source."""

    windows: list[WindowCheck] = field(default_factory=list)
    deviations: list[HealthDeviation] = field(default_factory=list)
    metrics_error: bool = False


class HealthVerifier:
    """Vérificateur S05 multi-critères (implémente le port ``Verifier``)."""

    def __init__(
        self,
        metrics: MetricsSource,
        clock: Clock,
        *,
        min_samples: int = MIN_SAMPLES,
        min_requests: int = MIN_REQUESTS,
        required_windows: int = REQUIRED_WINDOWS,
        window_s: int = WINDOW_S,
        stabilization_s: int = STABILIZATION_S,
    ) -> None:
        self._metrics = metrics
        self._clock = clock
        self._min_samples = _require_int("min_samples", min_samples, 1)
        self._min_requests = _require_int("min_requests", min_requests, 1)
        self._required = _require_int("required_windows", required_windows, 1)
        if self._required > _MAX_WINDOWS:
            raise ValueError(f"required_windows doit être ≤ {_MAX_WINDOWS}")
        self._window_s = _require_int("window_s", window_s, 1)
        self._stabilization_s = _require_int("stabilization_s", stabilization_s, 0)

    # ------------------------------------------------------------------ API
    def verify(self, action: ApprovedAction, after: TargetState) -> VerificationOutcome:
        """Rollback : révision et digest épinglés de l'approbation ; autre type : révision cible, digest non épinglé."""
        rollback = action if isinstance(action, RollbackDeploymentAction) else None
        return self.verify_state(
            action,
            after,
            expected_revision=rollback.rollback_revision if rollback else action.target.revision,
            expected_digest=rollback.rollback_digest if rollback else None,
        )

    def verify_state(
        self, action: ApprovedAction, after: TargetState, *, expected_revision: str, expected_digest: str | None
    ) -> VerificationOutcome:
        """Étapes 1-6 sans métrique ni attente, puis stabilisation + fenêtres, puis agrégation."""
        evidence = [f"RR-{action.action_id}"]

        def done(
            verdict: RecoveryVerdict, deviations: Sequence[HealthDeviation], windows: Sequence[WindowCheck] = ()
        ) -> VerificationOutcome:
            report = self._report(action, expected_digest, after, verdict, deviations, windows, evidence)
            return VerificationOutcome(verdict=verdict, evidence_ids=tuple(evidence), report=report)

        early = self._precheck(action, expected_revision, expected_digest, after, evidence)
        if early is not None:
            return done(*early)
        if action.slo_targets is None:  # pragma: no cover - écarté par _precheck (NO_SLO)
            raise ValueError("SLO absents")
        if self._stabilization_s:
            self._clock.sleep(self._stabilization_s)
        seen = self._observe(action, action.slo_targets, evidence)
        verdict, deviations = self._aggregate(seen)
        return done(verdict, deviations, seen.windows)

    # ------------------------------------------------------------------ étapes
    def _precheck(
        self,
        action: ApprovedAction,
        expected_revision: str,
        pinned: str | None,
        after: TargetState,
        evidence: list[str],
    ) -> tuple[RecoveryVerdict, list[HealthDeviation]] | None:
        """Étapes 1-6 : SLO, budget, révision, digest épinglé, readiness. ``None`` = continuer."""
        if action.slo_targets is None:
            return RecoveryVerdict.INCONCLUSIVE, [HealthDeviation.NO_SLO]
        if self._stabilization_s + self._required * self._window_s > action.max_duration_s:
            return RecoveryVerdict.INCONCLUSIVE, [HealthDeviation.BUDGET_EXCEEDED]
        if after.revision != expected_revision:
            return RecoveryVerdict.FAILED, [HealthDeviation.REVISION_MISMATCH]

        ready_n, desired_n = after.ready_replicas, after.desired_replicas
        ready = ready_n is not None and desired_n is not None and ready_n >= desired_n
        if ready_n is not None and desired_n is not None:
            evidence.append(EV_READY_OK if ready else EV_READY_FAIL)
        if pinned is None:
            evidence.append(EV_DIGEST_UNPINNED)
        elif after.image_digest == pinned:
            evidence.append(EV_DIGEST_OK)
        else:
            evidence.append(EV_DIGEST_MISMATCH)
            return RecoveryVerdict.FAILED, [HealthDeviation.DIGEST_MISMATCH]
        if ready_n is None or desired_n is None:
            return RecoveryVerdict.INCONCLUSIVE, [HealthDeviation.READINESS_UNKNOWN]
        if not ready:
            return RecoveryVerdict.FAILED, [HealthDeviation.NOT_READY]
        return None

    def _observe(self, action: ApprovedAction, slo: SloTargets, evidence: list[str]) -> _Observation:
        """Lit jusqu'à N fenêtres ; s'arrête sur un taux d'erreur hors budget ou une panne de la source."""
        seen = _Observation()
        for index in range(1, self._required + 1):
            self._clock.sleep(self._window_s)
            try:
                raw = self._metrics.window(action.target, self._window_s)
                # Revalidation : une source défectueuse (NaN, model_construct) est une panne, pas une mesure.
                sample = MetricsSample.model_validate(raw.model_dump())
            except Exception:  # noqa: BLE001 - source indisponible ou incohérente : jamais RECOVERED
                _log.warning("métriques indisponibles pour %s (fenêtre %d)", _key(action.target), index, exc_info=True)
                seen.metrics_error = True
                return seen
            found = self._classify(sample, slo)
            seen.windows.append(WindowCheck(index=index, sample=sample, healthy=not found, deviations=tuple(found)))
            seen.deviations.extend(found)
            evidence.append(f"METRIC-{action.action_id}-W{index}")
            if HealthDeviation.ERROR_RATE in found:
                break  # incident avéré : inutile d'attendre davantage
        return seen

    def _classify(self, sample: MetricsSample, slo: SloTargets) -> list[HealthDeviation]:
        """Écarts d'une fenêtre ; égalité au seuil = sain."""
        found: list[HealthDeviation] = []
        if sample.samples < self._min_samples or sample.requests < self._min_requests:
            found.append(HealthDeviation.LOW_SAMPLES)
        if sample.error_rate > slo.max_error_rate:
            found.append(HealthDeviation.ERROR_RATE)
        if sample.p95_ms > slo.max_p95_ms:
            found.append(HealthDeviation.P95)
        return found

    def _aggregate(self, seen: _Observation) -> tuple[RecoveryVerdict, list[HealthDeviation]]:
        """Étape 9 : FAILED > INCONCLUSIVE > PARTIAL > WATCH > RECOVERED (ne jamais masquer un incident)."""
        deviations = seen.deviations
        if HealthDeviation.ERROR_RATE in deviations:
            return RecoveryVerdict.FAILED, deviations
        if seen.metrics_error:
            return RecoveryVerdict.INCONCLUSIVE, [*deviations, HealthDeviation.METRICS_ERROR]
        if HealthDeviation.LOW_SAMPLES in deviations:
            return RecoveryVerdict.INCONCLUSIVE, deviations
        healthy = [w.healthy for w in seen.windows]
        if not any(healthy):
            return RecoveryVerdict.PARTIAL, deviations
        if _longest_run(healthy) < self._required:
            return RecoveryVerdict.WATCH, [*deviations, HealthDeviation.INTERMITTENT]
        return RecoveryVerdict.RECOVERED, []

    def _report(
        self,
        action: ApprovedAction,
        expected_digest: str | None,
        after: TargetState,
        verdict: RecoveryVerdict,
        deviations: Sequence[HealthDeviation],
        windows: Sequence[WindowCheck],
        evidence: Sequence[str],
    ) -> RecoveryReport:
        return RecoveryReport(
            report_id=f"RR-{action.action_id}",
            action_id=action.action_id,
            target=action.target,
            verdict=verdict,
            criteria=action.slo_targets,
            observed_revision=after.revision,
            expected_digest=expected_digest,
            observed_digest=after.image_digest,
            ready_replicas=after.ready_replicas,
            desired_replicas=after.desired_replicas,
            stabilization_s=self._stabilization_s,
            windows=tuple(windows),
            deviations=tuple(dict.fromkeys(deviations)),  # dédoublonnage, ordre conservé
            evidence_ids=tuple(evidence),
            observed_at=self._clock.now(),
        )


def _longest_run(flags: Sequence[bool]) -> int:
    best = current = 0
    for flag in flags:
        current = current + 1 if flag else 0
        best = max(best, current)
    return best
