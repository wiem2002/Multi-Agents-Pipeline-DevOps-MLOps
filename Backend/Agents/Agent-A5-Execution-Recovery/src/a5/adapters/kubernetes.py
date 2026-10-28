"""Adaptateur Kubernetes **réel** (phase I2, D-044) : rollback d'un Deployment vers une ReplicaSet épinglée.

Parle directement à l'API Kubernetes en HTTPS (``httpx``) avec le jeton d'un ServiceAccount dont le Role
est limité à un namespace ; **aucun** ``kubectl``, aucun shell, aucune commande construite depuis du texte.

Modèle :
- une *révision* A5 = une ReplicaSet du Deployment, identifiée par ``rs-<pod-template-hash>`` : stable même
  quand Kubernetes renumérote la ReplicaSet lors d'un retour arrière (rev17 → rev19) ; l'ordre vient de
  l'annotation ``deployment.kubernetes.io/revision`` ;
- le digest d'une révision n'est connu que si son unique conteneur est épinglé ``image@sha256:<hex>`` ;
  sinon la révision n'a pas de digest et un rollback épinglé est impossible (fail closed) ;
- écriture = ``PUT`` du Deployment avec le modèle de pod de la ReplicaSet cible et le ``resourceVersion``
  attendu (409 → ``PreconditionFailedError``) ; le jeton de fencing est stocké dans une annotation et
  vérifié avant l'écriture, dans la même mise à jour atomique.

Classement des erreurs (sûreté, D-006) : 429 ou connexion impossible → certainement non appliqué
(``InfraTransientError``) ; délai dépassé, réponse perdue ou 5xx **pendant une écriture** → effet
incertain (``InfraUncertainError``) ; 401/403 → ``AccessDeniedError`` ; 404 → ``TargetNotFoundError``.
Seul le rollback est pris en charge ; toute autre mutation est refusée sans écriture.
"""

from __future__ import annotations

import copy
import json
import math
import re
import ssl
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx

from a5.adapters.base import (
    AccessDeniedError,
    DryRunUnsupportedError,
    InfraError,
    InfraPermanentError,
    InfraTransientError,
    InfraUncertainError,
    PreconditionFailedError,
    StaleFencingTokenError,
    TargetNotFoundError,
)
from a5.clock import Clock
from a5.schemas import DryRunResult, Target, TargetState

__all__ = ["FENCING_ANNOTATION", "KubernetesConfig", "KubernetesInfraAdapter", "revision_id"]

REVISION_ANNOTATION = "deployment.kubernetes.io/revision"
FENCING_ANNOTATION = "agentdeploy.io/fencing-token"
_HASH_LABEL = "pod-template-hash"
_DIGEST = re.compile(r"@(sha256:[0-9a-f]{64})$")
_DNS = re.compile(r"^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$")
_MAX_BODY_BYTES = 5 * 1024 * 1024
_UNSUPPORTED = "non pris en charge par l'adaptateur Kubernetes (I2 : rollback seulement)"


@dataclass(frozen=True)
class KubernetesConfig:
    """Accès à l'API : URL https, jeton du ServiceAccount, CA du cluster, environnement et namespaces servis."""

    api_url: str
    token: str = field(repr=False)
    ca_file: Path
    env: str
    namespaces: frozenset[str]
    timeout_s: float = 10.0
    rollout_timeout_s: float = 90.0

    def __post_init__(self) -> None:
        url = httpx.URL(self.api_url)
        if url.scheme != "https" or not url.host:
            raise ValueError("api_url doit être une URL https absolue")
        if not self.token or any(c.isspace() for c in self.token):
            raise ValueError("jeton du ServiceAccount absent ou invalide")
        if not Path(self.ca_file).is_file():
            raise ValueError("fichier CA du cluster introuvable")
        if not self.namespaces:
            raise ValueError("au moins un namespace autorisé est requis")
        for value in (self.timeout_s, self.rollout_timeout_s):
            if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value) or value <= 0:
                raise ValueError("délais strictement positifs et finis attendus")


def revision_id(pod_template_hash: str) -> str:
    return f"rs-{pod_template_hash}"


def _digest_of(template: Mapping[str, Any]) -> str | None:
    containers = (template.get("spec") or {}).get("containers") or []
    if len(containers) != 1:
        return None  # plusieurs conteneurs : pas un digest unique, rollback non épinglable
    m = _DIGEST.search(str(containers[0].get("image", "")))
    return m.group(1) if m else None


