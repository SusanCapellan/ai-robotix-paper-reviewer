"""Orquestación de una revisión completa. Cada etapa es una función independiente y reemplazable.

  carga -> extracción (Flash) -> verificación por afirmación (fuerte, en paralelo + validador de citas)
        -> reproducción (enganche) -> evaluación (fuerte) -> [auditoría: pendiente] -> dossier
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time

from . import dossier
from .assess import assess_paper
from .claims import extract_claims
from .config import Settings, flash_model, strong_model
from .llm import LLM
from .metrics import Metrics
from .reproduce import reproduce_analyses
from .schemas import IssueResult, Level, PaperReview, Verdict
from .sources import load_paper, render_for_model
from .verify import verify_claims

log = logging.getLogger(__name__)


def _models_used(metrics: Metrics) -> dict[str, str]:
    used: dict[str, set[str]] = {}
    for c in metrics.calls:   # "pedido" y, si difiere, "servido" (model_version del proveedor)
        used.setdefault(c.stage, set()).add(c.model if not c.served_model or c.served_model == c.model
                                            else f"{c.model} (served: {c.served_model})")
    return {stage: ", ".join(sorted(m)) for stage, m in used.items()}


def discover_papers(input_dir: str) -> list[str]:
    """Si la carpeta contiene paper.pdf es un solo paper; si no, cada subcarpeta con paper.pdf es un paper."""
    input_dir = os.path.abspath(input_dir)
    if os.path.isfile(os.path.join(input_dir, "paper.pdf")):
        return [input_dir]
    subs = [os.path.join(input_dir, d) for d in sorted(os.listdir(input_dir)) if os.path.isdir(os.path.join(input_dir, d))]
    papers = [d for d in subs if os.path.isfile(os.path.join(d, "paper.pdf"))]
    # tolera papers sin el nombre exacto: subcarpetas con algún PDF
    skipped = [d for d in subs if d not in papers and any(f.lower().endswith(".pdf") for f in os.listdir(d))]
    return papers + skipped


async def review_paper(folder: str, out_root: str, lang: str, st: Settings, llm: LLM) -> PaperReview | None:
    paper_id = os.path.basename(os.path.abspath(folder))
    out_dir = os.path.join(out_root, paper_id)
    os.makedirs(out_dir, exist_ok=True)
    metrics = Metrics(paper_id)
    t0 = time.perf_counter()
    warnings: list[str] = []

    with metrics.stage("load"):
        bundle = await asyncio.to_thread(load_paper, folder, st)
        warnings += bundle.warnings
        sources_text, w = render_for_model(bundle, st.max_context_chars)
        warnings += w
    log.info("%s: %d sources, ~%d chars of context", paper_id, len(bundle.sources), len(sources_text))

    with metrics.stage("extract_claims"):
        ext, claims, w = await extract_claims(llm, st, bundle, sources_text, lang, metrics)
        warnings += w

    with metrics.stage("verify_claims"):
        claims = await verify_claims(llm, st, bundle, sources_text, claims, lang, metrics)

    with metrics.stage("reproduce"):
        repro, repro_note, claims = await reproduce_analyses(llm, st, bundle, claims, lang, metrics, sources_text, out_dir)

    with metrics.stage("assess"):
        assessment, issues, dropped = await assess_paper(llm, st, bundle, sources_text, claims, repro, repro_note, lang, metrics)

    # una afirmación explicada solo por redondeo va SIEMPRE al informe de deficiencias como imprecisión menor
    for c in claims:
        if c.imprecision and not any(c.number in i.related_claims and "imprecis" in (i.title + i.description).lower() for i in issues):
            issues.append(IssueResult(title=f"Imprecise wording of claim {c.number}", description=c.imprecision, severity="minor",
                                      related_claims=[c.number], evidence=[e for e in c.evidence if e.role in ("supports", "qualifies")][:3]))

    for c in claims:      # una desviación menor entre un recálculo y lo reportado va al informe de deficiencias como problema menor
        if c.deviation and not any(c.number in i.related_claims and "deviation" in (i.title + i.description).lower() for i in issues):
            issues.append(IssueResult(title=f"Minor deviation between a recomputation and the reported value (claim {c.number})",
                                      description=c.deviation, severity="minor", related_claims=[c.number],
                                      evidence=[e for e in c.evidence if e.role in ("supports", "qualifies", "context")][:3]))

    # reglas por código sobre la recomendación (el modelo propone; el código exige coherencia con veredictos y deficiencias)
    from .recommendation import apply_recommendation_rules
    proposed = assessment.recommendation
    final_rec, why = apply_recommendation_rules(proposed, claims, issues)
    if why:
        metrics.notes["recommendation_adjustment"] = {"proposed_by_model": proposed.value, "final": final_rec.value, "reasons": why}
        assessment.rationale = (assessment.rationale + (" " if assessment.rationale else "") +
                                ("[Automatic check: the recommendation was changed from " if lang == "en" else "[Comprobación automática: la recomendación se cambió de ")
                                + f"{proposed.value} → {final_rec.value}: " + "; ".join(why) + ".]")
        assessment.recommendation = final_rec
    else:
        metrics.notes["recommendation_adjustment"] = None

    review = PaperReview(
        paper_id=paper_id, title=ext.title, field_of_study=ext.field_of_study, summary=ext.summary, lang=lang,
        claims=claims, data_files=bundle.data_files, reproduction=repro, reproduction_note=repro_note,
        issues=issues, dropped_issues=dropped, missing_information=assessment.missing_information,
        questions_for_authors=assessment.questions_for_authors, recommendation=assessment.recommendation,
        confidence=assessment.confidence, rationale=assessment.rationale,
        sources=[s.source_id for s in bundle.sources], warnings=warnings,
    )

    metrics.wall_seconds = time.perf_counter() - t0
    flash_stages = {"extract_claims", "repair_citations", "link_data_files", "rewrite_questions"}
    for stage in sorted({c.stage for c in metrics.calls}):
        primary = (flash_model() if stage in flash_stages else strong_model()).name.split(",")[0].strip()
        fb = sorted({c.model for c in metrics.calls if c.stage == stage and c.model != primary})
        if fb:
            review.degraded_parts[stage] = ", ".join(fb)
    if review.degraded_parts:
        review.warnings.append(
            "DEGRADED RESULTS: some stages ran on fallback models because the preferred model was unavailable "
            f"(stages: {', '.join(review.degraded_parts)}). Degraded claims cannot be Verified without primary evidence and their "
            "confidence is capped at Medium. Re-run with --rerun-degraded when the preferred model is available.")
        if "assess" in review.degraded_parts and review.confidence == Level.HIGH:
            review.confidence = Level.MEDIUM   # una recomendación degradada no puede tener confianza alta
    # confianza de la recomendación: High solo con >=1 resultado central recalculado desde datos y sin puntos sin resolver
    from .stats_checks import RECOMPUTE_KINDS  # noqa: F401
    recomputed_from_data = any(i.status == "reproduced" and ((i.check_type == "analysis" and i.derivation == "recomputed")
                                                             or (i.check_type == "stat_check" and i.input_source == "data"))
                               for i in repro)
    open_points = [c.number for c in claims if c.verdict != Verdict.VERIFIED] + \
                  [i.claim_number for i in repro if i.status in ("inconclusive", "mismatch") and i.claim_number]
    if review.confidence == Level.HIGH and not (recomputed_from_data and not open_points):
        why = ("no central result was genuinely recomputed from data files" if not recomputed_from_data
               else f"there are unresolved points (claims/analyses: {sorted(set(open_points))})")
        review.confidence = Level.MEDIUM
        review.warnings.append(f"Recommendation confidence capped at Medium: {why}.")
    md = dossier.render(review, metrics.to_dict(), _models_used(metrics))
    with open(os.path.join(out_dir, "dossier.md"), "w", encoding="utf-8") as f:
        f.write(md)
    with open(os.path.join(out_dir, "review.json"), "w", encoding="utf-8") as f:
        f.write(review.model_dump_json(indent=2))
    with open(os.path.join(out_dir, "metrics.json"), "w", encoding="utf-8") as f:
        json.dump(metrics.to_dict(), f, indent=2, ensure_ascii=False)
    log.info("%s: done in %.1fs -> %s", paper_id, metrics.wall_seconds, out_dir)
    return review


async def review_all(folders: list[str], out_root: str, lang: str, st: Settings) -> dict[str, str]:
    """Revisa todos los papers; un fallo en uno no detiene a los demás. Devuelve {paper_id: 'ok' | error}."""
    llm = LLM(st)
    sem = asyncio.Semaphore(st.max_paper_concurrency)
    status: dict[str, str] = {}

    async def one(folder: str) -> None:
        pid = os.path.basename(os.path.abspath(folder))
        async with sem:
            try:
                await review_paper(folder, out_root, lang, st, llm)
                status[pid] = "ok"
            except Exception as e:  # noqa: BLE001
                log.exception("paper %s failed", pid)
                status[pid] = f"FAILED: {type(e).__name__}: {str(e)[:200]}"

    await asyncio.gather(*(one(f) for f in folders))
    try:
        from .collection import write_collection_summary
        inp = os.path.dirname(os.path.abspath(folders[0])) if folders else None
        path = await write_collection_summary(out_root, llm, st, lang, inp)
        if path:
            log.info("collection summary -> %s", path)
    except Exception:  # noqa: BLE001  (el resumen de colección no debe tumbar la revisión de los papers)
        log.exception("collection summary failed")
    return status
