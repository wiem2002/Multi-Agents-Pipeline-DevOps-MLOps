import { createContext, useContext, useEffect, useState, type ReactNode } from "react";

/** Préférences de l'interface : thème jour/nuit, couleur d'accent, vue par rôle, cerveau par défaut. */
export type Role = "Ops" | "Dev" | "Data/ML" | "Sécurité" | "Direction";
export const ROLES: Role[] = ["Ops", "Dev", "Data/ML", "Sécurité", "Direction"];
/** Rôle → audience comprise par les agents (A2 : sre | ml_engineer | product). */
export const AUDIENCE: Record<Role, "sre" | "ml_engineer" | "product"> = {
  Ops: "sre", Dev: "sre", "Data/ML": "ml_engineer", "Sécurité": "sre", Direction: "product",
};
export const ACCENTS = ["teal", "indigo", "violet", "orange", "blue"] as const;

type Prefs = {
  dark: boolean; toggleDark: () => void;
  accent: string; nextAccent: () => void;
  role: Role; setRole: (r: Role) => void;
  brain: string; setBrain: (b: string) => void;
};

const Ctx = createContext<Prefs>(null as any);

function load(key: string, dflt: string) {
  try { return localStorage.getItem(key) ?? dflt; } catch { return dflt; }
}
function save(key: string, v: string) {
  try { localStorage.setItem(key, v); } catch { /* */ }
}

export function PrefsProvider({ children }: { children: ReactNode }) {
  const [dark, setDark] = useState(() => document.documentElement.classList.contains("dark"));
  const [accent, setAccent] = useState(() => load("agentdeploy.accent", "teal"));
  const [role, setRoleState] = useState<Role>(() => load("agentdeploy.role", "Ops") as Role);
  const [brain, setBrainState] = useState(() => load("agentdeploy.brain", "auto"));

  useEffect(() => {
    document.documentElement.classList.toggle("dark", dark);
    save("agentdeploy.theme", dark ? "dark" : "light");
  }, [dark]);
  useEffect(() => {
    if (accent === "teal") document.documentElement.removeAttribute("data-accent");
    else document.documentElement.setAttribute("data-accent", accent);
    save("agentdeploy.accent", accent);
  }, [accent]);

  const value: Prefs = {
    dark, toggleDark: () => setDark((d) => !d),
    accent, nextAccent: () => setAccent((a) => ACCENTS[(ACCENTS.indexOf(a as any) + 1) % ACCENTS.length]),
    role, setRole: (r) => { setRoleState(r); save("agentdeploy.role", r); },
    brain, setBrain: (b) => { setBrainState(b); save("agentdeploy.brain", b); },
  };
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export const usePrefs = () => useContext(Ctx);
