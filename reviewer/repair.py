"""Validación de citas con UN reintento de reparación.

1. Valida todas las citas por código.
2. Las que fallan: se le da al modelo (barato) el texto REAL de los bloques candidatos (los más parecidos y los
   vecinos del bloque citado) y se le pide que vuelva a citar textualmente.
3. El código revalida la nueva cita, y además exige que conserve TODOS los números de la cita original
   (la reparación no puede convertir la evidencia en otra distinta).
4. Si sigue fallando, la cita se descarta. No hay segundo reintento.
"""
from __future__ import annotations

import logging
import re

from . import prompts
from .citations import _resolve_source, normalize, numbers_in, validate_citation
from .config import Settings, flash_model
from .llm import LLM, LLMError
from .metrics import Metrics
from .schemas import CheckedCitation, LlmCitation, LlmRepair
from .sources import PaperBundle, Source, Unit

log = logging.getLogger(__name__)
_WORD = re.compile(r"[A-Za-z0-9]+(?:[.,][0-9]+)?")


def _tokens(s: str) -> set[str]:
    return {t.lower() for t in _WORD.findall(normalize(s))}


def candidate_units(src: Source, quote: str, cited: Unit | None, k: int = 4) -> list[Unit]:
    q = _tokens(quote)
    scored: list[tuple[float, int]] = []
    if q:
        for i, u in enumerate(src.units):
            sc = len(q & _tokens(u.text)) / len(q)
            if sc >= 0.25:
                scored.append((sc, i))
    scored.sort(reverse=True)
    idx = {i for _, i in scored[:k]}
    if cited is not None:
        j = src.units.index(cited)
        idx |= {x for x in (j - 1, j, j + 1) if 0 <= x < len(src.units)}
    # incluye el bloque siguiente de cada candidato (las citas que abarcan dos bloques)
    idx |= {i + 1 for i in list(idx) if i + 1 < len(src.units)}
    return [src.units[i] for i in sorted(idx)]


def _prompt(items: list[tuple[int, LlmCitation, list[Unit]]]) -> str:
    out = ["Some of your citations could not be found literally in the sources. For EACH one below, re-quote the SAME evidence "
           "verbatim, copying the characters exactly from the real blocks shown (a quote may span two ADJACENT blocks, but copy "
           "each block's text exactly as shown). Keep all numbers of the original quote. If none of the blocks contains that "
           "evidence, return an empty quote. Return unit_id = the block where the quote starts.\n"]
    for idx, c, units in items:
        out.append(f"--- CITATION {idx} (role: {c.role}; source: {c.source_id}) ---\nOriginal quote that failed: \"{c.quote}\"\nCandidate blocks:")
        out += [f"[{u.uid}] {u.text[:1500]}" for u in units]
        out.append("")
    return "\n".join(out)


async def validate_with_repair(
    llm: LLM, st: Settings, bundle: PaperBundle, cites: list[LlmCitation], metrics: Metrics, lang: str, stage: str,
) -> list[CheckedCitation]:
    checked = [validate_citation(c, bundle, st) for c in cites]
    metrics.count("citations_checked", len(checked))
    bad = [i for i, c in enumerate(checked) if not c.ok]
    if bad and st.repair_enabled:
        items = []
        for i in bad:
            c, src = _resolve_source(cites[i], bundle)
            if src is None or not c.quote.strip():
                continue
            items.append((i, c, candidate_units(src, c.quote, src.get(c.unit_id))))
        if items:
            try:
                rep = await llm.generate(
                    stage=f"repair_citations", spec=flash_model(), system=prompts.SYSTEM_RULES,
                    prompt=prompts.lang_instruction(lang) + "\n\n" + _prompt(items), schema=LlmRepair, metrics=metrics,
                    thinking_budget=st.thinking_extract)
            except LLMError as e:
                log.warning("citation repair failed (%s): %s", stage, str(e)[:120])
                rep = None
            if rep:
                by_idx = {it.index: it for it in rep.citations}
                for i, orig, _units in items:
                    it = by_idx.get(i)
                    if it is None or not it.quote.strip():
                        continue
                    new = LlmCitation(source_id=orig.source_id, unit_id=it.unit_id, quote=it.quote, role=orig.role)
                    v = validate_citation(new, bundle, st)
                    if v.ok and numbers_in(orig.quote) <= numbers_in(it.quote):
                        checked[i] = v.model_copy(update={"repaired": True})
                        metrics.count("citations_repaired")
    for c in checked:
        metrics.count({"exact": "citations_exact", "relocated": "citations_relocated"}.get(c.status, "citations_discarded"))
    return checked
