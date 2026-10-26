"""Démonstrations v3 d'origine de l'agent A6 (fonctions seules, sans cerveau LLM).

    python run_all.py      → drift, SLO (OLS + LSTM), budget d'erreur, récurrence, cascade, brief
"""
from common import banner


def run_a6():
    from a6 import (s01_slo_forecast as s01, s02_drift_psi_wasserstein as s02, s03_error_budget as s03,
                    s04_recurrence_poisson as s04, s05_cascade_networkx as s05)
    from a6 import s01b_lstm_forecast as s01b, s06_llm_reliability_brief as s06
    banner("AGENT A6 — RELIABILITY & DRIFT · 5 démonstrations")
    for mod in (s02, s01, s01b, s03, s04, s05, s06):
        mod.main()


if __name__ == "__main__":
    run_a6()
    print("\n✓ Terminé — sorties dans outputs/")
