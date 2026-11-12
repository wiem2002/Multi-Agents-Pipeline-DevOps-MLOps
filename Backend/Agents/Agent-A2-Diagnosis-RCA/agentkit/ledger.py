"""Registre de preuves (Evidence Store de la session) + contrôle d'ANCRAGE (anti-hallucination).

Chaque résultat d'outil est enregistré. Quand le LLM conclut, tout ce qu'il écrit doit être
« ancré » dans ce registre :
  • chaque identifiant cité (LOG-122, DEP-311, RB-DEP-02, CI-087…) a été RENVOYÉ par un outil ;
  • chaque nombre écrit existe dans une observation (à l'arrondi près, ou ×100 pour les pourcentages) ;
  • aucun vocabulaire de certitude (« confirmé », « certain », « garanti »…).
Le prompt système de l'utilisateur n'est PAS une source : seul ce que les outils ont observé compte.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

ID_RE = re.compile(r"\b(?:[A-Z][A-Z0-9]*-)+[A-Z]*\d+[a-z]?\b")
NUM_RE = re.compile(r"(?<![A-Za-z_])\d+(?:[.,]\d+)?")
FORBIDDEN_CERTAINTY = re.compile(
    r"\b(confirm(?:é|ée|és|ées|ed)|(?:est|sont|de façon|de manière) certaine?s?|avec certitude|certainement|"
    r"garantie?s?|guaranteed|definitely|sans aucun doute|à coup sûr|100 ?% sûr)\b", re.I)
NEGATIONS = ("non ", "pas ", "jamais ", "not ", "aucune ", "rien n'est ", "n'est ")


def certainty_claim(text: str) -> str | None:
    """Renvoie la formulation de certitude trouvée, sauf si elle est niée (« non confirmé », « pas certain »)."""
    for m in FORBIDDEN_CERTAINTY.finditer(text):
        before = text[max(0, m.start() - 14):m.start()].lower()
        if not any(neg in before for neg in NEGATIONS):
            return m.group(0)
    return None
# verbes d'action : A2 / A6 recommandent des vérifications en LECTURE SEULE, jamais une correction
MUTATING = re.compile(
    r"\b(redémarr\w*|restart\w*|rollback|roll back|revert\w*|supprim\w*|delete|kubectl (?:delete|apply|scale|rollout)|"
    r"pip install|helm (?:upgrade|rollback)|redéploy\w*|redeploy\w*|scale (?:up|down)|appliquer le correctif|"
    r"désactiv\w*|kill)\b", re.I)


@dataclass
class Observation:
    step: int
    tool: str
    args: dict
    result: dict


@dataclass
class EvidenceLedger:
    observations: list[Observation] = field(default_factory=list)
    ids: set[str] = field(default_factory=set)
    numbers: list[float] = field(default_factory=list)
    by_tool: dict[str, list[Observation]] = field(default_factory=dict)

    def register(self, tool: str, args: dict, result: dict, step: int = 0) -> None:
        obs = Observation(step, tool, args, result)
        self.observations.append(obs)
        self.by_tool.setdefault(tool, []).append(obs)
        blob = json.dumps(result, ensure_ascii=False, default=str)
        self.ids |= set(ID_RE.findall(blob))
        for n in NUM_RE.findall(blob):
            try:
                self.numbers.append(float(n.replace(",", ".")))
            except ValueError:
                pass

    # ── requêtes utilisées par les validateurs ────────────────────────────────────────────
    def called(self, tool: str) -> bool:
        return tool in self.by_tool

    def last(self, tool: str) -> dict | None:
        return self.by_tool[tool][-1].result if tool in self.by_tool else None

    def all(self, tool: str) -> list[dict]:
        return [o.result for o in self.by_tool.get(tool, [])]

    def ids_from(self, tool: str, key_re: str | None = None) -> set[str]:
        out = set()
        for r in self.all(tool):
            out |= set(ID_RE.findall(json.dumps(r, ensure_ascii=False, default=str)))
        if key_re:
            out = {i for i in out if re.match(key_re, i)}
        return out

    def number_is_grounded(self, x: float) -> bool:
        if x <= 10 and float(x).is_integer():        # petits entiers (« 2 hypothèses », « 3 incidents »)
            return True
        for n in self.numbers:
            for cand in (n, n * 100, n / 100):
                if abs(cand - x) <= max(0.006, 0.015 * abs(cand)):
                    return True
        return False

    def grounding_errors(self, text: str) -> list[str]:
        errs = [f"identifiant non observé : {i}" for i in sorted(set(ID_RE.findall(text))) if i not in self.ids]
        text_wo_ids = ID_RE.sub(" ", text)
        text_wo_ids = re.sub(r"\b\d{4}-\d{2}-\d{2}(?:T[\d:]+Z?)?\b", " ", text_wo_ids)   # dates ISO
        bad_nums = []
        for n in NUM_RE.findall(text_wo_ids):
            try:
                if not self.number_is_grounded(float(n.replace(",", "."))):
                    bad_nums.append(n)
            except ValueError:
                continue
        if bad_nums:
            errs.append(f"nombre(s) non sourcé(s) : {sorted(set(bad_nums))[:6]}")
        claim = certainty_claim(text)
        if claim:
            errs.append(f"vocabulaire de certitude interdit : « {claim} » (le diagnostic reste une hypothèse)")
        return errs


def mutating_actions(texts: list[str]) -> list[str]:
    return [t for t in texts if MUTATING.search(t)]
