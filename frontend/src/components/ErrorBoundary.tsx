import React, { Component, ErrorInfo, ReactNode } from "react";
import { AlertTriangle, RefreshCw, Home } from "lucide-react";

interface Props {
  children: ReactNode;
}

interface State {
  hasError: boolean;
  error: Error | null;
}

export default class ErrorBoundary extends Component<Props, State> {
  public state: State = {
    hasError: false,
    error: null,
  };

  private handleHashChange = () => {
    if (this.state.hasError) {
      this.setState({ hasError: false, error: null });
    }
  };

  public componentDidMount() {
    window.addEventListener("hashchange", this.handleHashChange);
    window.addEventListener("popstate", this.handleHashChange);
  }

  public componentWillUnmount() {
    window.removeEventListener("hashchange", this.handleHashChange);
    window.removeEventListener("popstate", this.handleHashChange);
  }

  public static getDerivedStateFromError(error: Error): State {
    return { hasError: true, error };
  }

  public componentDidCatch(error: Error, errorInfo: ErrorInfo) {
    console.error("ErrorBoundary caught an unhandled error:", error, errorInfo);
  }

  public render() {
    if (this.state.hasError) {
      return (
        <div className="min-h-[60vh] flex items-center justify-center p-6 text-slate-200">
          <div className="w-full max-w-lg rounded-2xl border border-red-500/30 bg-slate-900/90 p-6 shadow-2xl text-center space-y-4">
            <div className="mx-auto grid h-12 w-12 place-items-center rounded-xl bg-red-500/20 text-red-400">
              <AlertTriangle className="h-6 w-6" />
            </div>
            <h2 className="text-lg font-bold text-white">Une erreur d'affichage est survenue</h2>
            <p className="text-[13px] text-slate-400">
              Le composant a rencontré un problème imprévu lors du rendu.
            </p>
            {this.state.error && (
              <pre className="text-left max-h-32 overflow-auto rounded-lg border border-slate-700 bg-slate-950 p-3 font-mono text-[11px] text-red-400 whitespace-pre-wrap break-all">
                {this.state.error.message}
              </pre>
            )}
            <div className="flex items-center justify-center gap-3 pt-2">
              <button
                type="button"
                onClick={() => window.location.reload()}
                className="btn-primary inline-flex items-center gap-2 px-4 py-2 text-[13px]"
              >
                <RefreshCw className="h-4 w-4" /> Recharger la page
              </button>
              <a
                href="#/"
                onClick={() => this.setState({ hasError: false, error: null })}
                className="btn-secondary inline-flex items-center gap-2 px-4 py-2 text-[13px]"
              >
                <Home className="h-4 w-4" /> Tableau de bord
              </a>
            </div>
          </div>
        </div>
      );
    }

    return this.props.children;
  }
}
