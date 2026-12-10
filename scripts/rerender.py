"""Rehace SOLO la fase de redacción (dossier.md + collection_summary.md) desde los review.json / metrics.json de una corrida en frío,
sin llamar al modelo para los papers. Los tiempos, tokens y costos del dossier son los de la corrida en frío.

  python scripts/rerender.py --src _old/output_cold_final --dst output [--issues-from output_regen --only 01_]

--issues-from/--only: para los papers indicados, usa la lista de deficiencias de otra carpeta (regenerada con la caché
tras un cambio de regla de severidad); el resto del review.json es el de la corrida en frío.
"""
import argparse, asyncio, json, os, re, shutil, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from dotenv import load_dotenv  # noqa: E402

load_dotenv(os.path.join(ROOT, ".env"))
from reviewer import dossier  # noqa: E402
from reviewer.collection import write_collection_summary  # noqa: E402
from reviewer.config import Settings  # noqa: E402
from reviewer.evidence_rules import downgrade_inference  # noqa: E402
from reviewer.recommendation import apply_recommendation_rules  # noqa: E402
from reviewer.llm import LLM  # noqa: E402
from reviewer.schemas import PaperReview  # noqa: E402


def models_used(m: dict) -> dict[str, str]:
    used: dict[str, set[str]] = {}
    for c in m["calls"]:
        used.setdefault(c["stage"], set()).add(c["model"] if not c.get("served_model") or c["served_model"] == c["model"]
                                               else f"{c['model']} (served: {c['served_model']})")
    return {k: ", ".join(sorted(v)) for k, v in used.items()}


def update_counts(dst: str) -> None:
    """Sin modelo: reescribe por código solo los conteos de veredictos de la tabla de collection_summary.md (el análisis entre papers se conserva)."""
    path = os.path.join(dst, "collection_summary.md")
    text = open(path, encoding="utf-8").read()
    for d in sorted(os.listdir(dst)):
        rp = os.path.join(dst, d, "review.json")
        if not os.path.isfile(rp):
            continue
        r = json.load(open(rp, encoding="utf-8"))
        v = [c["verdict"] for c in r["claims"]]
        cells = " | ".join(str(v.count(k)) for k in ("verified", "contradicted", "cannot_assess"))
        text = re.sub(rf"(?m)^(\| {re.escape(r['paper_id'])} \| )\d+ \| \d+ \| \d+", lambda m: m.group(1) + cells, text)
    open(path, "w", encoding="utf-8").write(text)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True); ap.add_argument("--dst", required=True)
    ap.add_argument("--issues-from"); ap.add_argument("--only", default="")
    ap.add_argument("--lang", default="en")
    ap.add_argument("--no-llm", action="store_true", help="No llama al modelo: en el resumen de colección solo actualiza los conteos")
    a = ap.parse_args()
    for d in sorted(os.listdir(a.src)):
        sp = os.path.join(a.src, d)
        if not os.path.isfile(os.path.join(sp, "review.json")):
            continue
        dp = os.path.join(a.dst, d)
        os.makedirs(dp, exist_ok=True)
        rev = json.load(open(os.path.join(sp, "review.json"), encoding="utf-8"))
        met = json.load(open(os.path.join(sp, "metrics.json"), encoding="utf-8"))
        if a.issues_from and a.only and a.only in d:
            rev["issues"] = json.load(open(os.path.join(a.issues_from, d, "review.json"), encoding="utf-8"))["issues"]
        review = PaperReview.model_validate(rev)
        review.claims = [downgrade_inference(c, review.lang) for c in review.claims]
        review.recommendation, why = apply_recommendation_rules(review.recommendation, review.claims, review.issues)
        if why:
            print("recomendación ajustada:", d, why)
        open(os.path.join(dp, "review.json"), "w", encoding="utf-8").write(review.model_dump_json(indent=2))
        shutil.copyfile(os.path.join(sp, "metrics.json"), os.path.join(dp, "metrics.json"))
        if os.path.isdir(os.path.join(sp, "repro")):
            shutil.copytree(os.path.join(sp, "repro"), os.path.join(dp, "repro"), dirs_exist_ok=True)
        open(os.path.join(dp, "dossier.md"), "w", encoding="utf-8").write(dossier.render(review, met, models_used(met)))
        print("dossier:", d)
    if a.no_llm:
        update_counts(a.dst)
        return
    st = Settings(); llm = LLM(st)
    inp = os.path.join(ROOT, "ai-robotix-hackathon", "AI_Robotix_Hackathon_Papers")
    print("colección:", asyncio.run(write_collection_summary(a.dst, llm, st, a.lang, inp if os.path.isdir(inp) else None)))


if __name__ == "__main__":
    main()
