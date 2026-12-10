"""Lectura de PDF detrás de una interfaz mínima.

Para cambiar de librería (PyMuPDF es AGPL) basta con escribir otra clase con el método
`read(path) -> list[PageData]` y registrarla en BACKENDS (o elegirla con REVIEW_PDF_BACKEND).
El resto del sistema solo usa `read_pdf()` y los dataclasses PageData / BlockData.
"""
from __future__ import annotations

import os
import re
import statistics
from dataclasses import dataclass, field
from typing import Protocol


@dataclass
class BlockData:
    text: str
    bbox: tuple[float, float, float, float]
    font_size: float = 0.0
    bold: bool = False
    section: str | None = None   # se rellena en annotate_structure()
    element: str | None = None   # "Table 2" / "Figure 1" si es pie de tabla/figura
    is_heading: bool = False
    cells: list[str] = field(default_factory=list)   # líneas crudas del bloque (en tablas: una celda por línea)
    table: str | None = None                       # 'Table 3' si es un bloque numérico bajo ese pie de tabla


@dataclass
class PageData:
    number: int                  # empieza en 1
    width: float
    height: float
    blocks: list[BlockData] = field(default_factory=list)


class PdfBackend(Protocol):
    def read(self, path: str) -> list[PageData]: ...


# ---------------------------------------------------------------- utilidades de texto -------
def _join_lines(lines: list[str]) -> str:
    """Une líneas de un bloque; arregla palabras cortadas con guion al final de línea."""
    out = ""
    for ln in lines:
        ln = ln.strip()
        if not ln:
            continue
        if out.endswith("-") and ln[:1].islower() and len(out) > 1 and out[-2].isalpha():
            out = out[:-1] + ln
        elif out:
            out += " " + ln
        else:
            out = ln
    return out


def _bands(blocks: list[BlockData], min_gap: float = 4.0) -> list[list[BlockData]]:
    """Divide la página en bandas horizontales separadas por huecos verticales que cruzan TODA la página."""
    bs = sorted(blocks, key=lambda b: b.bbox[1])
    bands: list[list[BlockData]] = []
    cur: list[BlockData] = []
    bottom = None
    for b in bs:
        if cur and bottom is not None and b.bbox[1] - bottom >= min_gap:
            bands.append(cur)
            cur, bottom = [], None
        cur.append(b)
        bottom = b.bbox[3] if bottom is None else max(bottom, b.bbox[3])
    if cur:
        bands.append(cur)
    return bands


def _order_band(band: list[BlockData], page_width: float) -> list[BlockData]:
    """Dentro de una banda: si hay 2-3 columnas claras se lee columna por columna; si no (tablas, títulos), por filas."""
    by_row = sorted(band, key=lambda b: (round(b.bbox[1], 1), b.bbox[0]))
    if any((b.bbox[2] - b.bbox[0]) > 0.6 * page_width for b in band):
        return by_row
    cols: list[list[BlockData]] = []
    for b in sorted(band, key=lambda b: b.bbox[0]):
        for c in cols:
            if abs(c[0].bbox[0] - b.bbox[0]) <= 12:
                c.append(b)
                break
        else:
            cols.append([b])
    if not (2 <= len(cols) <= 3):
        return by_row
    if any(len(c) < 2 for c in cols) or any((max(x.bbox[2] for x in c) - c[0].bbox[0]) < 0.15 * page_width for c in cols):
        return by_row
    out: list[BlockData] = []
    for c in sorted(cols, key=lambda c: c[0].bbox[0]):
        out.extend(sorted(c, key=lambda b: b.bbox[1]))
    return out


def _reading_order(blocks: list[BlockData], page_width: float) -> list[BlockData]:
    """Orden de lectura: bandas de arriba abajo; columnas dentro de cada banda."""
    out: list[BlockData] = []
    for band in _bands(blocks):
        out.extend(_order_band(band, page_width))
    return out