def _without_image(template: Mapping[str, Any]) -> dict[str, Any]:
    """Modèle de pod sans le label ``pod-template-hash`` ni les images : base de comparaison d'un rollback."""
    t = copy.deepcopy(dict(template))
    ((t.get("metadata") or {}).get("labels") or {}).pop(_HASH_LABEL, None)
    for c in (t.get("spec") or {}).get("containers") or []:
        c.pop("image", None)
    return t


def _ascii_int(raw: object) -> int | None:
    s = str(raw)
    return int(s) if s.isascii() and s.isdigit() else None


def _rev_number(obj: Mapping[str, Any]) -> int:
    n = _ascii_int(((obj.get("metadata") or {}).get("annotations") or {}).get(REVISION_ANNOTATION, ""))
    return -1 if n is None else n


def _rollout_state(dep: Mapping[str, Any], generation: int) -> str:
    """``done`` · ``failed`` (ProgressDeadlineExceeded) · ``progressing`` — critères de ``kubectl rollout status``."""
    spec, status = dep.get("spec") or {}, dep.get("status") or {}
    for cond in status.get("conditions") or []:
        if cond.get("type") == "Progressing" and cond.get("reason") == "ProgressDeadlineExceeded":
            return "failed"
    wanted = spec.get("replicas", 1)
    updated = int(status.get("updatedReplicas") or 0)
    done = (
        int(status.get("observedGeneration") or 0) >= generation
        and updated == wanted
        and int(status.get("replicas") or 0) == updated  # plus aucun pod de l'ancienne révision
        and int(status.get("availableReplicas") or 0) == updated
    )
    return "done" if done else "progressing"


