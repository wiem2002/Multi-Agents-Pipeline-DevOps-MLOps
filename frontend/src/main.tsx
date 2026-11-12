import React from "react";
import ReactDOM from "react-dom/client";
import { HashRouter, Route, Routes } from "react-router-dom";
import Layout from "./components/Layout";
import ErrorBoundary from "./components/ErrorBoundary";
import "./index.css";
import { discoverPeers } from "./lib/api";
import { PrefsProvider } from "./lib/prefs";
import Agents from "./pages/Agents";
import Collaboration from "./pages/Collaboration";
import Dashboard from "./pages/Dashboard";
import Settings from "./pages/Settings";
import { Traces, TraceView } from "./pages/Traces";
import IncidentDetail from "./pages/a2/IncidentDetail";
import Incidents from "./pages/a2/Incidents";
import Review from "./pages/a2/Review";
import Assess from "./pages/a6/Assess";
import Cascade from "./pages/a6/Cascade";
import History from "./pages/a6/History";
import ServiceDetail from "./pages/a6/ServiceDetail";
import Services from "./pages/a6/Services";
import FinOpsModules from "./pages/a7/FinOpsModules";
import Optimizer from "./pages/a7/Optimizer";
import Proposals from "./pages/a7/Proposals";
import Observability from "./pages/a1/Observability";
import Anomalies from "./pages/a1/Anomalies";
import EvaluationA1 from "./pages/a1/Evaluation";
import Sources from "./pages/a1/Sources";
import Remediation from "./pages/a5/Remediation";
import CodeRepair from "./pages/a3/CodeRepair";

// Liaison automatique : la console apprend aupres de chaque agent l'adresse de l'autre (A6_URL / A2_URL de leur .env).
discoverPeers();
setInterval(discoverPeers, 30000);

// Démarrage propre et frais de l'application ("fresh tout app")
try {
  [
    "agentdeploy.gitUrl",
    "agentdeploy.repo",
    "agentdeploy.workflow",
    "agentdeploy.runner",
    "agentdeploy.scanInfo",
    "agentdeploy.activeWorkflow",
  ].forEach((k) => localStorage.removeItem(k));
} catch {
  /* ignore */
}

// HashRouter : fonctionne tel quel quand dist/ est servi par api_a6.py / api_a2.py (aucune réécriture d'URL nécessaire).
ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <ErrorBoundary>
      <PrefsProvider>
        <HashRouter>
          <Layout>
            <ErrorBoundary>
              <Routes>
                <Route path="/" element={<Dashboard />} />
                <Route path="/agents" element={<Agents />} />
                <Route path="/collab" element={<Collaboration />} />
                <Route path="/a1/observability" element={<Observability />} />
                <Route path="/a1/anomalies" element={<Anomalies />} />
                <Route path="/a1/evaluation" element={<EvaluationA1 />} />
                <Route path="/a1/sources" element={<Sources />} />
                <Route path="/a6/services" element={<Services />} />
                <Route path="/a6/services/:id" element={<ServiceDetail />} />
                <Route path="/a6/assess" element={<Assess />} />
                <Route path="/a6/cascade" element={<Cascade />} />
                <Route path="/a6/history" element={<History />} />
                <Route path="/a2/incidents" element={<Incidents />} />
                <Route path="/a2/incidents/:id" element={<IncidentDetail />} />
                <Route path="/a2/review" element={<Review />} />
                <Route path="/a3/repair" element={<CodeRepair />} />
                <Route path="/a7/optimizer" element={<Optimizer />} />
                <Route path="/a7/proposals" element={<Proposals />} />
                <Route path="/a7/finops" element={<FinOpsModules />} />
                <Route path="/a5/remediation" element={<Remediation />} />
                <Route path="/traces" element={<Traces />} />
                <Route path="/traces/:agent/:slug" element={<TraceView />} />
                <Route path="/settings" element={<Settings />} />
                <Route path="*" element={<Dashboard />} />
              </Routes>
            </ErrorBoundary>
          </Layout>
        </HashRouter>
      </PrefsProvider>
    </ErrorBoundary>
  </React.StrictMode>,
);
