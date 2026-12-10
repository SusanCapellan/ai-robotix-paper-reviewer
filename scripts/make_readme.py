"""Genera README.md a partir de docs/README.template.md leyendo los metrics.json / review.json (no se escribe ningún número a mano).

Uso:
  python scripts/make_readme.py --cold _old/output_cold2 --final output [--old _old] [--out README.md]
    --cold   carpeta de la corrida EN FRÍO (caché vacía) cuyos tiempos/costos se publican
    --final  carpeta de la corrida final (se usa para veredictos finales y para el 'antes/después')
    --old    carpeta con corridas anteriores (para el fallo documentado)
"""
from __future__ import annotations

import argparse
import collections
import glob
import json
import os
import platform
import sys
from importlib import metadata

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LABEL = {"verified": "Verified", "contradicted": "Contradicted", "cannot_assess": "Cannot be assessed"}
REC = {"accept": "Accept", "minor_revision": "Minor revision", "major_revision": "Major revision", "reject": "Reject"}


def load(folder: str) -> dict[str, dict]:
    out = {}
    for d in sorted(glob.glob(os.path.join(folder, "*", "review.json"))):
        pid = os.path.basename(os.path.dirname(d))
        out[pid] = {"review": json.load(open(d, encoding="utf-8")),
                    "metrics": json.load(open(os.path.join(os.path.dirname(d), "metrics.json"), encoding="utf-8"))}
    return out


def verdicts(r: dict) -> str:
    c = collections.Counter(x["verdict"] for x in r["claims"])
    return " / ".join(str(c.get(k, 0)) for k in ("verified", "contradicted", "cannot_assess"))


def cold_table(cold: dict) -> str:
    rows = ["| Paper | Tiempo (s) | Costo estimado (USD) | Llamadas | Tokens entrada | Tokens salida | Verified / Contradicted / Cannot be assessed | Recomendación (confianza) |",
            "|---|---|---|---|---|---|---|---|"]
    tt = tc = ti = to = 0
    for pid, d in cold.items():
        t = d["metrics"]["totals"]
        tt += t["wall_seconds"]; tc += t["cost_usd"]; ti += t["input_tokens"]; to += t["output_tokens"]
        r = d["review"]
        rows.append(f"| {pid} | {t['wall_seconds']:.0f} | {t['cost_usd']:.3f} | {t['model_calls']} | {t['input_tokens']:,} | {t['output_tokens']:,} | "
                    f"{verdicts(r)} | {REC[r['recommendation']]} ({r['confidence']}) |")
    rows.append(f"| **Total** | **{tt:.0f}** | **{tc:.3f}** | | **{ti:,}** | **{to:,}** | | |")
    return "\n".join(rows)


def models_table(cold: dict) -> str:
    req, srv = collections.defaultdict(set), collections.defaultdict(set)
    for d in cold.values():
        for stage, m in d["metrics"]["models"]["by_stage"].items():
            req[stage] |= set(m["requested"]); srv[stage] |= set(m["served"])
    rows = ["| Etapa | Modelo pedido | Modelo servido (`model_version` del proveedor) |", "|---|---|---|"]
    for st in sorted(req):
        rows.append(f"| `{st}` | {', '.join(sorted(req[st]))} | {', '.join(sorted(srv[st])) or '—'} |")
    return "\n".join(rows)


def before_after(before: dict, after: dict, label_b: str, label_a: str) -> str:
    rows = [f"| Paper | {label_b} | {label_a} |", "|---|---|---|"]
    for pid in after:
        def cell(d):
            r = d[pid]["review"] if pid in d else None
            return "—" if not r else f"{verdicts(r)} · {REC[r['recommendation']]} ({r['confidence']})"
        rows.append(f"| {pid} | {cell(before)} | {cell(after)} |")
    return "\n".join(rows)


