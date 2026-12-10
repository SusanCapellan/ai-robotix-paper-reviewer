"""Convierte la carpeta de un paper en "fuentes" con unidades citables.

  * PDF  -> una unidad por bloque de texto, id "p<página>.b<n>"
  * texto/CSV/código -> una unidad por línea, id "L<n>"

Todo lo que el modelo puede citar sale de aquí, y el validador de citas vuelve a consultar
estas mismas unidades, así que lo citado se puede comprobar literalmente.
"""
from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, field

from .config import Settings
from .pdf_reader import read_pdf
from .schemas import DataFileInfo

log = logging.getLogger(__name__)

TEXT_EXT = {".md", ".txt", ".csv", ".tsv", ".json", ".py", ".r", ".R", ".ipynb", ".yaml", ".yml", ".tex", ".do", ".sas"}
DATA_EXT = {".rda", ".csv", ".tsv", ".xlsx", ".xlsm", ".xls", ".json", ".parquet", ".rds", ".rdata", ".h5", ".txt"}


@dataclass
class Unit:
    uid: str
    text: str
    page: int | None = None
    line: int | None = None
    section: str | None = None
    element: str | None = None
    cells: list[str] | None = None   # líneas crudas del bloque PDF (celdas de tabla)
    table: str | None = None         # 'Table 3' si el bloque es una fila/celdas de esa tabla


@dataclass
class Source:
    source_id: str            # ruta relativa a la carpeta del paper, con "/"
    kind: str                 # paper | supplement | readme | data | code | other
    units: list[Unit] = field(default_factory=list)
    note: str = ""
    path: str = ""
    transcription: bool = False   # archivo de datos que solo transcribe números impresos en el paper
    _index: dict[str, Unit] = field(default_factory=dict, repr=False)

    def finalize(self) -> None:
        self._index = {u.uid: u for u in self.units}

    def get(self, uid: str) -> Unit | None:
        return self._index.get(uid)


@dataclass
class PaperBundle:
    paper_id: str
    root: str
    sources: list[Source]
    data_files: list[DataFileInfo]
    warnings: list[str] = field(default_factory=list)

    def source(self, source_id: str) -> Source | None:
        for s in self.sources:
            if s.source_id == source_id:
                return s
        return None


# ---------------------------------------------------------------- carga -----------------------
def _read_text(path: str) -> str:
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as f:
                return f.read()
        except UnicodeDecodeError:
            continue
    return ""


def _pdf_source(path: str, source_id: str, kind: str) -> Source:
    pages = read_pdf(path)
    src = Source(source_id=source_id, kind=kind, path=path)
    for p in pages:
        for i, b in enumerate(p.blocks, start=1):
            src.units.append(
                Unit(uid=f"p{p.number}.b{i}", text=b.text, page=p.number, section=b.section, element=b.element,
                     cells=b.cells or None, table=b.table)
            )
    src.note = f"{len(pages)} pages, {len(src.units)} text blocks"
    if not src.units:
        src.note += " - NO extractable text (scanned PDF?); cannot be cited"
    src.finalize()
    return src


def _text_source(path: str, source_id: str, kind: str, st: Settings) -> Source:
    raw = _read_text(path)
    lines = raw.splitlines()
    src = Source(source_id=source_id, kind=kind, path=path)
    limit = st.max_data_lines if kind in ("data", "code") else 2000
    for i, ln in enumerate(lines[:limit], start=1):
        if ln.strip():
            src.units.append(Unit(uid=f"L{i}", text=ln, line=i))
    src.note = f"{len(lines)} lines"
    if len(lines) > limit:
        src.note += f" (only the first {limit} are citable)"
    src.finalize()
    return src


def _profile_table(path: str, st: Settings) -> tuple[bool, str]:
    """Perfil mínimo y genérico de un archivo tabular (qué se pudo leer)."""
    import pandas as pd

    ext = os.path.splitext(path)[1].lower()
    try:
        if os.path.getsize(path) > st.max_data_file_bytes * 10:
            return False, "file too large for automatic profiling"
        if ext in (".csv", ".tsv", ".txt"):
            df = pd.read_csv(path, sep=None, engine="python", nrows=200_000)
        elif ext in (".xlsx", ".xlsm", ".xls"):
            from .tabular import describe_excel
            return True, describe_excel(path)
        elif ext in (".rda", ".rdata", ".rds"):
            from .tabular import describe_r
            return True, describe_r(path)
        elif ext == ".json":
            df = pd.read_json(path)
        elif ext == ".parquet":
            df = pd.read_parquet(path)
        else:
            return False, f"format {ext} not supported by the profiler"
        cols = ", ".join(str(c) for c in list(df.columns)[:12])
        more = "..." if df.shape[1] > 12 else ""
        return True, f"{df.shape[0]} rows x {df.shape[1]} columns; columns: {cols}{more}"
    except Exception as e:  # noqa: BLE001  (los datos pueden venir en cualquier estado)
        return False, f"could not be read: {type(e).__name__}: {str(e)[:120]}"


