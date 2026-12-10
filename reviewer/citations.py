"""VALIDADOR DE CITAS (por código, sin modelo).

Regla: una cita solo se acepta si su texto existe literalmente en las fuentes cargadas.
  * "exact"     -> el texto está en la unidad (bloque/línea) citada, o abarca bloques ADYACENTES (ventanas de 2-3).
  * "relocated" -> el texto existe en la misma fuente pero en otra unidad; el código corrige la ubicación.
  * "invalid"   -> no existe: la cita no se muestra como evidencia (antes se intenta UNA reparación, ver repair.py).

"Literal" se evalúa tras normalizar solo lo tipográfico: espacios y saltos de línea, guiones y signos
menos Unicode, comillas, ligaduras (NFKC), guion suave, palabras cortadas con guion al final de línea.
No se tolera cambiar palabras, números ni mayúsculas.
"""
from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

from .config import Settings
from .schemas import CheckedCitation, LlmCitation
from .sources import PaperBundle, Source, Unit

_DASHES = dict.fromkeys(map(ord, "‐‑‒–—―−﹘﹣－"), "-")
_QUOTES = {
    ord("‘"): "'", ord("’"): "'", ord("‚"): "'", ord("′"): "'", ord("´"): "'", ord("`"): "'",
    ord("“"): '"', ord("”"): '"', ord("„"): '"', ord("″"): '"',
}
_ELLIPSIS = re.compile(r"\s*(?:\.\.\.|…|\[\s*\.\.\.\s*\]|\[…\])\s*")
_NUMTOK = re.compile(r"\d+(?:[.,]\d+)*")


@lru_cache(maxsize=200_000)
def normalize(s: str) -> str:
    s = unicodedata.normalize("NFKC", s)          # ligaduras (ﬁ -> fi), espacios especiales, etc.
    s = s.replace("­", "").replace("​", "").replace("﻿", "")
    s = s.translate(_DASHES).translate(_QUOTES)
    s = re.sub(r"(?<=[A-Za-z])-\s*\n\s*(?=[a-z])", "", s)   # palabra cortada con guion y salto de línea
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _squash(s: str) -> str:
    """Tolera solo diferencias de espaciado junto a signos (p. ej. '( 95 %' vs '(95%').

    El espacio entre dos caracteres alfanuméricos se conserva, de modo que '1.5 2' nunca
    coincide con '1.52' (no se puede alterar un número).
    """
    return re.sub(r"(?<!\w)\s+|\s+(?!\w)", "", s)


def numbers_in(s: str) -> set[str]:
    return set(_NUMTOK.findall(normalize(s)))


def _fragments(quote: str, min_len: int) -> list[str]:
    """Si la cita usa elipsis, se exige que cada fragmento aparezca, en orden."""
    parts = [normalize(p) for p in _ELLIPSIS.split(quote) if normalize(p)]
    return parts if parts and all(len(p) >= min(min_len, 8) for p in parts) else []


def _contains(haystack: str, quote: str, min_len: int) -> bool:
    """True si `quote` aparece (fragmentos en orden) dentro de `haystack` (ya normalizado)."""
    frags = _fragments(quote, min_len)
    if not frags:
        return False
    hs, pos = _squash(haystack), 0
    for f in frags:
        i = hs.find(_squash(f), pos)
        if i < 0:
            return False
        pos = i + len(_squash(f))
    return True


def _join(parts: list[str]) -> str:
    """Une bloques consecutivos (normalizados); repara palabras cortadas con guion entre bloques."""
    out = normalize(parts[0])
    for nxt in parts[1:]:
        b = normalize(nxt)
        if out.endswith("-") and b[:1].islower() and len(out) > 1 and out[-2].isalpha():
            out = out[:-1] + b
        else:
            out = out + " " + b
    return out


# ---------------------------------------------------------------- tipo de evidencia -----------
_NUMERIC_TOKEN = re.compile(r"^[\(\[]?[-+]?\d[\d,.]*%?[\)\]]?[,;]?$")


def is_tabular(text: str) -> bool:
    toks = normalize(text).split()
    if len(toks) < 4:
        return False
    nums = sum(1 for t in toks if _NUMERIC_TOKEN.match(t))
    return nums >= 4 and nums / len(toks) >= 0.4


def classify_evidence(src: Source, unit: Unit | None) -> str:
    """'primary_evidence' = tabla (bloque numérico), archivo de datos o código; 'author_statement' = texto narrativo."""
    if src.kind in ("data", "code"):
        return "primary_evidence"
    if unit is not None and src.kind in ("paper", "supplement") and (getattr(unit, "table", None) or is_tabular(unit.text)):
        return "primary_evidence"      # celdas de una tabla (bajo un pie 'Table N') o bloque numérico
    return "author_statement"


def _table_info(c: LlmCitation, src: Source | None, u: Unit | None) -> tuple[str | None, str | None]:
    """(table_ref, cells_text) para bloques de tabla. Tabla y fila las comprueba el código; la columna solo si sus palabras
    aparecen en la misma página (si no, se omite: nunca se muestra una columna no comprobada)."""
    if u is None or src is None or not u.table or not u.cells:
        return None, None
    cells = u.cells
    num = re.compile(r"^[\(\[]?[-+\u2014\u2013]?\d[\d,.]*%?[\)\]]?$|^[\u2014\u2013-]$")
    nq = normalize(c.quote)
    # fila citada = primera celda NO numérica que aparece en la cita (si no, la primera celda del bloque)
    idx = next((k for k, cell in enumerate(cells) if not num.match(cell.strip()) and normalize(cell) and normalize(cell) in nq), 0)
    label = cells[idx].strip() if cells else ""
    group = next((cells[k].strip() for k in range(idx - 1, -1, -1)
                  if re.match(r"^(Model|Panel|Group|Cohort|Subgroup|Period|Stratum|Arm)\b", cells[k].strip(), re.I)), "")
    ref = u.table + (f", {group}" if group else "") + (f", row '{label}'" if label else "")
    col = (c.column or "").strip()
    if col:
        words = [w for w in re.findall(r"[A-Za-z]{3,}", col)]
        page_text = normalize(" ".join(x.text for x in src.units if x.page == u.page)).lower()
        if words and all(w.lower() in page_text for w in words):
            ref += f", column '{col}'"
    return ref, " | ".join(cells[idx:idx + 8]) + (" | …" if idx + 8 < len(cells) else "")


