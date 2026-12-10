"""Resumen de la colección (collection_summary.md): tabla por paper (código) + observaciones entre papers (UNA llamada del modelo,
validada por código: solo se aceptan referencias a papers y afirmaciones que existen)."""
from __future__ import annotations

import collections
import hashlib
import json
import logging
import os

from . import prompts
from .config import Settings, strong_model
from .llm import LLM, LLMError
from .metrics import Metrics
from .schemas import LlmCollection

log = logging.getLogger(__name__)


def _load(out_root: str) -> list[tuple[dict, dict]]:
    res = []
    for d in sorted(os.listdir(out_root)):
        rp, mp = (os.path.join(out_root, d, f) for f in ("review.json", "metrics.json"))
        if os.path.isfile(rp) and os.path.isfile(mp):
            res.append((json.load(open(rp, encoding="utf-8")), json.load(open(mp, encoding="utf-8"))))
    return res


def _digest(rows) -> str:
    out = []
    for r, _ in rows:
        claims = "\n".join(f"  #{c['number']} [{c['verdict']}] {c['text'][:260]}" for c in r["claims"])
        miss = "; ".join(m["item"][:90] for m in r["missing_information"][:4])
        out.append(f"=== PAPER {r['paper_id']} — {r['title']} ({r['field_of_study']}) ===\nSummary: {r['summary'][:700]}\nClaims:\n{claims}\nMissing information: {miss}")
    return "\n\n".join(out)


def _shared_files(out_root: str, rows, input_root: str | None) -> list[str]:
    """Archivos de datos con contenido idéntico en más de un paper (hash), calculado sobre la carpeta de entrada."""
    if not input_root:
        return []
    seen: dict[str, list[str]] = collections.defaultdict(list)
    for r, _ in rows:
        base = os.path.join(input_root, r["paper_id"])
        for f in r.get("data_files", []):
            p = os.path.join(base, *f["path"].split("/"))
            if os.path.isfile(p):
                seen[hashlib.sha256(open(p, "rb").read()).hexdigest()].append(f"{r['paper_id']}:{f['path']}")
    return [" = ".join(v) for v in seen.values() if len({x.split(':')[0] for x in v}) > 1]