def load_paper(folder: str, st: Settings) -> PaperBundle:
    root = os.path.abspath(folder)
    paper_id = os.path.basename(root.rstrip("\\/"))
    bundle = PaperBundle(paper_id=paper_id, root=root, sources=[], data_files=[])

    found: list[tuple[str, str]] = []  # (ruta relativa, ruta absoluta)
    for dirpath, _dirs, files in os.walk(root):
        for fn in sorted(files):
            full = os.path.join(dirpath, fn)
            found.append((os.path.relpath(full, root).replace("\\", "/"), full))
    found.sort(key=lambda t: (t[0].lower() != "paper.pdf", t[0].lower() != "readme.md", t[0]))

    for rel, full in found:
        ext = os.path.splitext(rel)[1].lower()
        top = rel.split("/")[0].lower()
        try:
            if ext == ".pdf":
                kind = "paper" if rel.lower() == "paper.pdf" else "supplement"
                bundle.sources.append(_pdf_source(full, rel, kind))
            elif rel.lower() == "readme.md":
                bundle.sources.append(_text_source(full, rel, "readme", st))
            elif ext.lower() in {e.lower() for e in TEXT_EXT}:
                kind = "data" if top == "data" or ext in (".csv", ".tsv") else (
                    "code" if ext in (".py", ".r", ".do", ".sas", ".ipynb") else "supplement"
                )
                if os.path.getsize(full) <= st.max_data_file_bytes:
                    bundle.sources.append(_text_source(full, rel, kind, st))
                else:
                    bundle.warnings.append(f"{rel}: too large to embed as citable text; listed but not cited")
            if ext != ".pdf" and rel.lower() != "readme.md" and (top == "data" or ext in DATA_EXT):
                readable, summary = _profile_table(full, st)
                bundle.data_files.append(
                    DataFileInfo(path=rel, size_bytes=os.path.getsize(full), readable=readable, summary=summary)
                )
        except Exception as e:  # noqa: BLE001
            msg = f"{rel}: failed to load ({type(e).__name__}: {e})"
            log.warning(msg)
            bundle.warnings.append(msg)

    if bundle.source("paper.pdf") is None:
        bundle.warnings.append("paper.pdf not found or unreadable")
    detect_transcriptions(bundle)
    return bundle


_DECIMAL_OR_BIG = re.compile(r"\d+[.,]\d+|\d{2,}")


def _num_tokens(text: str) -> set[str]:
    """Números 'significativos' (decimales o de 2+ dígitos); ignora índices de fila de 1 dígito."""
    return {t.replace(",", "") for t in _DECIMAL_OR_BIG.findall(text)}


def detect_transcriptions(bundle: PaperBundle, min_numbers: int = 4, min_share: float = 0.5) -> None:
    """Marca los archivos de datos cuyos números casi todos aparecen impresos en el paper (transcripción de una tabla)."""
    paper_text = " ".join(u.text for s in bundle.sources if s.kind == "paper" for u in s.units)
    paper_nums = _num_tokens(paper_text)
    if not paper_nums:
        return
    for src in bundle.sources:
        if src.kind != "data":
            continue
        try:
            nums = _num_tokens(_read_text(src.path)[:2_000_000])
        except OSError:
            continue
        if len(nums) >= min_numbers and len(nums & paper_nums) / len(nums) >= min_share:
            src.transcription = True
            for f in bundle.data_files:
                if f.path == src.source_id:
                    f.transcription_of_paper = True
                    f.summary += " [numbers match values printed in the paper: likely a transcription of a paper table, not independent raw data]"


# ---------------------------------------------------------------- texto para el modelo ------
def render_for_model(bundle: PaperBundle, max_chars: int) -> tuple[str, list[str]]:
    """Texto con etiquetas de unidad. Si excede el presupuesto, recorta lo menos importante (datos, suplementos)."""
    order = {"paper": 0, "readme": 1, "supplement": 2, "code": 3, "data": 4, "other": 5}
    warnings: list[str] = []

    def render(src: Source, cap: int | None) -> str:
        head = f"=== SOURCE {src.source_id} (kind: {src.kind}; {src.note}) ===\n"
        body, used = [], len(head)
        for u in src.units:
            line = f"[{u.uid}] {u.text}\n"
            if cap is not None and used + len(line) > cap:
                body.append("[... remaining units omitted for length ...]\n")
                break
            body.append(line)
            used += len(line)
        return head + "".join(body) + "\n"

    srcs = sorted(bundle.sources, key=lambda s: order.get(s.kind, 9))
    # los PDFs se muestran con marcas "## SECTION" para ayudar al modelo a ubicarse
    text = ""
    for s in srcs:
        text += _render_with_sections(s) if s.kind in ("paper", "supplement") else render(s, None)
    if len(text) > max_chars:
        warnings.append(f"context exceeded {max_chars} chars; lower-priority sources were truncated")
        text, remaining = "", max_chars
        for s in srcs:
            chunk = _render_with_sections(s) if s.kind in ("paper", "supplement") else render(s, None)
            if len(chunk) > remaining:
                chunk = chunk[:remaining] + "\n[... truncated ...]\n"
            text += chunk
            remaining -= len(chunk)
            if remaining <= 0:
                break
    return text, warnings


def _render_with_sections(src: Source) -> str:
    out = [f"=== SOURCE {src.source_id} (kind: {src.kind}; {src.note}) ===\n"]
    last_sec = object()
    for u in src.units:
        if u.section != last_sec and u.section:
            out.append(f"## SECTION: {u.section}\n")
            last_sec = u.section
        out.append(f"[{u.uid}] {u.text}\n")
    out.append("\n")
    return "".join(out)
