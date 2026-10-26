"""Démonstrations v3 d'origine de l'agent A2 (fonctions seules, sans cerveau LLM).

    python run_all.py      → pipeline A2 chaîné sur INC-042 (S05 Drain3+DeepLog → S04 → S02 → S01 RAG/LLM → S03)
"""
from common import banner


def run_a2():
    from a2 import (s01_root_cause_analysis as s01, s02_incident_memory_rag as s02,
                    s03_incident_report as s03, s04_failure_classification as s04,
                    s05_log_prediagnosis as s05)
    banner("AGENT A2 — DIAGNOSIS & RCA · pipeline chaîné sur l'incident INC-042")
    from a2 import s05b_deeplog_lstm as s05b
    r05 = s05.main()
    s05b.main()
    top_line = r05["INC-042"].payload["suspect_lines"][0]["raw"]
    s04.main()
    r04 = s04.get_model().classify(top_line, "INC-042")
    print(f"\n↪ Chaînage : la ligne la plus suspecte de S05 est classée {r04.payload['label']} par S04")
    mem = s02.load_memory()
    query = " ".join(s["raw"] for s in r05["INC-042"].payload["suspect_lines"][:5]) + f" category {r04.payload['label']}"
    r02 = mem.search("INC-042", query)
    s02.main()
    r01 = s01.main(memory_042=r02)
    s03.main(diagnosis=r01["INC-042"], memory=r02)


if __name__ == "__main__":
    run_a2()
    print("\n✓ Terminé — sorties dans outputs/")