class KubernetesInfraAdapter:
    """Port ``InfraAdapter`` sur l'API Kubernetes ; ``transport`` injectable pour les tests (aucun réseau)."""

    def __init__(self, cfg: KubernetesConfig, clock: Clock, *, transport: httpx.BaseTransport | None = None) -> None:
        self._cfg = cfg
        self._clock = clock
        # TLS vérifié contre le CA du cluster uniquement (jamais le magasin système, jamais désactivé).
        verify: ssl.SSLContext | bool = ssl.create_default_context(cafile=str(cfg.ca_file)) if transport is None else True
        self._client = httpx.Client(
            base_url=cfg.api_url.rstrip("/"),
            headers={"Authorization": f"Bearer {cfg.token}", "Accept": "application/json"},
            timeout=cfg.timeout_s,
            verify=verify,
            transport=transport,
            trust_env=False,
            follow_redirects=False,
        )

    def close(self) -> None:
        self._client.close()

    # ------------------------------------------------------------------ HTTP borné
    def _request(self, method: str, path: str, *, mutating: bool, **kwargs: Any) -> dict[str, Any]:
        try:
            with self._client.stream(method, path, **kwargs) as response:
                chunks, size = [], 0
                for chunk in response.iter_bytes():
                    size += len(chunk)
                    if size > _MAX_BODY_BYTES:
                        raise InfraUncertainError("réponse de l'API trop volumineuse") if mutating else \
                            InfraPermanentError("réponse de l'API trop volumineuse")
                    chunks.append(chunk)
                status = response.status_code
        except httpx.ConnectError as exc:  # rien n'a pu partir : certainement non appliqué
            raise InfraTransientError("API Kubernetes injoignable") from exc
        except httpx.HTTPError as exc:
            if mutating:
                raise InfraUncertainError(f"écriture sans réponse ({exc.__class__.__name__})") from exc
            raise InfraTransientError(f"lecture impossible ({exc.__class__.__name__})") from exc
        if status in (401, 403):
            raise AccessDeniedError("accès refusé par l'API Kubernetes", status_code=status)
        if status == 404:
            raise TargetNotFoundError("ressource Kubernetes introuvable")
        if status == 409:
            raise PreconditionFailedError("resourceVersion modifiée : écriture refusée")
        if status == 429:
            raise InfraTransientError("API Kubernetes saturée", status_code=429)
        if status >= 500:
            if mutating:
                raise InfraUncertainError(f"API Kubernetes : HTTP {status} pendant l'écriture")
            raise InfraTransientError(f"API Kubernetes : HTTP {status}", status_code=status)
        if mutating and 200 < status < 300:
            raise InfraUncertainError(f"écriture : réponse HTTP {status} inattendue")  # a pu être appliquée
        if status != 200:
            raise InfraPermanentError(f"API Kubernetes : HTTP {status}")
        try:
            data = json.loads(b"".join(chunks))
        except ValueError as exc:
            if mutating:
                raise InfraUncertainError("réponse d'écriture illisible") from exc
            raise InfraPermanentError("réponse de l'API illisible") from exc
        if not isinstance(data, dict):
            if mutating:
                raise InfraUncertainError("réponse d'écriture non objet")
            raise InfraPermanentError("réponse de l'API non objet")
        return data

    # ------------------------------------------------------------------ lecture
    def _check_scope(self, target: Target) -> None:
        if target.env != self._cfg.env or target.namespace not in self._cfg.namespaces:
            raise TargetNotFoundError("cible hors du périmètre de cet adaptateur (env/namespace)")
        if not (_DNS.fullmatch(target.namespace) and _DNS.fullmatch(target.deployment)):  # défense en profondeur
            raise TargetNotFoundError("nom de cible invalide")

    def _deployment(self, target: Target) -> dict[str, Any]:
        return self._request(
            "GET", f"/apis/apps/v1/namespaces/{target.namespace}/deployments/{target.deployment}", mutating=False
        )

    def _replicasets(self, target: Target, dep: Mapping[str, Any]) -> list[dict[str, Any]]:
        labels = ((dep.get("spec") or {}).get("selector") or {}).get("matchLabels") or {}
        if not labels:
            raise InfraPermanentError("Deployment sans sélecteur matchLabels")
        selector = ",".join(f"{k}={v}" for k, v in sorted(labels.items()))
        data = self._request("GET", f"/apis/apps/v1/namespaces/{target.namespace}/replicasets",
                             params={"labelSelector": selector}, mutating=False)
        uid = (dep.get("metadata") or {}).get("uid")

        def controlled(rs: Mapping[str, Any]) -> bool:
            """ReplicaSet réellement **contrôlée** par ce Deployment (pas une simple référence ajoutée par un tiers)."""
            refs = (rs.get("metadata") or {}).get("ownerReferences") or []
            return any(o.get("uid") == uid and o.get("kind") == "Deployment" and o.get("controller") is True
                       for o in refs)

        owned = [
            rs for rs in data.get("items") or []
            if controlled(rs) and _HASH_LABEL in ((rs.get("metadata") or {}).get("labels") or {})
        ]
        return sorted(owned, key=_rev_number)

    def _state(self, target: Target, dep: Mapping[str, Any], rsets: list[dict[str, Any]]) -> TargetState:
        meta, spec, status = dep.get("metadata") or {}, dep.get("spec") or {}, dep.get("status") or {}
        if not meta.get("uid") or not meta.get("resourceVersion"):
            raise InfraPermanentError("Deployment sans uid ou resourceVersion")
        current_number = _rev_number(dep)
        current = next((rs for rs in rsets if _rev_number(rs) == current_number), None)
        if current is None:
            raise InfraPermanentError("révision courante introuvable parmi les ReplicaSets du Deployment")
        revisions = [revision_id(rs["metadata"]["labels"][_HASH_LABEL]) for rs in rsets]
        digests = {
            revision_id(rs["metadata"]["labels"][_HASH_LABEL]): d
            for rs in rsets
            if (d := _digest_of((rs.get("spec") or {}).get("template") or {})) is not None
        }
        desired = spec.get("replicas")
        return TargetState(
            env=target.env,
            namespace=target.namespace,
            deployment=target.deployment,
            revision=revision_id(current["metadata"]["labels"][_HASH_LABEL]),
            uid=str(meta.get("uid")),
            resource_version=str(meta.get("resourceVersion")),
            available_revisions=tuple(revisions),
            image_digest=_digest_of(spec.get("template") or {}),
            ready_replicas=int(status.get("readyReplicas") or 0),
            desired_replicas=desired if isinstance(desired, int) and desired >= 1 else None,
            revision_digests=digests,
        )

    def read_target(self, target: Target) -> TargetState:
        self._check_scope(target)
        dep = self._deployment(target)
        return self._state(target, dep, self._replicasets(target, dep))

    # ------------------------------------------------------------------ mutation : rollback
    def restore_revision(
        self,
        target: Target,
        revision: str,
        *,
        fencing_token: int,
        expected_resource_version: str | None,
        expected_digest: str | None = None,
    ) -> TargetState:
        self._check_scope(target)
        dep = self._deployment(target)
        rsets = self._replicasets(target, dep)
        meta = dep.get("metadata") or {}
        wanted = next((rs for rs in rsets if revision_id(rs["metadata"]["labels"][_HASH_LABEL]) == revision), None)
        if wanted is None:
            raise PreconditionFailedError("révision inconnue du Deployment")
        template = copy.deepcopy((wanted.get("spec") or {}).get("template") or {})
        # Rollback épinglé obligatoire sur un vrai cluster : sans digest attendu, refus (fail closed).
        if expected_digest is None or _digest_of(template) != expected_digest:
            raise PreconditionFailedError("digest de la révision absent ou modifié : écriture refusée")
        # Sur un vrai cluster, la cible doit être exactement celle qui a été lue et approuvée (fail closed).
        if expected_resource_version is None or expected_resource_version != str(meta.get("resourceVersion")):
            raise PreconditionFailedError("resourceVersion absente ou modifiée : écriture refusée")
        annotations = dict(meta.get("annotations") or {})
        stored = _ascii_int(annotations.get(FENCING_ANNOTATION, "0"))
        if stored is None:
            raise StaleFencingTokenError("annotation de fencing invalide : écriture refusée")
        if fencing_token < stored:
            raise StaleFencingTokenError("jeton de fencing périmé : écriture refusée")

        (template.setdefault("metadata", {}).setdefault("labels", {})).pop(_HASH_LABEL, None)
        # Un rollback ne change que l'image : tout autre écart (securityContext, env, volumes, compte de
        # service…) trahit une ReplicaSet forgée ou un modèle hors périmètre → refus (revue sécurité I2).
        if _without_image(template) != _without_image((dep.get("spec") or {}).get("template") or {}):
            raise PreconditionFailedError("la révision cible diffère par autre chose que l'image : écriture refusée")
        body = copy.deepcopy(dep)
        body.pop("status", None)
        body.setdefault("metadata", {})["annotations"] = {**annotations, FENCING_ANNOTATION: str(fencing_token)}
        body.setdefault("spec", {})["template"] = template  # resourceVersion lue conservée : 409 si une écriture s'intercale
        written = self._request(
            "PUT", f"/apis/apps/v1/namespaces/{target.namespace}/deployments/{target.deployment}",
            json=body, mutating=True,
        )
        # L'écriture est appliquée : toute erreur pendant l'attente rend l'effet INCERTAIN, jamais « non appliqué ».
        try:
            return self._await_rollout(target, int((written.get("metadata") or {}).get("generation") or 0))
        except InfraError as exc:
            raise InfraUncertainError(f"rollback écrit, état ensuite illisible ({exc.__class__.__name__})") from exc

    def _await_rollout(self, target: Target, generation: int) -> TargetState:
        """Attend le déploiement complet (critères ``kubectl rollout status``) jusqu'à l'échéance, horloge injectable.

        Rend le dernier état lu ; un rollout incomplet ou en échec n'est jamais présenté comme réussi : son
        ``ready_replicas`` reflète les pods **à jour et disponibles**, et la vérification S05 / l'humain en jugent.
        """
        deadline = self._clock.now() + timedelta(seconds=self._cfg.rollout_timeout_s)
        while True:
            dep = self._deployment(target)
            state = self._state(target, dep, self._replicasets(target, dep))
            phase = _rollout_state(dep, generation)
            if phase != "progressing" or self._clock.now() >= deadline:
                status = dep.get("status") or {}
                fresh = min(int(status.get("updatedReplicas") or 0), int(status.get("availableReplicas") or 0))
                ready = fresh if phase == "done" else min(fresh, max((state.desired_replicas or 1) - 1, 0))
                return state.model_copy(update={"ready_replicas": ready})
            self._clock.sleep(1.0)

    # ------------------------------------------------------------------ hors périmètre I2 : refus sans écriture
    def deploy_image(self, target: Target, image_digest: str, **_: Any) -> TargetState:
        raise InfraPermanentError(f"deploy_image {_UNSUPPORTED}")

    def apply_config(self, target: Target, config_digest: str, **_: Any) -> TargetState:
        raise InfraPermanentError(f"apply_config {_UNSUPPORTED}")

    def restart_rollout(self, target: Target, **_: Any) -> TargetState:
        raise InfraPermanentError(f"restart_rollout {_UNSUPPORTED}")

    def set_traffic(self, target: Target, percent: int, **_: Any) -> TargetState:
        raise InfraPermanentError(f"set_traffic {_UNSUPPORTED}")

    def server_dry_run(self, target: Target, changes: Mapping[str, str | int | None]) -> DryRunResult:
        raise DryRunUnsupportedError(f"dry-run {_UNSUPPORTED}")

    def read_snapshot(self, snapshot_ref: str) -> bytes:
        raise InfraPermanentError(f"read_snapshot {_UNSUPPORTED}")
