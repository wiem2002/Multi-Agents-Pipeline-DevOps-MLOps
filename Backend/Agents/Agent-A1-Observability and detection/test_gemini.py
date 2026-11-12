#!/usr/bin/env python3
"""Teste, avec UN seul petit appel chacun, quels modèles Gemini répondent avec votre clé.
Usage : python test_gemini.py            (la variable GEMINI_API_KEY doit être définie)
        python test_gemini.py modele1 modele2 ...   (pour tester vos propres noms)
"""
import os, sys, time

CANDIDATS = ["gemini-3.5-flash", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite",
             "gemini-3.6-flash", "gemini-3.7-flash", "gemini-3.8-flash", "gemini-3-flash-preview"]

def main():
    key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
    if not key: raise SystemExit("Définissez d'abord la clé :  $env:GEMINI_API_KEY=\"...\"")
    from google import genai
    from google.genai import types
    client = genai.Client(api_key=key)
    cfg = types.GenerateContentConfig(temperature=0.0, max_output_tokens=200, response_mime_type="application/json")
    print(f"{'modèle':28s} résultat")
    for m in (sys.argv[1:] or CANDIDATS):
        t0 = time.time()
        try:
            r = client.models.generate_content(model=m, contents='Reply with this JSON only: {"ok": true}', config=cfg)
            print(f"{m:28s} OK  ({time.time() - t0:.1f}s)  -> {(r.text or '').strip()[:40]}")
        except Exception as e:
            msg = str(e).replace("\n", " ")
            code = next((c for c in ("404", "429", "503", "400", "403") if msg.startswith(c)), "erreur")
            meaning = {"404": "indisponible pour votre compte", "429": "quota dépassé", "503": "surchargé (réessayer plus tard)",
                       "400": "requête/clé invalide", "403": "accès refusé"}.get(code, "")
            print(f"{m:28s} ÉCHEC {code} {meaning} | {msg[:90]}")
        time.sleep(2)

if __name__ == "__main__":
    main()