def _checked(c: LlmCitation, src: Source | None, u: Unit | None, status: str) -> CheckedCitation:
    tref, ctext = _table_info(c, src, u) if status != "invalid" else (None, None)
    return CheckedCitation(
        table_ref=tref, cells_text=ctext,
        source_id=c.source_id,
        unit_id=u.uid if u else c.unit_id,
        page=u.page if u else None,
        line=u.line if u else None,
        section=u.section if u else None,
        element=u.element if u else None,
        quote=c.quote.strip(),
        role=c.role,
        status=status,  # type: ignore[arg-type]
        evidence_type=classify_evidence(src, u) if src is not None and status != "invalid" else "author_statement",
        transcription=bool(src is not None and getattr(src, "transcription", False) and status != "invalid"),
    )


def _resolve_source(c: LlmCitation, bundle: PaperBundle) -> tuple[LlmCitation, Source | None]:
    src = bundle.source(c.source_id)
    if src is None:   # el modelo a veces omite la carpeta: casa por nombre de archivo único
        cands = [s for s in bundle.sources if s.source_id.split("/")[-1] == c.source_id.split("/")[-1]]
        src = cands[0] if len(cands) == 1 else None
        if src is not None:
            c = c.model_copy(update={"source_id": src.source_id})
    return c, src


def validate_citation(c: LlmCitation, bundle: PaperBundle, st: Settings) -> CheckedCitation:
    c, src = _resolve_source(c, bundle)
    if src is None or not c.quote.strip():
        return _checked(c, None, None, "invalid")

    min_len = st.min_quote_chars_data if src.kind in ("data", "code") else st.min_quote_chars_text
    if len(normalize(c.quote)) < min_len and "..." not in c.quote:
        return _checked(c, src, src.get(c.unit_id), "invalid")

    cited = src.get(c.unit_id)
    idx_of = {u.uid: i for i, u in enumerate(src.units)}
    if cited is not None and _contains(normalize(cited.text), c.quote, min_len):
        return _checked(c, src, cited, "exact")

    # 1) ¿está entera en otro bloque? (primero la misma página, luego la más cercana) -> ubicación corregida
    ref_page = cited.page if cited and cited.page is not None else None
    ordered = src.units
    if ref_page is not None:
        ordered = sorted(src.units, key=lambda u: abs((u.page or 0) - ref_page))
    for u in ordered:
        if _contains(normalize(u.text), c.quote, min_len):
            return _checked(c, src, u, "relocated")

    # 2) abarca bloques ADYACENTES que incluyen el citado: [i,i+1] [i-1,i] [i,i+2] [i-1,i+1] [i-2,i]
    if cited is not None:
        i = idx_of[cited.uid]
        for lo, hi in ((i, i + 1), (i - 1, i), (i, i + 2), (i - 1, i + 1), (i - 2, i)):
            if lo < 0 or hi >= len(src.units):
                continue
            if _contains(_join([u.text for u in src.units[lo:hi + 1]]), c.quote, min_len):
                return _checked(c, src, src.units[lo], "exact")

    # 3) abarca 2-3 bloques consecutivos en otro lugar -> ubicación corregida
    for n in (2, 3):
        for k in range(len(src.units) - n + 1):
            if _contains(_join([u.text for u in src.units[k:k + n]]), c.quote, min_len):
                return _checked(c, src, src.units[k], "relocated")
    return _checked(c, src, cited, "invalid")


def validate_all(cites: list[LlmCitation], bundle: PaperBundle, st: Settings) -> list[CheckedCitation]:
    return [validate_citation(c, bundle, st) for c in cites]


def format_location(c: CheckedCitation, paper_id: str | None = None) -> str:
    """Ubicación legible: ID del paper (carpeta), archivo, página/línea, sección, tabla/figura."""
    parts = ([f"paper_id {paper_id}"] if paper_id else []) + [c.source_id]
    if c.page is not None:
        parts.append(f"p. {c.page}")
    if c.line is not None:
        parts.append(f"line {c.line}")
    if c.element:
        parts.append(c.element)
    if c.section:
        sec = c.section if len(c.section) <= 60 else c.section[:57] + "..."
        parts.append(f"section \"{sec}\"")
    parts.append(f"unit {c.unit_id}")
    return ", ".join(parts)


_ROLE_RANK = {"contradicts": 4, "supports": 3, "qualifies": 2, "context": 1}


def dedupe_citations(cites: list[CheckedCitation]) -> list[CheckedCitation]:
    """Una sola vez cada (fuente, unidad, texto citado); si se repite con roles distintos queda el de mayor rango."""
    best: dict[tuple, CheckedCitation] = {}
    order: list[tuple] = []
    for c in cites:
        k = (c.source_id, c.unit_id, normalize(c.quote))
        if k not in best:
            best[k] = c
            order.append(k)
        elif _ROLE_RANK.get(c.role, 0) > _ROLE_RANK.get(best[k].role, 0):
            best[k] = c
    return [best[k] for k in order]
