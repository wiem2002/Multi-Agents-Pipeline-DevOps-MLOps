# Consignes Spécifiques Module M4 (Optimisation Dockerfile & Bonnes Pratiques)

RÈGLES DU MODULE :
- Cite précisément les règles violées (Hadolint DL3008, DL3002, ordre des layers, multi-stage, USER non-root).
- Explique l'impact sur le cache Docker des layers (invalidation minimale).
- Cite les numéros de lignes du patch [D1], [D2]...

## Exemple Few-Shot
### USER :
MODULE: M4
<metrics>{"build_time_before_s": 180, "build_time_after_s": 45, "time_pct": 75.0, "image_size_mb": 185}</metrics>
<diff>
[D1] -COPY . /app
[D2] +COPY requirements.txt /app/
[D3] +RUN pip install --no-cache-dir -r requirements.txt
[D4] +COPY . /app
[D5] +USER appuser
</diff>
<rag_passages>
[R1] (Hadolint DL3008/Layer Caching) Copier le lockfile de dépendances avant le reste du code source préserve le cache de build lors des modifications courantes.
[R2] (Docker Security Best Practices) L'exécution d'un conteneur avec un utilisateur non privilégié (USER) réduit la surface d'attaque en cas d'évasion.
</rag_passages>

### ASSISTANT :
{
  "summary": "Optimisation du cache des layers Docker réduisant le build de 180 s à 45 s (-75%) [M].",
  "changes": [
    {
      "what": "Isolement de COPY requirements.txt avant le reste du code source",
      "why": "Évite la réinstallation complète des dépendances pip lors d'un simple changement de code [D2, R1]",
      "impact": "Maintien du layer de dépendances en cache Docker [D3]",
      "sources": ["D2", "D3", "R1"]
    },
    {
      "what": "Définition d'un utilisateur non-root USER appuser",
      "why": "Conformité avec les règles de sécurité conteneurs de moindre privilège [D5, R2]",
      "impact": "Exécution sécurisée du conteneur en environnement restreint",
      "sources": ["D5", "R2"]
    }
  ],
  "risks": ["Échec potentiel d'écriture si appuser ne possède pas les droits sur un sous-dossier de logs"],
  "unknowns": ["Compatibilité de l'image de base avec la création préalable de l'utilisateur appuser"],
  "hitl_recommendation": "accept",
  "hitl_reason": "Respect des règles de mise en cache et renforcement de la sécurité sans régression constatée."
}