def failure_section(old: str, final: dict) -> str:
    """Fallo real: deficiencia 'major' sin respaldo (paper 04) + recomendación inestable (paper 03), con ejemplos de _old/."""
    lines = []
    ex = None
    for f in sorted(glob.glob(os.path.join(old, "*", "04_*", "review.json"))):
        r = json.load(open(f, encoding="utf-8"))
        for i in r["issues"]:
            if i["severity"] == "major":
                ex = (os.path.relpath(f, ROOT).replace("\\", "/"), r, i)
    if ex:
        path, r, i = ex
        lines.append(f"**Qué pasó.** En `{path}` la recomendación fue **{REC[r['recommendation']]}** a causa de una deficiencia marcada *major*: «{i['title']}». "
                     f"Descripción tal como quedó en el dossier: «{i['description']}». Sus citas validadas eran:")
        for e in i["evidence"]:
            lines.append(f"- `{e['source_id']}` {e['unit_id']} ({e['role']}): «{e['quote'][:200]}»")
        lines.append("")
        lines.append("Las dos citas existen literalmente en el paper (el validador de citas las aceptó), pero **ninguna muestra la inconsistencia**: "
                     "solo recogen las fracciones resumen (0,55 = 12/22 y 64 %), que son aritméticamente coherentes entre sí. Los datos por muestra que la descripción "
                     "dice contrastar (cuántas muestras están alteradas, sus nombres) **no aparecen en ninguna de las citas**. En una corrida posterior (`_old/output_cold2`) "
                     "el filtro de cifras quitó esa frase y quedó una descripción huérfana (“However, …”) con la etiqueta *major* intacta, y la recomendación seguía siendo Major revision. "
                     "**Causa:** el validador comprueba que la cita *exista*, no que *demuestre* el problema, y la severidad no dependía de las citas.")
        lines.append("")
    # recomendación del 03 entre corridas
    recs = []
    for f in sorted(glob.glob(os.path.join(old, "*", "03_*", "review.json"))) + [os.path.join(ROOT, "output", "03_Strittmatter_1993_APOE_Alzheimers", "review.json")]:
        if os.path.exists(f):
            r = json.load(open(f, encoding="utf-8"))
            rel = os.path.relpath(f, ROOT).replace("\\", "/")
            recs.append((rel.rsplit("/", 2)[0] + (" (final)" if not rel.startswith("_old") else ""), REC[r["recommendation"]], r["confidence"], verdicts(r)))
    if recs:
        lines.append("**Síntoma relacionado: recomendación inestable.** Mismo paper (03) y mismos archivos de entrada, corridas distintas (el código cambió entre algunas de ellas, pero el modelo y los datos son los mismos):")
        lines.append("")
        lines.append("| Corrida | Recomendación | Confianza | V / C / CA |")
        lines.append("|---|---|---|---|")
        for a, b, c, d in recs:
            lines.append(f"| `{a}` | {b} | {c} | {d} |")
        lines.append("")
    return "\n".join(lines)


def extra_cost(logs: list[str]) -> str:
    import re
    if not logs:
        return ""
    total = 0.0
    for f in logs:
        txt = open(f, encoding="utf-8", errors="ignore").read()
        total += sum(float(x) for x in re.findall(r"ok in [\d.]+s \(.*?~\$([\d.]+)\)", txt))
    return (f"Costo estimado de esas repeticiones (suma de las llamadas reales de {len(logs)} registros de ejecución): {total:.2f} USD. "
            "El cambio en la extracción obliga a volver a verificar las afirmaciones, por eso no es casi gratis.")


