#!/usr/bin/env python3
"""Construit kb_errors.jsonl (base d'erreurs + explication + correctif) à partir d'un Posts.xml Stack Exchange.

Usage : python build_kb.py data/datascience/Posts.xml --out kb_datascience.jsonl --site datascience.stackexchange.com [--min-score 1] [--max 5000]

Ne garde que les questions qui (1) parlent d'une erreur / d'un problème d'exécution (mots-clés ci-dessous)
et (2) ont une réponse ACCEPTÉE : c'est elle qui sert d'explication + correctif.
Aucune dépendance externe (bibliothèque standard uniquement).
"""
import argparse, html, json, re
import xml.etree.ElementTree as ET

# Catégories alignées sur le failure classifier (BO 2 idée 5) : on les devine sur le texte de la question
CATEGORIES = {
    "dépendance": r"ModuleNotFound|ImportError|No module named|pip install|requirements|version conflict|incompatible|ResolutionImpossible|dependency",
    "mémoire": r"OutOfMemory|out of memory|OOM|MemoryError|CUDA out of memory|memory leak|killed|exit code 137|batch.?size",
    "performance": r"slow|latency|too long|speed up|performance|timeout|bottleneck",
    "dérive de données": r"drift|distribution shift|data leakage|different distribution|PSI",
    "test instable": r"flaky|intermittent|non.?deterministic|random seed|reproduc|inconsistent results",
    "config / infra": r"docker|container|kubernetes|yaml|config|environment variable|permission denied|GPU not|driver",
    "code": r"Traceback|Exception|TypeError|ValueError|KeyError|shape mismatch|NaN|nan loss|Error:",
}
ERROR_HINT = re.compile("|".join(CATEGORIES.values()), re.I)
CODE_BLOCK = re.compile(r"<pre[^>]*>.*?</pre>", re.S)
TAGS = re.compile(r"<([^>]+)>")


def strip_html(s: str, keep_code=True) -> str:
    s = CODE_BLOCK.sub(lambda m: "\n[code]\n" + html.unescape(re.sub(r"<[^>]+>", "", m.group(0))).strip() + "\n[/code]\n" if keep_code else " ", s)
    s = re.sub(r"<br\s*/?>|</p>", "\n", s)
    s = re.sub(r"<[^>]+>", "", s)
    return re.sub(r"\n{3,}", "\n\n", html.unescape(s)).strip()


def categorize(text: str) -> str:
    scores = {c: len(re.findall(p, text, re.I)) for c, p in CATEGORIES.items()}
    best = max(scores, key=scores.get)
    return best if scores[best] else "autre"


def first_error_line(body_text: str) -> str:
    """Ligne la plus 'ressemblant à une erreur' : sert de signature (clé de recherche du RAG)."""
    for line in body_text.splitlines():
        if re.search(r"(Error|Exception|Traceback|failed|killed|cannot|can't|unable)", line, re.I) and 8 < len(line) < 300:
            return line.strip()
    return ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("posts_xml"); ap.add_argument("--out", default="kb_errors.jsonl")
    ap.add_argument("--min-score", type=int, default=1, help="score minimal de la question")
    ap.add_argument("--max", type=int, default=5000, help="nombre maximum d'entrées")
    ap.add_argument("--site", default="datascience.stackexchange.com", help="domaine du site, pour construire les URL (ex: devops.stackexchange.com)")
    a = ap.parse_args()

    # Passe 1 : questions pertinentes avec réponse acceptée
    questions = {}
    for _, el in ET.iterparse(a.posts_xml, events=("end",)):
        if el.tag != "row": continue
        at = el.attrib
        if at.get("PostTypeId") == "1" and at.get("AcceptedAnswerId") and int(at.get("Score", 0)) >= a.min_score:
            title, body = at.get("Title", ""), strip_html(at.get("Body", ""))
            if ERROR_HINT.search(title + " " + body):
                questions[at["AcceptedAnswerId"]] = dict(id=at["Id"], title=title, body=body, tags=TAGS.findall(at.get("Tags", "")),
                                                         score=int(at.get("Score", 0)), date=at.get("CreationDate", "")[:10])
        el.clear()
    print(f"questions pertinentes avec réponse acceptée : {len(questions)}")

    # Passe 2 : récupérer le texte des réponses acceptées
    kb = []
    for _, el in ET.iterparse(a.posts_xml, events=("end",)):
        if el.tag == "row" and el.attrib.get("Id") in questions:
            q = questions[el.attrib["Id"]]
            answer = strip_html(el.attrib.get("Body", ""))
            text = q["title"] + "\n" + q["body"]
            kb.append(dict(
                id=f"se-{q['id']}", source="stackexchange", category=categorize(text), tags=q["tags"], date=q["date"], votes=q["score"],
                signature=first_error_line(q["body"]) or q["title"],         # texte utilisé pour la recherche par similarité
                question=q["title"], details=q["body"][:1200],                # contexte du problème
                explanation_and_fix=answer[:1500],                            # réponse acceptée = explication + correctif
                url=f"https://{a.site}/q/{q['id']}", site=a.site))
        el.clear()
    kb.sort(key=lambda e: -e["votes"]); kb = kb[:a.max]
    with open(a.out, "w", encoding="utf-8") as f:
        for e in kb: f.write(json.dumps(e, ensure_ascii=False) + "\n")
    from collections import Counter
    print(f"{len(kb)} entrées écrites dans {a.out}")
    print("par catégorie :", dict(Counter(e["category"] for e in kb)))


if __name__ == "__main__":
    main()
