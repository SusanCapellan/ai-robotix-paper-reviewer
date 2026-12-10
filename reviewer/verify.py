"""Etapa 2: evidencia + veredicto por afirmación (modelo fuerte), en LOTES, con validación de citas y reglas de degradación.

Ahorro de llamadas: en vez de 1 llamada por afirmación se agrupan `verify_batch_size` afirmaciones por llamada
(el texto del paper va primero y es idéntico en todos los lotes => prefijo estable para la caché implícita del proveedor).
Las citas de TODAS las afirmaciones se validan juntas y la reparación (si hace falta) es UNA sola llamada.
"""
from __future__ import annotations

import asyncio
import logging

from . import prompts
from .config import Settings, strong_model
from .citations import dedupe_citations
from .consistency import fix_mentions, prune_fragments
from .evidence_rules import enforce_primary_rule
from .imprecision import explained_by_rounding
from .llm import LLM, LLMError
from .metrics import Metrics
from .repair import validate_with_repair
from .schemas import ClaimResult, Level, LlmBatchVerdicts, LlmCitation, LlmClaimVerdict, LlmVerdict, Verdict
from .sources import PaperBundle

log = logging.getLogger(__name__)


def apply_evidence_rules(claim: ClaimResult, raw: LlmVerdict, checked, lang: str = "en",
                         degraded: bool = False, model: str = "", metrics=None) -> ClaimResult:
    """Reglas deterministas: un veredicto fuerte exige citas válidas. Nunca se inventa evidencia."""
    valid = [c for c in checked if c.ok]
    dropped = len(checked) - len(valid)
    notes = list(claim.notes)
    if dropped:
        notes.append(f"{dropped} citation(s) discarded: quoted text not found in the cited source")
    verdict, conf = raw.verdict, raw.confidence
    imprecision = None
    if verdict == Verdict.CONTRADICTED and getattr(raw, "numeric_gap", None) is not None:
        ok_r, why_r = explained_by_rounding(raw.numeric_gap)
        if ok_r and any(c.role == "contradicts" for c in valid):
            # la diferencia la explica el redondeo del número de la afirmación: Verified con nota de imprecisión
            verdict, conf, imprecision = Verdict.VERIFIED, min(conf, Level.MEDIUM, key=lambda l: ["low", "medium", "high"].index(l.value)), why_r
            valid = [c.model_copy(update={"role": "qualifies"}) if c.role == "contradicts" else c for c in valid]
            notes.append("Imprecision: " + why_r)
    valid = dedupe_citations(valid)
    valid, n_frag = prune_fragments(valid)
    if n_frag:
        notes.append(f"{n_frag} fragmentary citation(s) removed (not self-explanatory evidence)")
    has_sup = any(c.role == "supports" for c in valid) or (imprecision is not None and any(c.role == "qualifies" for c in valid))
    has_con = any(c.role == "contradicts" for c in valid)

    if verdict == Verdict.VERIFIED and not has_sup:
        notes.append("downgraded from Verified: no valid supporting citation")
        verdict, conf = Verdict.CANNOT_ASSESS, Level.LOW
    elif verdict == Verdict.CONTRADICTED and not has_con:
        notes.append("downgraded from Contradicted: no valid contradicting citation")
        verdict, conf = Verdict.CANNOT_ASSESS, Level.LOW
    elif verdict == Verdict.VERIFIED and has_con:
        notes.append("downgraded from Verified: valid evidence both supports and contradicts the claim")
        verdict, conf = Verdict.CANNOT_ASSESS, Level.LOW

    reasoning, removed = fix_mentions(raw.reasoning.strip(), valid)
    if removed and metrics is not None:      # solo en metrics.json, no en el dossier
        metrics.count("reasoning_mentions_removed", len(removed))
    return enforce_primary_rule(claim.model_copy(update={
        "verdict": verdict, "reasoning": reasoning, "evidence": valid, "confidence": conf, "notes": notes,
        "degraded": degraded, "model_used": model, "imprecision": imprecision,
        "conflict": ("direct" if getattr(raw, "conflict", "none") == "direct" else "inference") if verdict == Verdict.CONTRADICTED else "none",
    }), lang)


async def verify_claims(
    llm: LLM, st: Settings, bundle: PaperBundle, sources_text: str, claims: list[ClaimResult], lang: str, metrics: Metrics
) -> list[ClaimResult]:
    size = max(1, st.verify_batch_size)
    nums = {c.number for c in claims}
    got: dict[int, tuple[LlmClaimVerdict, str, bool]] = {}

    async def run(batch: list[ClaimResult]) -> None:
        try:
            g = await llm.generate_ex(
                stage="verify_claim", spec=strong_model(), system=prompts.SYSTEM_RULES,
                prompt=prompts.verification_prompt(sources_text, [(c.number, c.text) for c in batch], lang),
                schema=LlmBatchVerdicts, metrics=metrics, thinking_budget=st.thinking_verify)
        except LLMError as e:
            log.error("verification batch %s failed: %s", [c.number for c in batch], e)
            return
        for v in g.value.verdicts:  # type: ignore[attr-defined]
            if v.claim_number in {c.number for c in batch} and v.claim_number not in got:
                got[v.claim_number] = (v, g.model, g.degraded)

    await asyncio.gather(*(run(claims[i:i + size]) for i in range(0, len(claims), size)))
    missing = [c for c in claims if c.number not in got]
    if missing and len(missing) < len(claims):          # un único reintento, en UN lote, solo con lo que faltó
        log.warning("verification: %d claim(s) missing from batch answers; one retry batch", len(missing))
        await run(missing)

    # citas de todas las afirmaciones: validación conjunta y UNA sola reparación
    order = [c for c in claims if c.number in got]
    flat: list[LlmCitation] = [e for c in order for e in got[c.number][0].evidence]
    checked = await validate_with_repair(llm, st, bundle, flat, metrics, lang, "verify") if flat else []
    pos, out = 0, []
    for c in claims:
        if c.number not in got:
            out.append(c.model_copy(update={"notes": c.notes + ["no verdict was returned by the model for this claim"],
                                            "reasoning": "The assessment could not be completed (technical failure)."}))
            continue
        raw, model, degraded = got[c.number]
        n = len(raw.evidence)
        out.append(apply_evidence_rules(c, raw, checked[pos:pos + n], lang, degraded, model, metrics))
        pos += n
    return out
