"""Mesure l'effet d'un patch : taille d'image, temps de build à froid, et temps de RECONSTRUCTION après modification du code
(là où l'ordre des couches compte).  NÉCESSITE Docker.  NON TESTÉ dans l'environnement de développement de ce module.
Usage : python -m modules.docker_optimizer.measure <dossier_contexte> <Dockerfile_original> <Dockerfile_patché>
Le contexte est copié dans un dossier temporaire ; les deux Dockerfiles sont des chemins de fichiers."""
import json, shutil, subprocess, sys, tempfile, time
from pathlib import Path


def sh(cmd, cwd=None):
    t = time.time(); r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True); return r, time.time() - t


def touch_source(ctx: Path):
    for ext in ("*.py", "*.js", "*.ts", "*.go", "*.java"):
        for f in ctx.rglob(ext):
            if ".git" not in f.parts and "node_modules" not in f.parts:
                f.write_text(f.read_text(errors="ignore") + "\n# touch\n", encoding="utf-8"); return str(f)
    return None


def measure(ctx: Path, dockerfile: Path, tag: str) -> dict:
    work = Path(tempfile.mkdtemp()) / "ctx"; shutil.copytree(ctx, work, ignore=shutil.ignore_patterns(".git"))
    df = work / "Dockerfile.measure"; shutil.copy(dockerfile, df)
    cmd = ["docker", "build", "-f", str(df), "-t", tag, str(work)]
    r1, t_cold = sh(cmd + ["--no-cache"])
    if r1.returncode: return {"error": r1.stderr[-400:]}
    size = int(sh(["docker", "image", "inspect", tag, "--format", "{{.Size}}"])[0].stdout.strip())
    touched = touch_source(work)
    r2, t_rebuild = sh(cmd)
    return {"image_size_mb": round(size / 1e6, 1), "cold_build_s": round(t_cold, 1),
            "rebuild_after_code_change_s": round(t_rebuild, 1), "touched_file": touched}


def main():
    ctx, orig, patched = map(Path, sys.argv[1:4])
    a, b = measure(ctx, orig, "m4-orig"), measure(ctx, patched, "m4-patched")
    rep = {"original": a, "patched": b}
    if "error" not in a and "error" not in b:
        rep["reduction_pct"] = {k: round(100 * (1 - b[k] / a[k]), 1) for k in ("image_size_mb", "cold_build_s", "rebuild_after_code_change_s")}
    print(json.dumps(rep, indent=2))


if __name__ == "__main__":
    main()
