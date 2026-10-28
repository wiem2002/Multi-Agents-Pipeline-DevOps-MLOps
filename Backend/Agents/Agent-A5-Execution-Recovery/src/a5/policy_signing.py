"""Signature HMAC des réponses Policy (D-043, revue sécurité I1 H2).

Sans signature, n'importe quel processus écoutant sur l'URL Policy pourrait répondre ``VALID``.
A5 envoie un ``nonce`` aléatoire ; Policy signe ``v1|nonce|ref|payload_hash|decision`` avec un secret
partagé (variable d'environnement, jamais dans le dépôt). Le nonce empêche le rejeu d'une réponse.
"""

from __future__ import annotations

import hashlib
import hmac

__all__ = ["MIN_SECRET_LEN", "SECRET_ENV", "load_secret", "sign_decision", "verify_signature"]

SECRET_ENV = "AGENTDEPLOY_POLICY_SECRET"
MIN_SECRET_LEN = 32


def load_secret(value: str | None) -> bytes:
    """Secret partagé A5 ⇄ Policy : au moins 32 caractères, sinon ``ValueError`` (démarrage refusé)."""
    if not value or len(value) < MIN_SECRET_LEN:
        raise ValueError(f"{SECRET_ENV} absent ou trop court (≥ {MIN_SECRET_LEN} caractères requis)")
    return value.encode("utf-8")


def _message(nonce: str, ref: str, payload_hash: str, decision: str) -> bytes:
    return "|".join(("v1", nonce, ref, payload_hash, decision)).encode("utf-8")


def sign_decision(secret: bytes, *, nonce: str, ref: str, payload_hash: str, decision: str) -> str:
    return hmac.new(secret, _message(nonce, ref, payload_hash, decision), hashlib.sha256).hexdigest()


def verify_signature(
    secret: bytes, signature: object, *, nonce: str, ref: str, payload_hash: str, decision: str
) -> bool:
    """Comparaison à temps constant ; toute signature non textuelle est invalide."""
    if not isinstance(signature, str):
        return False
    expected = sign_decision(secret, nonce=nonce, ref=ref, payload_hash=payload_hash, decision=decision)
    return hmac.compare_digest(expected, signature)
