#!/usr/bin/env python3
"""Diagnostic du quota Gemini : envoie 1 petit puis 1 gros prompt (taille proche de ceux de dso3.py)
et affiche l'erreur COMPLÈTE si Google refuse.
Usage : python diag_quota.py [modele]        (GEMINI_API_KEY doit être définie)
"""
import os, sys, time

def main():
    key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
    if not key: raise SystemExit('Définissez d\'abord la clé :  $env:GEMINI_API_KEY="..."')
    model = sys.argv[1] if len(sys.argv) > 1 else "gemini-3.5-flash"
    from google import genai
    from google.genai import types
    client = genai.Client(api_key=key)
    cfg = types.GenerateContentConfig(temperature=0.0, max_output_tokens=300, response_mime_type="application/json")
    petit = 'Reply with this JSON only: {"ok": true}'
    gros = "Context line about a commit diff and an alert. " * 600 + '\nReply with this JSON only: {"ok": true}'      # environ 6 000 tokens
    print(f"modèle testé : {model}\n")
    for nom, prompt in (("PETIT prompt (~20 tokens)", petit), ("GROS prompt (~6 000 tokens, comme dso3.py)", gros)):
        t0 = time.time()
        try:
            r = client.models.generate_content(model=model, contents=prompt, config=cfg)
            print(f"[OK]     {nom} : {time.time() - t0:.1f}s -> {(r.text or '').strip()[:30]}")
        except Exception as e:
            print(f"[ÉCHEC]  {nom}\n----- MESSAGE COMPLET -----\n{e}\n---------------------------")
        time.sleep(3)

if __name__ == "__main__":
    main()
