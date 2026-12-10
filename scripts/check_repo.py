"""Comprueba que lo que se va a subir al repositorio no contiene claves, papers, datos ni carpetas de salida.

Uso:  python scripts/check_repo.py          (revisa lo que git subiría: archivos seguidos + no ignorados)
Sale con código 1 si encuentra algo prohibido. No imprime nunca el valor de una clave.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FORBIDDEN_DIRS = ("cache", "output", "_old", "papers", "ai-robotix-hackathon", ".venv", "data", "supplements", ".claude")
FORBIDDEN_EXT = (".pdf", ".zip", ".xlsx", ".xls", ".rda", ".rds", ".csv", ".tsv", ".h5", ".h5ad", ".parquet", ".pen", ".log")
FORBIDDEN_NAMES = (".env", "CLAUDE.md")
KEY_PATTERNS = [re.compile(p) for p in (
    r"AIza[0-9A-Za-z_\-]{30,}",                              # clave de Google API
    r"AQ\.[0-9A-Za-z_\-]{30,}",                              # formato nuevo de clave Gemini
    r"sk-[A-Za-z0-9_\-]{30,}", r"ghp_[A-Za-z0-9]{30,}",
    r"(?i)GEMINI_API_KEY\s*=\s*[\"']?(?!\s|$|tu_|your|xxx|\.\.\.|<)[A-Za-z0-9_\-]{12,}",
)]
MAX_MB = 2.0


def candidate_files() -> list[str]:
    try:
        out = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"], cwd=ROOT,
                             capture_output=True, text=True, check=True).stdout.split("\n")
        return [f for f in out if f.strip()]
    except Exception:  # noqa: BLE001  (sin repo: se revisa todo el árbol salvo carpetas que nunca se suben)
        found = []
        for d, dirs, files in os.walk(ROOT):
            dirs[:] = [x for x in dirs if x not in (".git", ".venv", "__pycache__")]
            found += [os.path.relpath(os.path.join(d, f), ROOT).replace("\\", "/") for f in files]
        return found


def local_secret() -> str | None:
    """El valor real de la clave (solo para buscarlo en los archivos; jamás se imprime)."""
    v = os.environ.get("GEMINI_API_KEY")
    p = os.path.join(ROOT, ".env")
    if not v and os.path.exists(p):
        for line in open(p, encoding="utf-8", errors="ignore"):
            if line.strip().startswith("GEMINI_API_KEY"):
                v = line.split("=", 1)[1].strip().strip("\"'")
    return v if v and len(v) > 8 else None


def main() -> int:
    files = candidate_files()
    secret = local_secret()
    problems: list[str] = []
    for f in files:
        parts = f.replace("\\", "/").split("/")
        base = parts[-1]
        top = parts[0].lower()
        if top in FORBIDDEN_DIRS or top.startswith(("cache", "output", "_old", "_run")) \
                or any(p.lower() in ("cache", "_old", "data", "supplements") for p in parts[:-1]):
            problems.append(f"carpeta que no se sube: {f}")
            continue
        if base in FORBIDDEN_NAMES or base.lower().endswith(FORBIDDEN_EXT):
            problems.append(f"archivo que no se sube (clave, paper, dato o registro): {f}")
            continue
        path = os.path.join(ROOT, f)
        if not os.path.isfile(path):
            continue
        if os.path.getsize(path) > MAX_MB * 1024 * 1024:
            problems.append(f"archivo demasiado grande (> {MAX_MB} MB): {f}")
            continue
        try:
            text = open(path, encoding="utf-8", errors="ignore").read()
        except OSError:
            continue
        if secret and secret in text:
            problems.append(f"contiene el valor de la clave local: {f}")
        for pat in KEY_PATTERNS:
            if pat.search(text):
                problems.append(f"parece contener una clave de API: {f}")
                break
    print(f"Archivos revisados: {len(files)}")
    if problems:
        print("PROBLEMAS:")
        for p in sorted(set(problems)):
            print("  -", p)
        return 1
    print("OK: sin claves, papers, datos ni carpetas de salida en lo que se subiría.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