# ---------------------------------------------------------------- backend PyMuPDF -----------
class PyMuPdfBackend:
    def read(self, path: str) -> list[PageData]:
        import pymupdf  # NO "fitz"

        pages: list[PageData] = []
        with pymupdf.open(path) as doc:
            for i, page in enumerate(doc, start=1):
                rect = page.rect
                pd = PageData(number=i, width=rect.width, height=rect.height)
                raw = page.get_text("dict")
                for blk in raw.get("blocks", []):
                    if blk.get("type") != 0:   # solo texto
                        continue
                    lines, sizes, bold_chars, chars = [], [], 0, 0
                    for ln in blk.get("lines", []):
                        parts = []
                        for sp in ln.get("spans", []):
                            t = sp.get("text", "")
                            if not t.strip():
                                parts.append(t)
                                continue
                            parts.append(t)
                            n = len(t.strip())
                            sizes.extend([sp.get("size", 0.0)] * n)
                            chars += n
                            is_bold = bool(sp.get("flags", 0) & 16) or "bold" in sp.get("font", "").lower()
                            if is_bold:
                                bold_chars += n
                        lines.append("".join(parts))
                    text = _join_lines(lines)
                    if not text:
                        continue
                    cells = [ln.strip() for ln in lines if ln.strip()]
                    size = statistics.median(sizes) if sizes else 0.0
                    pd.blocks.append(
                        BlockData(
                            text=text,
                            bbox=tuple(blk["bbox"]),
                            font_size=float(size),
                            bold=chars > 0 and bold_chars / chars > 0.6,
                            cells=cells,
                        )
                    )
                pd.blocks = _reading_order(pd.blocks, pd.width)
                pages.append(pd)
        return pages


BACKENDS: dict[str, type] = {"pymupdf": PyMuPdfBackend}


def read_pdf(path: str, backend: str | None = None) -> list[PageData]:
    name = (backend or os.environ.get("REVIEW_PDF_BACKEND", "pymupdf")).lower()
    if name not in BACKENDS:
        raise ValueError(f"Backend de PDF desconocido: {name!r}. Disponibles: {sorted(BACKENDS)}")
    pages = BACKENDS[name]().read(path)
    annotate_structure(pages)
    return pages


# ---------------------------------------------------------------- estructura (genérica) -----
_CAPTION = re.compile(r"^\s*(Supplementary\s+)?(Table|Figure|Fig\.|Extended Data (?:Table|Figure))\s*S?\d+[A-Za-z]?\b", re.I)
_NUMBERED_HEAD = re.compile(r"^\s*(\d+(\.\d+)*\.?|[IVX]+\.)\s+[A-Z]")
_KNOWN_HEAD = re.compile(
    r"^\s*(abstract|summary|introduction|background|methods?|materials and methods|"
    r"subjects and methods|research design and methods|results?|discussion|conclusions?|"
    r"references|acknowledg(e)?ments?|supplementary (information|material)|appendix|"
    r"limitations|data availability|funding|author contributions)\b[\s:.]*$",
    re.I,
)


_SECTION_WORDS = ("abstract", "summary", "introduction", "background", "methods", "method", "results", "result", "discussion",
                  "conclusions", "conclusion", "references", "acknowledgments", "acknowledgements", "appendix", "limitations")


def _canon_heading(t: str) -> str:
    """Arregla encabezados con letras separadas por el PDF ('Abstr act' -> 'Abstract', 'R E S U L T S' -> 'RESULTS')."""
    t = t.strip()
    squeezed = re.sub(r"\s+", "", t)
    if " " in t and squeezed.lower() in _SECTION_WORDS:
        return squeezed if not t.isupper() else squeezed.upper()
    return t


def annotate_structure(pages: list[PageData]) -> None:
    """Marca encabezados (por tamaño/negrita/patrón), pies de tabla/figura y asigna sección a cada bloque."""
    weighted: list[float] = []
    for p in pages:
        for b in p.blocks:
            if b.font_size:
                weighted.extend([round(b.font_size, 1)] * min(len(b.text), 400))
    body = statistics.median(weighted) if weighted else 10.0

    current: str | None = None
    current_table: str | None = None
    for p in pages:
        for b in p.blocks:
            t = b.text.strip()
            short = len(t) <= 110 and "\n" not in t
            looks_head = short and not t.endswith((".", ",", ";")) or bool(_KNOWN_HEAD.match(t))
            bigger = b.font_size >= body + 0.8
            letters = sum(ch.isalpha() for ch in t)
            plausible = letters >= 4 and letters / max(len(t), 1) > 0.6
            is_head = plausible and not _CAPTION.match(t) and (
                bool(_KNOWN_HEAD.match(t))
                or (short and looks_head and len(t.split()) <= 12 and b.font_size >= body + 1.5)
                or (short and bool(_NUMBERED_HEAD.match(t)) and (b.bold or bigger))
            )
            if _CAPTION.match(t):
                m = _CAPTION.match(t)
                b.element = re.sub(r"\s+", " ", m.group(0)).strip().rstrip(".:").strip()
                current_table = b.element if b.element.lower().startswith(("table", "supplementary table")) else None
            if is_head:
                b.is_heading = True
                current = _canon_heading(t)
                current_table = None
            b.section = current
            toks = t.split()
            if current_table and len(toks) >= 3 and sum(1 for x in toks if re.match(r"^[\(\[]?[-+\u2014\u2013]?\d[\d,.]*%?[\)\]]?$|^[\u2014\u2013-]$", x)) / len(toks) >= 0.3:
                b.table = current_table
