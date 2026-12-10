"""Verificación por código de lo que el razonamiento afirma: toda Tabla/Figura/sección mencionada debe estar en las citas
listadas (si no, se quita la mención) y no se listan fragmentos sueltos como evidencia."""
from __future__ import annotations

import re

from .schemas import CheckedCitation

_MENTION = re.compile(r"\b(Supplement(?:ary)?\s+)?(Table|Figure|Fig\.?)\s*(S?\d+[A-Za-z]?)\b", re.I)


def _key(m: re.Match) -> tuple[str, str]:
    kind = "table" if m.group(2).lower().startswith("table") else "figure"
    num = m.group(3).upper()
    if m.group(1) and not num.startswith("S"):
        num = "S" + num
    return kind, num


def prune_fragments(cites: list[CheckedCitation], min_chars: int = 20) -> tuple[list[CheckedCitation], int]:
    """Quita fragmentos sueltos de texto narrativo (p. ej. '(P<0.001)'); las celdas de tabla y las líneas de datos se conservan."""
    keep, dropped = [], 0
    for c in cites:
        short = len(c.quote.strip()) < min_chars
        is_cell = bool(c.table_ref) or c.evidence_type == "primary_evidence" and not c.source_id.lower().endswith(".pdf")
        if short and not is_cell and c.role != "contradicts":
            dropped += 1
            continue
        keep.append(c)
    return keep, dropped


def fix_mentions(reasoning: str, cites: list[CheckedCitation]) -> tuple[str, list[str]]:
    """Toda 'Table/Figure/Supplementary N' del razonamiento debe aparecer en las citas listadas (tabla/pie/texto citado); si no, se
    sustituye por una referencia genérica. Devuelve (texto, menciones quitadas): las quitadas solo se registran en metrics.json."""
    have: set[tuple[str, str]] = set()
    for c in cites:
        for blob in (c.table_ref or "", c.element or "", c.quote):
            for m in _MENTION.finditer(blob):
                have.add(_key(m))
    removed: list[str] = []

    def el(m: re.Match) -> str:
        k = _key(m)
        if k in have or (k[1].startswith("S") and (k[0], k[1][1:]) in have):
            return m.group(0)
        removed.append(m.group(0))
        return "the source table" if k[0] == "table" else "the source figure"

    return _MENTION.sub(el, reasoning), removed
