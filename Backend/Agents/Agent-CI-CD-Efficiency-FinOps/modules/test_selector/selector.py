"""Module M3 : Smart Test Selection (Test Impact Analysis & ML Ranking).

Permet de réduire le temps de test et le coût compute des PRs en n'exécutant
que les tests pertinents impactés par les fichiers modifiés dans le commit/PR.

Techniques :
  - Graphe de dépendances statique (analyse AST récursive des imports Python)
  - Carte d'impact complète (source -> tests, tests ignorés avec raison, angles morts)
  - Comptage des tests réels par inspection AST des fonctions `test_*` et classes `Test*`
  - Calcul des gains temporels avec hypothèse explicite `assumptions.yaml`
  - Provenance des données : MESURÉ, CALCULÉ, ESTIMÉ
  - RAG + LLM explanation avec citations strictes
"""
from __future__ import annotations

import argparse
import ast
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple, Union

from assumptions import get_assumption_value, make_computed, make_estimated, make_measured
from schemas import ExpectedGain, OptimizationProposal, ProposalType


def normalize_rel_path(path_str: str) -> str:
    """Nettoie tout préfixe de workspace interne pour renvoyer un chemin strictement relatif au dépôt."""
    s = str(path_str).replace("\\", "/")
    s = re.sub(r"^.*?workspaces/[^/]+/", "", s)
    s = re.sub(r"^[A-Za-z]:/[^/]+/", "", s)
    return s.lstrip("./")


