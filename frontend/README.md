# Frontend AgentDeploy (template « Signal DevOps », jour / nuit)

Console web de la plateforme multi-agents : tableau de bord, fiabilité (A6), diagnostic (A2), revue humaine,
collaboration A2 ⇄ A6, traces d'audit. Les données viennent **en direct** des API des agents (`api_a6.py`, `api_a2.py`) :
rien n'est statique. Un agent éteint affiche « hors ligne » sans casser le reste de la page.

```powershell
cd frontend
npm install
npm run dev          # http://localhost:5173  (rechargement à chaud, pour développer)
npm run build        # crée dist/ → servi automatiquement par api_a6.py / api_a2.py sur http://localhost:8600/
```

Adresses des agents : par défaut, même machine que la page, ports **8600 (A6)** et **8601 (A2)**.
Pour un autre ordinateur : page **Paramètres** (enregistré dans le navigateur) ou `.env` du frontend :

```
VITE_A6_URL=http://192.168.1.23:8600
VITE_A2_URL=http://192.168.1.42:8601
```

## Pages

| Page | Agent | Ce qu'elle montre |
|---|---|---|
| Tableau de bord | A2 + A6 | latence p95 + prévision vs SLO, état des 10 services, activité des agents, indicateurs clés, incidents actifs |
| Agents | tous | les 7 agents de l'architecture : en ligne / non connecté, outils, cerveaux, intentions |
| Collaboration A2 ⇄ A6 | A2 + A6 | liaison à distance dans les deux sens, journal des messages, réglage des URL, test en un clic |
| Services & SLO, fiche service | A6 | signaux (latence, budget, drift, fraîcheur, reprise, récurrence) + « vu par A2 » |
| Évaluation | A6 | question libre → trace en direct (pensées, outils, validateur) → rapport |
| Cascade de panne | A6 | graphe de dépendances + propagation noisy-OR |
| Historique | A6 | mémoire longue durée (évaluations, incidents reçus de A2) |
| Incidents, fiche incident | A2 | preuves, logs, diagnostic avec trace en direct, graphe causal, simulation d'incident |
| Revue humaine | A2 | HITL : valider / rejeter → mémoire d'incidents + transmission à A6 |
| Traces & audit | A2 + A6 | toutes les traces, rejouables pas à pas |

En haut : recherche (Ctrl+K), **vue par rôle** (Ops, Dev, Data/ML, Sécurité, Direction → audience des rapports),
jour / nuit, couleur d'accent, alertes.

## Ajouter un agent (A1, A3, A4, A5, A7)

1. L'agent expose `GET /health` (et idéalement `POST /request`, `GET /api/traces`) — le plus simple est de copier
   `agentkit/webapi.py` et de s'inspirer de `api_a6.py`.
2. Lui donner un port dans `src/lib/api.ts` (`AGENTS`), puis ajouter ses pages dans `src/pages/<agent>/` et dans
   le menu (`src/components/Layout.tsx`).

Stack : React 18 · Vite 5 · TypeScript · Tailwind 3 · Recharts · lucide-react. Polices embarquées (fonctionne hors ligne).
