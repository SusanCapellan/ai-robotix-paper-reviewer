"""Etapa 1: extracción de afirmaciones (modelo barato / Flash)."""
from __future__ import annotations

import re

from . import prompts
from .citations import normalize
from .repair import validate_with_repair
from .config import Settings, flash_model
from .llm import LLM
from .metrics import Metrics
from .citations import numbers_in
from .schemas import ClaimResult, LlmExtraction, LlmLinkedClaims
from .sources import PaperBundle


def _limit_words(text: str, max_words: int) -> str:
    words = text.split()
    if len(words) <= max_words:
        return text.strip()
    cut = " ".join(words[:max_words])
    m = list(re.finditer(r"[.!?](?=\s|$)", cut))
    return (cut[: m[-1].end()] if m and m[-1].end() > len(cut) * 0.5 else cut.rstrip(",;:") + "...").strip()


def _sig_numbers(text: str) -> set[str]:
    return {n.replace(",", "") for n in numbers_in(text) if len(n.replace(",", "").replace(".", "")) >= 2}


def _file_numbers(bundle: PaperBundle, source_id: str) -> set[str]:
    src = bundle.source(source_id)
    return _sig_numbers(" ".join(u.text for u in src.units)) if src else set()


def _linked_files(claim, bundle: PaperBundle) -> list[str]:
    """Archivos de datos ligados a la afirmación: los que declaró el modelo y los que comparten números significativos con ella."""
    ids = {f.path for f in bundle.data_files}
    out = [f for f in claim.data_files if f in ids]
    cn = _sig_numbers(claim.text)
    for f in ids:
        if f not in out and cn & _file_numbers(bundle, f):
            out.append(f)
    return out


def _tokens(t: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9.]+", normalize(t).lower()) if len(w) > 2}


def _dedupe_by_meaning(claims: list) -> list:
    """Quita afirmaciones repetidas con otras palabras: misma cita de origen y texto parecido, o texto casi idéntico."""
    kept: list = []
    for c in claims:
        ta = _tokens(c.text)
        dup = False
        for k in kept:
            tb = _tokens(k.text)
            jac = len(ta & tb) / max(len(ta | tb), 1)
            same_place = (c.stated_at.source_id, c.stated_at.unit_id) == (k.stated_at.source_id, k.stated_at.unit_id)
            if jac >= 0.8 or (same_place and jac >= 0.5):
                dup = True
                break
        if not dup:
            kept.append(c)
    return kept


async def _link_data_files(llm, st, bundle, sources_text, claims, lang, metrics) -> list:
    """Cada archivo de datos debe quedar ligado a >=1 afirmación; si no, UNA llamada barata propone la afirmación del paper que permite recalcular."""
    linked = {f for c in claims for f in _linked_files(c, bundle)}
    unlinked = [f for f in bundle.data_files if f.path not in linked]
    if not unlinked:
        return []
    listing = "\n".join(f"- {f.path}: {f.summary[:300]}" for f in unlinked)
    try:
        res = await llm.generate(stage="link_data_files", spec=flash_model(), system=prompts.SYSTEM_RULES,
                                 prompt=prompts.link_data_prompt(sources_text, listing, lang), schema=LlmLinkedClaims,
                                 metrics=metrics, thinking_budget=st.thinking_extract)
    except Exception:  # noqa: BLE001  (no es crítico: sin esto solo hay menos afirmaciones ligadas a datos)
        return []
    metrics.count("claims_added_for_data_files", len(res.claims))
    return list(res.claims)


async def extract_claims(
    llm: LLM, st: Settings, bundle: PaperBundle, sources_text: str, lang: str, metrics: Metrics
) -> tuple[LlmExtraction, list[ClaimResult], list[str]]:
    warnings: list[str] = []
    ext = await llm.generate(
        stage="extract_claims",
        spec=flash_model(),
        system=prompts.SYSTEM_RULES,
        prompt=prompts.extraction_prompt(sources_text, lang, st.max_claims, st.summary_max_words),
        schema=LlmExtraction,
        metrics=metrics,
        thinking_budget=st.thinking_extract,
    )
    if len(ext.summary.split()) > st.summary_max_words:
        warnings.append("summary exceeded the word limit and was shortened by code")
        ext.summary = _limit_words(ext.summary, st.summary_max_words)

    uniq, seen = [], set()
    for c in ext.claims:
        key = normalize(c.text).lower()
        if key and key not in seen:
            seen.add(key)
            uniq.append(c)
    uniq = _dedupe_by_meaning(uniq)
    # prioridad: no triviales primero, y dentro de ellos los del resumen/conclusiones; el orden original se conserva como desempate
    keep_trivial = [c for c in uniq if c.trivial]
    ordered = sorted(enumerate(uniq), key=lambda t: (t[1].trivial, not t[1].in_abstract_or_conclusion, t[0]))
    uniq = [c for _, c in ordered]
    if len([c for c in uniq if not c.trivial]) >= 6:
        warnings.append(f"{len(keep_trivial)} trivial claim(s) (descriptive/housekeeping) were deprioritized and dropped") if keep_trivial else None
        uniq = [c for c in uniq if not c.trivial]
    uniq = uniq[: st.max_claims]
    uniq += await _link_data_files(llm, st, bundle, sources_text, uniq, lang, metrics)
    cites = await validate_with_repair(llm, st, bundle, [c.stated_at for c in uniq], metrics, lang, "claims")
    results: list[ClaimResult] = []
    for n, (c, cc) in enumerate(zip(uniq, cites), start=1):
        notes = [] if cc.ok else ["the location where the paper states this claim could not be validated literally"]
        results.append(ClaimResult(number=n, text=c.text.strip(), kind=c.kind, stated_at=cc if cc.ok else None, notes=notes,
                                   data_files=_linked_files(c, bundle)))
    if not results:
        warnings.append("no claims could be extracted")
    return ext, results, warnings
