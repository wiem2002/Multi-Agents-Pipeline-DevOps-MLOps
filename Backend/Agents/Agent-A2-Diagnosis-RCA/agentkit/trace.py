"""Traçabilité d'un épisode d'agent : console en direct + JSON + page HTML autonome.

Chaque pensée, appel d'outil, observation, validation et repli est horodaté. La page HTML sert à
la démonstration (montrer le raisonnement de l'agent pas à pas) et à l'audit (Gouvernance & Audit).
"""
from __future__ import annotations

import html
import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

try:
    from rich.console import Console
    _CON = Console(highlight=False, soft_wrap=True)
except ImportError:  # pragma: no cover
    _CON = None


def _p(text: str, style: str = "") -> None:
    if _CON is not None:
        _CON.print(text, style=style, markup=False)
    else:
        print(text)


ICONS = {"thought": "🧠", "tool_call": "🔧", "observation": "📦", "validation": "🛡", "nudge": "↩",
         "handoff": "⚠", "final": "✅", "error": "✖", "bus": "📨"}


@dataclass
class Trace:
    agent: str
    task: str
    brain: str
    verbose: bool = True
    events: list[dict] = field(default_factory=list)
    t0: float = field(default_factory=time.time)
    meta: dict = field(default_factory=dict)
    artifacts: list[dict] = field(default_factory=list)   # {"title", "svg"|"md"} produits par les outils

    def add(self, kind: str, step: int, **data) -> None:
        ev = {"t": round(time.time() - self.t0, 3), "kind": kind, "step": step, **data}
        self.events.append(ev)
        if self.verbose:
            self._console(ev)

    def _console(self, ev: dict) -> None:
        k, s = ev["kind"], ev["step"]
        if k == "thought" and ev.get("text"):
            _p(f"  [{s:02d}] 🧠 {ev['text'][:220]}", "italic cyan")
        elif k == "tool_call":
            args = json.dumps(ev["args"], ensure_ascii=False)
            _p(f"  [{s:02d}] 🔧 {ev['name']}({args[:160]}{'…' if len(args) > 160 else ''})", "bold yellow")
        elif k == "observation":
            _p(f"       📦 {ev.get('summary', '')[:200]}  ({ev.get('latency_ms', 0)} ms)",
               "green" if ev.get("ok") else "red")
        elif k == "validation":
            if ev.get("accepted"):
                _p("       🛡 validateur : ACCEPTÉ", "bold green")
            else:
                _p(f"       🛡 validateur : REFUSÉ → {ev.get('errors')}", "bold red")
        elif k == "nudge":
            _p(f"  [{s:02d}] ↩ relance : {ev['text']}", "magenta")
        elif k == "handoff":
            _p(f"  [{s:02d}] ⚠ repli sur le cerveau expert : {ev['reason']}", "bold magenta")
        elif k == "bus":
            _p(f"       📨 {ev['src']} → {ev['dst']} : {ev['intent']}", "blue")
        elif k == "error":
            _p(f"  [{s:02d}] ✖ {ev['text']}", "bold red")

    # ── sérialisation ─────────────────────────────────────────────────────────────────────
    def to_dict(self) -> dict:
        return {"agent": self.agent, "task": self.task, "brain": self.brain, "meta": self.meta,
                "events": self.events, "artifacts": self.artifacts, "duration_s": round(time.time() - self.t0, 2)}

    def save(self, out_dir: Path, slug: str, report_md: str | None = None) -> tuple[Path, Path]:
        out_dir.mkdir(parents=True, exist_ok=True)
        jp = out_dir / f"{slug}.json"
        hp = out_dir / f"{slug}.html"
        d = self.to_dict()
        d["report_md"] = report_md
        jp.write_text(json.dumps(d, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
        hp.write_text(render_html(d), encoding="utf-8")
        write_index(out_dir)
        return jp, hp


# ─────────────────────────────────────────────────────────────────────────────────────────
CSS = """
:root{--bg:#f6f7fb;--card:#fff;--ink:#1d2433;--muted:#5d6b82;--line:#e3e7ef;--accent:#4f46e5;
--ok:#0f9d58;--bad:#d93025;--warn:#c77700;--tool:#a15c00;--think:#0b7285;--code:#f1f3f8}
@media (prefers-color-scheme:dark){:root:not([data-theme=light]){--bg:#0f1320;--card:#171c2c;--ink:#e6e9f2;
--muted:#9aa5bd;--line:#2a3147;--accent:#8b85ff;--ok:#3ddc84;--bad:#ff6b5e;--warn:#ffb74d;--tool:#ffb74d;
--think:#5fd3e6;--code:#10162a}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.55 system-ui,-apple-system,
"Segoe UI",Roboto,sans-serif}main{max-width:1040px;margin:0 auto;padding:28px 16px 64px}
h1{font-size:24px;margin:0 0 4px}h2{font-size:17px;margin:28px 0 12px}.sub{color:var(--muted)}
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:16px 18px;margin:12px 0}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:10px;margin-top:14px}
.kpi{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:10px 12px}
.kpi b{display:block;font-size:20px}.kpi.wide{grid-column:span 2}.kpi span{color:var(--muted);font-size:12px;text-transform:uppercase;letter-spacing:.04em}
.pill{display:inline-block;padding:2px 10px;border-radius:999px;font-weight:600;font-size:13px;border:1px solid currentColor}
.ok{color:var(--ok)}.bad{color:var(--bad)}.warn{color:var(--warn)}
.chips{display:flex;flex-wrap:wrap;gap:6px;margin-top:8px}.chip{font:12px ui-monospace,Menlo,monospace;padding:3px 8px;
border-radius:8px;background:var(--code);border:1px solid var(--line)}
.tl{position:relative;margin-left:14px;border-left:2px solid var(--line);padding-left:18px}
.ev{position:relative;margin:10px 0}.ev:before{content:attr(data-icon);position:absolute;left:-31px;top:2px;
width:24px;height:24px;border-radius:50%;background:var(--card);border:1px solid var(--line);display:grid;
place-items:center;font-size:13px}.ev .h{font-size:12px;color:var(--muted)}
.thought{color:var(--think);font-style:italic}.call{font:13px ui-monospace,Menlo,monospace;color:var(--tool);
word-break:break-word}details{margin-top:4px}summary{cursor:pointer;color:var(--muted);font-size:13px}
pre{background:var(--code);border:1px solid var(--line);border-radius:10px;padding:10px;overflow:auto;
font:12px/1.45 ui-monospace,Menlo,monospace;max-height:420px;white-space:pre-wrap;word-break:break-word}
.val{font-weight:600}.report h1{font-size:20px}.report h2{font-size:16px}.report code{background:var(--code);
padding:1px 5px;border-radius:5px;font-size:13px}.report li{margin:3px 0}
table{border-collapse:collapse;width:100%;font-size:14px}td,th{border-bottom:1px solid var(--line);padding:6px 8px;text-align:left}
a{color:var(--accent)}footer{margin-top:40px;color:var(--muted);font-size:12px}
"""


def md_to_html(md: str) -> str:
    """Markdown minimal (titres, listes, gras, code) → HTML."""
    out, in_list = [], False
    for line in md.splitlines():
        esc = html.escape(line)
        esc = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", esc)
        esc = re.sub(r"`(.+?)`", r"<code>\1</code>", esc)
        m = re.match(r"^(#{1,3}) (.*)", esc)
        is_item = re.match(r"^\s*[-*] (.*)", esc) or re.match(r"^\s*\d+\. (.*)", esc)
        if is_item and not in_list:
            out.append("<ul>")
            in_list = True
        if not is_item and in_list:
            out.append("</ul>")
            in_list = False
        if m:
            lvl = len(m.group(1)) + 1
            out.append(f"<h{lvl}>{m.group(2)}</h{lvl}>")
        elif is_item:
            out.append(f"<li>{is_item.group(1)}</li>")
        elif esc.strip():
            out.append(f"<p>{esc}</p>")
    if in_list:
        out.append("</ul>")
    return "\n".join(out)


def render_html(d: dict) -> str:
    ev = d["events"]
    calls = [e for e in ev if e["kind"] == "tool_call"]
    final = next((e for e in reversed(ev) if e["kind"] == "final"), {})
    status = final.get("status", d.get("meta", {}).get("status", "?"))
    cls = "ok" if status in {"DIAGNOSIS_PROPOSED", "ASSESSMENT_READY", "ACCEPTED"} else \
        "warn" if "REVIEW" in status or "INSUFFICIENT" in status else "bad"
    repairs = sum(1 for e in ev if e["kind"] == "validation" and not e.get("accepted"))
    handoffs = [e for e in ev if e["kind"] == "handoff"]
    kpis = [("statut", f'<span class="pill {cls}">{html.escape(status)}</span>'),
            ("appels d'outils", len(calls)), ("tours", max([e["step"] for e in ev] or [0])),
            ("auto-corrections", repairs), ("durée", f"{d['duration_s']} s"),
            ("replis", len(handoffs))]
    rows = []
    for e in ev:
        k = e["kind"]
        icon = ICONS.get(k, "•")
        head = f'<div class="h">tour {e["step"]} · t+{e["t"]:.1f}s · {k}</div>'
        if k == "thought":
            if not e.get("text"):
                continue
            body = f'<div class="thought">{html.escape(e["text"])}</div>'
        elif k == "tool_call":
            body = (f'<div class="call">{html.escape(e["name"])}('
                    f'{html.escape(json.dumps(e["args"], ensure_ascii=False))})</div>')
        elif k == "observation":
            res = json.dumps(e.get("result"), indent=1, ensure_ascii=False, default=str)
            body = (f'<div class="{"ok" if e.get("ok") else "bad"}">{html.escape(e.get("summary", ""))}'
                    f' <span class="sub">({e.get("latency_ms", 0)} ms)</span></div>'
                    f'<details><summary>observation complète</summary><pre>{html.escape(res)}</pre></details>')
        elif k == "validation":
            body = ('<div class="val ok">validateur : ACCEPTÉ</div>' if e.get("accepted") else
                    f'<div class="val bad">validateur : REFUSÉ</div><pre>{html.escape(json.dumps(e.get("errors"), indent=1, ensure_ascii=False))}</pre>')
        elif k == "handoff":
            body = f'<div class="val warn">repli sur le cerveau expert : {html.escape(e["reason"])}</div>'
        elif k == "nudge":
            body = f'<div class="warn">relance : {html.escape(e["text"])}</div>'
        elif k == "bus":
            body = f'<div>{html.escape(e["src"])} → {html.escape(e["dst"])} · <b>{html.escape(e["intent"])}</b></div>'
        elif k == "final":
            body = f'<div class="val {cls}">fin de l\'épisode : {html.escape(status)}</div>'
        else:
            body = f'<div>{html.escape(str(e.get("text", "")))}</div>'
        rows.append(f'<div class="ev" data-icon="{icon}">{head}{body}</div>')
    ideas = d.get("meta", {}).get("ideas", {})
    chips = "".join(f'<span class="chip">{i + 1}. {html.escape(c["name"])}'
                    + (f' <b>· {html.escape(ideas[c["name"]])}</b>' if ideas.get(c["name"]) else "") + '</span>'
                    for i, c in enumerate(calls))
    used = sorted({ideas[c["name"]] for c in calls if ideas.get(c["name"])})
    idea_line = (f'<div class="sub" style="margin-top:8px">Idées mobilisées dans cet épisode : '
                 f'<b>{html.escape(", ".join(used))}</b></div>') if used else ""
    arts = ""
    for a in d.get("artifacts") or []:
        inner = a["svg"] if a.get("svg") else md_to_html(a.get("md", ""))
        arts += (f'<h2>{html.escape(a.get("title", "Artefact"))}</h2><div class="card report" '
                 f'style="overflow:auto">{inner}</div>')
    report = f'<h2>Rapport produit</h2><div class="card report">{md_to_html(d["report_md"])}</div>' if d.get("report_md") else ""
    kp = "".join(f'<div class="kpi{" wide" if a == "statut" else ""}"><span>{html.escape(str(a))}</span><b>{b}</b></div>'
                 for a, b in kpis)
    return f"""<!doctype html><html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Trace {html.escape(d['agent'])}</title>
<style>{CSS}</style></head><body><main>
<div class="sub">AgentDeploy · trace d'exécution d'agent</div>
<h1>{html.escape(d['agent'])}</h1>
<div class="sub">Cerveau : <b>{html.escape(d['brain'])}</b></div>
<div class="kpis">{kp}</div>
<div class="card"><div class="sub">Tâche reçue</div><div>{html.escape(d['task'])}</div>
<div class="chips">{chips}</div>{idea_line}</div>
{report}
{arts}
<h2>Raisonnement pas à pas</h2><div class="tl">{''.join(rows)}</div>
<footer>Données SYNTHÉTIQUES · aucun outil n'a modifié la production (lecture seule) · trace JSON à côté de ce fichier.</footer>
</main></body></html>"""


def write_index(out_dir: Path) -> Path:
    items = []
    for jp in sorted(out_dir.glob("*.json")):
        try:
            d = json.loads(jp.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        fin = next((e for e in reversed(d.get("events", [])) if e["kind"] == "final"), {})
        n_calls = sum(1 for e in d.get("events", []) if e["kind"] == "tool_call")
        items.append(f"<tr><td><a href='{jp.stem}.html'>{html.escape(jp.stem)}</a></td><td>{html.escape(d['agent'])}</td>"
                     f"<td>{html.escape(d['task'][:90])}</td><td>{html.escape(fin.get('status', '?'))}</td>"
                     f"<td>{n_calls}</td><td>{html.escape(d['brain'][:60])}</td></tr>")
    page = f"""<!doctype html><html lang="fr"><head><meta charset="utf-8"><meta name="viewport"
content="width=device-width,initial-scale=1"><title>Traces AgentDeploy</title><style>{CSS}</style></head><body><main>
<h1>Traces des agents A2 / A6</h1><div class="sub">Chaque ligne = un épisode (tâche → outils → rapport validé)</div>
<div class="card" style="overflow:auto"><table><tr><th>trace</th><th>agent</th><th>tâche</th><th>statut</th><th>outils</th><th>cerveau</th></tr>
{''.join(items)}</table></div></main></body></html>"""
    p = out_dir / "index.html"
    p.write_text(page, encoding="utf-8")
    return p