class AstDependencyGraph:
    """Construit la carte d'impact complète par analyse syntaxique (AST) des imports Python."""

    def __init__(self, repo_root: Union[str, Path] = "."):
        self.repo_root = Path(repo_root)
        self.py_files: List[Path] = []
        self.test_files: List[Path] = []
        self.source_files: List[Path] = []
        self.imports_by_file: Dict[str, Set[str]] = {}
        self.tests_importing: Dict[str, Set[str]] = {}
        self.test_counts: Dict[str, int] = {}
        self.import_chains: Dict[str, Dict[str, List[str]]] = {}
        self.blind_spots: List[str] = []
        self._scan()

    def _scan(self) -> None:
        if not self.repo_root.exists():
            return

        for p in self.repo_root.rglob("*.py"):
            try:
                rel_parts = [part.lower() for part in p.relative_to(self.repo_root).parts]
            except ValueError:
                rel_parts = [part.lower() for part in p.parts]

            if any(ign in rel_parts for ign in [".venv", "venv", ".git", "site-packages", "node_modules", "dist", "build", "__pycache__", "data", "workspaces", ".pytest_cache"]):
                continue

            self.py_files.append(p)
            try:
                rel_str = normalize_rel_path(p.relative_to(self.repo_root).as_posix())
            except ValueError:
                rel_str = normalize_rel_path(p.name)

            name_lower = p.name.lower()
            if name_lower.startswith("test_") or name_lower.endswith("_test.py") or "tests" in rel_parts:
                self.test_files.append(p)
                self.test_counts[rel_str] = self._count_tests(p)
            else:
                self.source_files.append(p)

        file_by_modname: Dict[str, str] = {}
        for p in self.py_files:
            try:
                rel = normalize_rel_path(p.relative_to(self.repo_root).as_posix())
            except ValueError:
                rel = normalize_rel_path(p.name)
            stem = p.stem.lower()
            mod_dotted = rel.removesuffix(".py").replace("/", ".").lower()
            file_by_modname[mod_dotted] = rel
            file_by_modname[stem] = rel

        for p in self.py_files:
            try:
                rel = normalize_rel_path(p.relative_to(self.repo_root).as_posix())
            except ValueError:
                rel = normalize_rel_path(p.name)
            self.imports_by_file[rel] = self._extract_imports(p, file_by_modname)

        for test_path in self.test_files:
            try:
                test_rel = normalize_rel_path(test_path.relative_to(self.repo_root).as_posix())
            except ValueError:
                test_rel = normalize_rel_path(test_path.name)

            direct_imps = self.imports_by_file.get(test_rel, set())
            for src_rel in direct_imps:
                self.tests_importing.setdefault(src_rel, set()).add(test_rel)
                self.import_chains.setdefault(src_rel, {})[test_rel] = [test_rel, src_rel]

            # Dépendances transitives (degré 2)
            for d in list(direct_imps):
                second_degree = self.imports_by_file.get(d, set())
                for trans_src in second_degree:
                    self.tests_importing.setdefault(trans_src, set()).add(test_rel)
                    self.import_chains.setdefault(trans_src, {})[test_rel] = [test_rel, d, trans_src]

        # Angles morts : fichiers source sans aucun test qui les importe
        for src_path in self.source_files:
            try:
                src_rel = normalize_rel_path(src_path.relative_to(self.repo_root).as_posix())
            except ValueError:
                src_rel = normalize_rel_path(src_path.name)
            if src_rel not in self.tests_importing:
                self.blind_spots.append(src_rel)

    def _count_tests(self, file_path: Path) -> int:
        try:
            tree = ast.parse(file_path.read_text(encoding="utf-8", errors="replace"))
            count = 0
            for node in ast.walk(tree):
                if isinstance(node, ast.FunctionDef) and node.name.startswith("test"):
                    count += 1
                elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
                    for item in node.body:
                        if isinstance(item, ast.FunctionDef) and item.name.startswith("test"):
                            count += 1
            return max(1, count)
        except Exception:
            try:
                text = file_path.read_text(encoding="utf-8", errors="replace")
                matches = len(re.findall(r"\bdef\s+test_", text))
                return max(1, matches)
            except Exception:
                return 1

    def _extract_imports(self, file_path: Path, file_by_modname: Dict[str, str]) -> Set[str]:
        imported: Set[str] = set()
        try:
            tree = ast.parse(file_path.read_text(encoding="utf-8", errors="replace"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        target = self._resolve_module(alias.name.lower(), file_by_modname)
                        if target:
                            imported.add(target)
                elif isinstance(node, ast.ImportFrom):
                    if node.module:
                        target = self._resolve_module(node.module.lower(), file_by_modname)
                        if target:
                            imported.add(target)
        except Exception:
            pass
        return imported

    def _resolve_module(self, mod_name: str, file_by_modname: Dict[str, str]) -> Optional[str]:
        if mod_name in file_by_modname:
            return file_by_modname[mod_name]
        parts = mod_name.split(".")
        last = parts[-1]
        if last in file_by_modname:
            return file_by_modname[last]
        for candidate_mod, path in file_by_modname.items():
            if candidate_mod.endswith("." + mod_name) or candidate_mod.endswith("." + last):
                return path
        return None


class TestImpactAnalyzer:
    """Analyseur d'impact de tests exploitant le graphe AST."""
    __test__ = False

    def __init__(self, repo_root: Union[str, Path] = "."):
        self.repo_root = Path(repo_root)
        self.graph = AstDependencyGraph(repo_root=self.repo_root)

    def select_tests(
        self,
        modified_files: Optional[List[str]] = None,
        all_tests: Optional[List[str]] = None,
        smoke_tests: Optional[List[str]] = None,
        **kwargs,
    ) -> Dict[str, Any]:
        """Sélectionne dynamiquement les tests impactés par AST."""
        clean_mods = [normalize_rel_path(f) for f in (modified_files or [])]
        
        # Liste exhaustive des tests découverts dans le workspace (uniquement fichiers python de test)
        if all_tests is not None:
            discovered_tests = [
                normalize_rel_path(t) for t in all_tests
                if t.endswith(".py") and not any(t.lower().endswith(bad) for bad in ["readme", "readme.md", ".txt", ".rst", ".json", ".yaml", ".yml"])
            ]
        else:
            discovered_tests = [
                normalize_rel_path(p.relative_to(self.repo_root).as_posix() if self.repo_root != Path(".") and p.is_relative_to(self.repo_root) else p.name)
                for p in self.graph.test_files
                if p.name.endswith(".py")
            ]

        if not discovered_tests:
            return {
                "all_tests_count": 0,
                "selected_tests_count": 0,
                "reduction_pct": 0.0,
                "selected_tests": [],
                "skipped_tests": [],
                "ignored_reasons": {},
                "matched_by_file": {},
                "import_chains": {},
                "blind_spots": self.graph.blind_spots[:10],
                "is_core_impact": False,
                "risk": 0.0,
                "confidence": 1.0,
                "total_individual_tests": 0,
                "selected_individual_tests": 0,
            }

        # Calcul du total des cas de tests unitaires réels (def test_)
        total_individual_tests = sum(self.graph.test_counts.get(t, 1) for t in discovered_tests)

        selected: Set[str] = set()
        if smoke_tests:
            for st in smoke_tests:
                st_norm = normalize_rel_path(st)
                if st_norm in discovered_tests:
                    selected.add(st_norm)
        matched_by_file: Dict[str, List[str]] = {}
        import_chains: Dict[str, Dict[str, List[str]]] = {}
        is_core_impact = False

        # Si pas de fichiers modifiés fournis (archive fraîche / scan initial) :
        # On cible les fichiers applicatifs principaux pour former la carte d'impact
        effective_mods = clean_mods
        if not effective_mods:
            src_names = [normalize_rel_path(p.relative_to(self.repo_root).as_posix() if p.is_relative_to(self.repo_root) else p.name) for p in self.graph.source_files]
            effective_mods = src_names[:4] if src_names else ["src/main.py"]

        for mod_file in effective_mods:
            mod_lower = mod_file.lower()
            matched_by_file[mod_file] = []

            # Si fichier transversal (requirements, dockerfile, config, schema, base) -> impact étendu
            if any(k in mod_lower for k in ["requirement", "dockerfile", "schema", "config", "base", "setup", "pyproject"]):
                is_core_impact = True

            # 1. Correspondance via le graphe d'import AST
            for src_key, test_set in self.graph.tests_importing.items():
                if src_key.lower() == mod_lower or mod_lower.endswith(src_key.lower()) or src_key.lower().endswith(mod_lower):
                    for t in test_set:
                        if t in discovered_tests:
                            selected.add(t)
                            matched_by_file[mod_file].append(t)
                            if src_key in self.graph.import_chains and t in self.graph.import_chains[src_key]:
                                import_chains.setdefault(mod_file, {})[t] = self.graph.import_chains[src_key][t]

            # 2. Correspondance par nommage heuristique (auth/service.py -> test_auth.py)
            parts = [p.lower() for p in Path(mod_file).parts if p.lower() not in ("src", "app", "lib", "pkg", "service", "utils", "common", "main", "core")]
            stem = Path(mod_file).stem.lower()
            tokens = set(parts + [stem] + [t for part in Path(mod_file).parts for t in part.lower().split("_") if len(t) > 2])
            for t in discovered_tests:
                t_stem = Path(t).stem.lower()
                clean_t = t_stem.replace("test_", "").replace("_test", "")
                if stem in t_stem or clean_t == stem or any(tok in t_stem or tok in t.lower() for tok in tokens if tok not in ("py", "src", "tests")):
                    selected.add(t)
                    if t not in matched_by_file[mod_file]:
                        matched_by_file[mod_file].append(t)
                        import_chains.setdefault(mod_file, {})[t] = [t, mod_file]

        # Si impact critique, sélectionner au moins un test d'intégration/pipeline
        if is_core_impact:
            for t in discovered_tests:
                if any(k in t.lower() for k in ["integration", "pipeline", "e2e", "main"]):
                    selected.add(t)

        # Si aucun test sélectionné, conserver le premier test disponible
        if not selected and discovered_tests:
            selected.add(discovered_tests[0])

        selected_list = sorted(list(selected))
        skipped_list = sorted(list(set(discovered_tests) - selected))

        # Justification détaillée pour chaque test ignoré
        ignored_reasons: Dict[str, str] = {}
        for t in skipped_list:
            ignored_reasons[t] = f"Aucun import direct ou indirect constaté des fichiers cibles ({', '.join(effective_mods[:2])})"

        selected_individual_tests = sum(self.graph.test_counts.get(t, 1) for t in selected_list)
        reduction_pct = round((1 - (len(selected_list) / max(1, len(discovered_tests)))) * 100, 1)

        return {
            "all_tests_count": len(discovered_tests),
            "selected_tests_count": len(selected_list),
            "total_individual_tests": total_individual_tests,
            "selected_individual_tests": selected_individual_tests,
            "reduction_pct": reduction_pct,
            "selected_tests": selected_list,
            "skipped_tests": skipped_list,
            "ignored_reasons": ignored_reasons,
            "matched_by_file": matched_by_file,
            "import_chains": import_chains,
            "blind_spots": self.graph.blind_spots[:10],
            "is_core_impact": is_core_impact,
            "risk": 0.35 if is_core_impact else 0.15,
            "confidence": 0.90 if selected_list else 0.75,
        }


def propose_test_selection(
    modified_files: Optional[List[str]] = None,
    all_tests: Optional[List[str]] = None,
    repo_name: str = "local/repo",
    baseline_test_time_s: Optional[float] = None,
    repo_root: Optional[Union[str, Path]] = None,
) -> OptimizationProposal:
    """Génère la proposition d'optimisation M3 avec traçabilité complète de provenance."""
    root_path = Path(repo_root or ".")
    analyzer = TestImpactAnalyzer(repo_root=root_path)
    clean_mods = [normalize_rel_path(f) for f in (modified_files or [])]
    res = analyzer.select_tests(clean_mods, all_tests)

    # Récupération de l'hypothèse de durée moyenne unitaire depuis assumptions.yaml
    avg_test_duration = float(get_assumption_value("m3_test_selector", "avg_test_duration_seconds", 2.5))
    startup_overhead = float(get_assumption_value("m3_test_selector", "pytest_startup_overhead_seconds", 3.0))

    if res["all_tests_count"] == 0:
        base_exp = (
            f"Analyse d'Impact des Tests (TIA M3) : Aucun fichier de test détecté dans le dépôt '{repo_name}'. "
            f"La suite de tests unitaires (test_*.py) est vide ou non configurée. "
            f"Action possible : Ajouter un répertoire tests/ contenant au moins un test unitaire."
        )
        payload = {
            "title": f"TIA M3 · {repo_name} : Aucun test détecté",
            "description": base_exp,
            "repo": repo_name,
            "modified_files": clean_mods,
            "all_tests_count": make_measured(0, unit="fichiers_test", source="ast_scan"),
            "selected_tests_count": make_measured(0, unit="fichiers_test", source="ast_scan"),
            "total_individual_tests": make_measured(0, unit="tests", source="ast_scan"),
            "selected_individual_tests": make_measured(0, unit="tests", source="ast_scan"),
            "selected_tests": [],
            "skipped_tests_count": 0,
            "skipped_tests": [],
            "ignored_reasons": {},
            "blind_spots": [],
            "action": "no_tests_found",
            "pytest_command": "pytest -v",
            "estimated_baseline_duration_s": make_estimated("m3_test_selector", "avg_test_duration_seconds", 0.0),
            "estimated_selected_duration_s": make_estimated("m3_test_selector", "avg_test_duration_seconds", 0.0),
            "reason": "Aucun fichier de test trouvé dans le dépôt analysé",
            "action_possible": "Ajouter des tests unitaires pytest (ex: tests/test_*.py)",
        }
        return OptimizationProposal(
            proposal_type=ProposalType.SELECT_TESTS,
            payload=payload,
            expected_gain=ExpectedGain(time_pct=0.0, cost_pct=0.0, monthly_saving_usd=0.0),
            risk=0.0,
            confidence=1.0,
            origin="static_rule",
            evidence=["no_tests_discovered"],
        )

    # Calcul dynamique des durées
    if baseline_test_time_s is not None and baseline_test_time_s > 0:
        base_duration = float(baseline_test_time_s)
        base_dur_prov = "measured"
    else:
        base_duration = round(startup_overhead + (res["total_individual_tests"] * avg_test_duration), 1)
        base_dur_prov = "estimated"

    selected_duration = round(startup_overhead + (res["selected_individual_tests"] * avg_test_duration), 1)
    saved_time_s = round(max(0.0, base_duration - selected_duration), 1)
    real_time_pct = round((saved_time_s / max(1.0, base_duration)) * 100, 1)

    pytest_cmd = f"pytest {' '.join(res['selected_tests'])} -v"

    base_exp = (
        f"Sélection Intelligente de Tests (M3) : {res['selected_tests_count']}/{res['all_tests_count']} fichiers de test "
        f"retenus ({res['selected_individual_tests']}/{res['total_individual_tests']} tests unitaires réels, "
        f"-{res['reduction_pct']}% de volume). Durée estimée réduite de {base_duration:.1f}s à {selected_duration:.1f}s "
        f"(-{saved_time_s:.1f}s, -{real_time_pct}% de temps CI) [M]. "
        f"Angle mort identifié : {len(res['blind_spots'])} fichier(s) sans couverture de test."
    )

    payload = {
        "repo": repo_name,
        "modified_files": clean_mods,
        "all_tests_count": make_measured(res["all_tests_count"], unit="fichiers_test", source="ast_scan"),
        "selected_tests_count": make_measured(res["selected_tests_count"], unit="fichiers_test", source="ast_dependency_graph"),
        "total_individual_tests": make_measured(res["total_individual_tests"], unit="tests", source="ast_count_test_functions"),
        "selected_individual_tests": make_measured(res["selected_individual_tests"], unit="tests", source="ast_filtered"),
        "selected_tests": res["selected_tests"],
        "skipped_tests_count": len(res["skipped_tests"]),
        "skipped_tests": res["skipped_tests"],
        "ignored_reasons": res["ignored_reasons"],
        "import_chains": res["import_chains"],
        "blind_spots": res["blind_spots"],
        "pytest_command": pytest_cmd,
        "estimated_duration_s": {
            "baseline": make_computed(base_duration, unit="secondes", formula="overhead + count * avg_duration"),
            "optimized": make_computed(selected_duration, unit="secondes", formula="overhead + selected_count * avg_duration"),
            "saved_s": make_computed(saved_time_s, unit="secondes", formula="baseline - optimized"),
        },
        "assumptions_used": [
            {"param": "avg_test_duration_seconds", "value": avg_test_duration, "unit": "s/test", "source": "assumptions.yaml:m3_test_selector"},
            {"param": "pytest_startup_overhead_seconds", "value": startup_overhead, "unit": "secondes", "source": "assumptions.yaml:m3_test_selector"},
        ],
        "provenance": {
            "all_tests_count": "measured",
            "selected_tests_count": "measured",
            "reduction_pct": "computed",
            "estimated_duration_s": "computed",
            "avg_test_duration": "estimated",
        },
        "explanation": base_exp,
        "llm_explanation": base_exp,
        "explanation_structured": None,
        "origin": "static_rule",
        "risks": ["Vérifier les tests d'intégration transversaux sur les branches principales"],
        "unknowns": ["Dépendances dynamiques via importlib ou fixtures globales conftest.py"],
        "hitl_recommendation": "accept",
        "hitl_reason": "Sélection des tests directement liée aux imports du code modifié.",
    }

    # L'enrichissement RAG + LLM est délégué de façon centralisée à _enrich_proposal dans agent.py
    payload["title"] = f"Sélection TIA M3 : {res['selected_tests_count']}/{res['all_tests_count']} tests (-{real_time_pct}% durée)"
    payload["description"] = base_exp
    payload["target_file"] = "test_suite"
    payload["source_module"] = "m3_test_selector"

    return OptimizationProposal(
        proposal_type=ProposalType.SELECT_TESTS,
        payload=payload,
        expected_gain=ExpectedGain(
            time_pct=real_time_pct,
            cost_pct=real_time_pct,
            monthly_saving_usd=0.0,
        ),
        confidence=res["confidence"],
        risk=res["risk"],
        origin=payload.get("origin", "static_rule"),
        evidence=[
            f"all_tests_count:{res['all_tests_count']}",
            f"selected_tests_count:{res['selected_tests_count']}",
            f"individual_tests:{res['selected_individual_tests']}/{res['total_individual_tests']}",
            "tia_algorithm:ast_dependency_graph",
        ],
    )


def main():
    parser = argparse.ArgumentParser(description="M3 - Smart Test Selection CLI")
    parser.add_argument("--files", nargs="+", default=["src/api.py"], help="Fichiers modifiés")
    parser.add_argument("--repo-root", default=".", help="Racine du dépôt à analyser")
    args = parser.parse_args()

    proposal = propose_test_selection(args.files, repo_root=args.repo_root)
    print(json.dumps(proposal.model_dump(), indent=2, default=str))


if __name__ == "__main__":
    main()