def determinism(dirs: list[str]) -> str:
    """Compara dos corridas en frío del mismo paper (veredictos, recomendación, lista de afirmaciones, costo)."""
    if len(dirs) != 2:
        return "_(no se proporcionaron corridas de comparación)_"
    A, B = (next(iter(load(d).values())) for d in dirs)
    ra, rb = A["review"], B["review"]
    same_list = [c["text"] for c in ra["claims"]] == [c["text"] for c in rb["claims"]]
    same_v = [(c["verdict"], c["confidence"]) for c in ra["claims"]] == [(c["verdict"], c["confidence"]) for c in rb["claims"]]
    rows = ["| | Corrida A | Corrida B |", "|---|---|---|",
            f"| Afirmaciones | {len(ra['claims'])} | {len(rb['claims'])} |",
            f"| Veredictos (V / C / CA) | {verdicts(ra)} | {verdicts(rb)} |",
            f"| Recomendación (confianza) | {REC[ra['recommendation']]} ({ra['confidence']}) | {REC[rb['recommendation']]} ({rb['confidence']}) |",
            f"| Deficiencias | {len(ra['issues'])} | {len(rb['issues'])} |",
            f"| Costo (USD) / tiempo (s) | {A['metrics']['totals']['cost_usd']:.3f} / {A['metrics']['totals']['wall_seconds']:.0f} | {B['metrics']['totals']['cost_usd']:.3f} / {B['metrics']['totals']['wall_seconds']:.0f} |"]
    note = (f"Lista de afirmaciones idéntica: **{'sí' if same_list else 'no'}**; veredictos y confianza por afirmación idénticos: **{'sí' if same_v else 'no'}**; "
            f"preguntas a los autores idénticas: **{'sí' if ra['questions_for_authors'] == rb['questions_for_authors'] else 'no'}**; "
            f"deficiencias idénticas: **{'sí' if [i['title'] for i in ra['issues']] == [i['title'] for i in rb['issues']] else 'no'}**.")
    return "\n".join(rows) + "\n\n" + note


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cold", required=True); ap.add_argument("--final", required=True)
    ap.add_argument("--old", default=os.path.join(ROOT, "_old")); ap.add_argument("--out", default=os.path.join(ROOT, "README.md"))
    ap.add_argument("--template", default=os.path.join(ROOT, "docs", "README.template.md"))
    ap.add_argument("--extra-logs", nargs="*", default=[], help="Registros (.log) de las corridas posteriores a la corrida en frío; se suma el costo de las llamadas reales")
    ap.add_argument("--py-tested", default="", help="Versiones de Python con las que se probó, p. ej. '3.14.6 (completo), 3.12.10 (instalación y pruebas)'")
    ap.add_argument("--det", nargs="*", default=[], help="Dos carpetas de salida de corridas en frío del mismo paper, para la sección de determinismo")
    a = ap.parse_args()
    cold, final = load(a.cold), load(a.final)
    def ver(p):
        try: return metadata.version(p)
        except Exception: return "?"
    vals = {
        "COLD_RUN": os.path.relpath(a.cold, ROOT).replace("\\", "/"),
        "COLD_TABLE": cold_table(cold), "MODELS_TABLE": models_table(cold),
        "FINAL_TABLE": cold_table(final), "BEFORE_AFTER": before_after(cold, final, "Corrida en frío (código previo)", "Corrida final (código actual)"),
        "SDK": f"google-genai {ver('google-genai')} · pydantic {ver('pydantic')} · PyMuPDF {ver('pymupdf')} · Python {platform.python_version()}",
        "AVG_COST": f"{sum(d['metrics']['totals']['cost_usd'] for d in cold.values()) / max(1, len(cold)):.2f}",
        "MAX_COST": f"{max(d['metrics']['totals']['cost_usd'] for d in cold.values()):.2f}",
        "AVG_TIME": f"{sum(d['metrics']['totals']['wall_seconds'] for d in cold.values()) / max(1, len(cold)) / 60:.1f}",
        "MAX_TIME": f"{max(d['metrics']['totals']['wall_seconds'] for d in cold.values()) / 60:.1f}",
        "COLL_COST": f"{sum(d['metrics']['totals']['cost_usd'] for d in cold.values()):.1f}",
        "COLL_TIME": f"{sum(d['metrics']['totals']['wall_seconds'] for d in cold.values()) / 60:.0f}",
        "N_COLD": str(len(cold)), "PY_TESTED": a.py_tested or platform.python_version(),
        "FAILURE": failure_section(a.old, final), "EXTRA_COST": extra_cost(a.extra_logs), "DETERMINISM": determinism(a.det),
    }
    tpl = open(a.template, encoding="utf-8").read()
    for k, v in vals.items():
        tpl = tpl.replace("{{" + k + "}}", v)
    left = [w for w in ("{{" + k + "}}" for k in vals) if w in tpl]
    open(a.out, "w", encoding="utf-8").write(tpl)
    print("README escrito en", a.out, "| marcadores sin sustituir:", left or "ninguno")
    return 0


if __name__ == "__main__":
    sys.exit(main())