async def write_collection_summary(out_root: str, llm: LLM, st: Settings, lang: str, input_root: str | None = None) -> str | None:
    rows = _load(out_root)
    if not rows:
        return None
    L = ["# Collection summary", "", f"Papers reviewed: {len(rows)}", "", "## Overview by paper", "",
         "| Paper | Verified | Contradicted | Cannot be assessed | Recommendation (confidence) | Time (s) | Cost (USD, estimated) | Model calls (from cache) | Tokens in/out (live calls) | Models requested → served |",
         "|---|---|---|---|---|---|---|---|---|---|"]
    tot_cost = tot_time = tot_uncached = 0.0
    any_cached = False
    for r, m in rows:
        cnt = collections.Counter(c["verdict"] for c in r["claims"])
        t = m["totals"]
        tot_cost += t["cost_usd"]
        tot_time += t.get("wall_seconds", 0)
        hits, calls = t.get("cache_hits", 0), t.get("model_calls", 0)
        tot_uncached += t.get("cost_if_uncached_usd", t["cost_usd"])
        any_cached = any_cached or hits > 0
        cache_note = f"{calls} ({hits})" + (" **partly cached: time and cost are NOT those of a cold run**" if hits else "")
        cost_cell = f"{t['cost_usd']:.3f}" + (f" (uncached equivalent {t.get('cost_if_uncached_usd', 0):.3f})" if hits else "")
        md = m.get("models", {})
        L.append(f"| {r['paper_id']} | {cnt.get('verified', 0)} | {cnt.get('contradicted', 0)} | {cnt.get('cannot_assess', 0)} | "
                 f"{r['recommendation']} ({r['confidence']}) | {t.get('wall_seconds', 0):.0f} | {cost_cell} | {cache_note} | {t['input_tokens']:,}/{t['output_tokens']:,} | "
                 f"{', '.join(md.get('requested', []))} → {', '.join(md.get('served', [])) or 'n/a'} |")
    L += ["", f"**Total:** {tot_time:.0f} s · ${tot_cost:.3f} (live calls)" +
          (f" · uncached equivalent ${tot_uncached:.3f}. **Some calls were served from the disk cache, so these are not cold-run figures** (a cold run has no cached calls)." if any_cached
           else " · all calls were live (cold run)."), "", "### Per-paper flags", ""]
    for r, m in rows:
        c = m.get("citations", {})
        majors = [i["title"] for i in r["issues"] if i["severity"] == "major"]
        L.append(f"- **{r['paper_id']}** — citations checked {c.get('citations_checked', 0)}, discarded {c.get('citations_discarded', 0)}, repaired {c.get('citations_repaired', 0)}; "
                 f"stat checks discarded (unlocatable/not in claim): {c.get('stat_checks_discarded_unlocatable', 0)}/{c.get('stat_checks_discarded_not_in_claim', 0)}; "
                 f"unsupported figures removed: {c.get('unsupported_figures_removed', 0)}; major issues: {'; '.join(majors) or 'none'}"
                 + (f"; degraded: {r['degraded_parts']}" if r.get("degraded_parts") else ""))
    shared = _shared_files(out_root, rows, input_root)
    shared_lines = [f"- identical file content (SHA-256): {s}" for s in shared]

    cross = None
    cm = Metrics("collection")
    if len(rows) >= 2:
        try:
            cross = await llm.generate(stage="collection", spec=strong_model(), system=prompts.SYSTEM_RULES,
                                       prompt=prompts.collection_prompt(_digest(rows), lang), schema=LlmCollection,
                                       metrics=cm, thinking_budget=st.thinking_assess)
        except LLMError as e:
            L += ["", f"_Cross-paper analysis could not be produced: {str(e)[:150]}_"]
    if cross is not None:
        valid = {r["paper_id"]: {c["number"] for c in r["claims"]} for r, _ in rows}

        def ok(f) -> bool:
            if not f.papers or any(p not in valid for p in f.papers):
                return False
            for ref in f.claims:
                pid, _, num = ref.partition("#")
                if pid not in valid or not num.strip().isdigit() or int(num) not in valid[pid]:
                    return False
            return True

        L += ["", "_The following cross-paper observations are model-derived from the claim lists above (no new evidence); only references to existing papers and claims are kept._"]
        good_c = [f for f in cross.contradictions if ok(f)]
        good_s = [f for f in cross.shared_data if ok(f)]
        L += ["", "## Conflicting findings between papers", ""] + ([f"- {', '.join(f.claims) or ', '.join(f.papers)}: {f.description}" for f in good_c] or ["- none identified"])
        L += ["", "## Studies that share data", ""] + (shared_lines + [f"- {', '.join(f.claims) or ', '.join(f.papers)}: {f.description}" for f in good_s] or ["- none identified"])
        L += ["", "## Additional evidence needed", ""] + ([f"- {t}" for t in cross.additional_tests] or ["- none identified"])
    if cross is None:      # menos de 2 papers o fallo del análisis: los tres apartados existen siempre
        L += ["", "## Conflicting findings between papers", "", "- none identified (cross-paper analysis not available)",
              "", "## Studies that share data", ""] + (shared_lines or ["- none identified"]) + ["", "## Additional evidence needed", "", "- none identified (cross-paper analysis not available)"]
    if cm.calls:
        json.dump(cm.to_dict(), open(os.path.join(out_root, "collection_metrics.json"), "w", encoding="utf-8"), indent=2, ensure_ascii=False)
        L += ["", f"_Cross-paper step cost: ${cm.totals()['cost_usd']:.3f} (estimated)._"]
    path = os.path.join(out_root, "collection_summary.md")
    open(path, "w", encoding="utf-8").write("\n".join(L) + "\n")
    return path
