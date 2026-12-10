"""Lectura genérica de tablas (Excel .xlsx/.xls, R .rda/.rds): detecta la fila real de encabezados y describe cada hoja sin 'nan'."""
from __future__ import annotations

import os

import pandas as pd


def _cell(x) -> str:
    if x is None or (isinstance(x, float) and pd.isna(x)):
        return ""
    return str(x).strip()


def header_row(raw: pd.DataFrame, scan: int = 15) -> int:
    """Índice de la fila de encabezados: la primera fila (entre las primeras `scan`) con muchas celdas de texto no vacías,
    seguida de filas con datos. Las filas de título (una sola celda llena) se saltan."""
    width = max((sum(1 for v in raw.iloc[i] if _cell(v)) for i in range(min(scan, len(raw)))), default=0)
    if width <= 1:
        return 0
    for i in range(min(scan, len(raw))):
        vals = [_cell(v) for v in raw.iloc[i]]
        filled = sum(1 for v in vals if v)
        texty = sum(1 for v in vals if v and not v.replace(".", "", 1).replace("-", "", 1).isdigit())
        if filled >= max(2, int(0.6 * width)) and texty >= 0.6 * filled:
            return i
    return 0


def read_sheet(path: str, sheet: str | int, nrows: int | None = None) -> pd.DataFrame:
    """Hoja con la fila de encabezados real (las filas de título quedan fuera)."""
    raw = pd.read_excel(path, sheet_name=sheet, header=None, nrows=nrows)
    h = header_row(raw)
    df = raw.iloc[h + 1:].reset_index(drop=True)
    df.columns = [(_cell(c) or f"col{j}") for j, c in enumerate(raw.iloc[h])]
    return df.dropna(how="all")


def describe_excel(path: str, max_sheets: int = 15) -> str:
    xl = pd.ExcelFile(path)
    parts = []
    for name in xl.sheet_names[:max_sheets]:
        try:
            raw = pd.read_excel(path, sheet_name=name, header=None)
        except Exception as e:  # noqa: BLE001
            parts.append(f"sheet '{name}': unreadable ({type(e).__name__})")
            continue
        h = header_row(raw)
        cols = [_cell(c) for c in raw.iloc[h]] if len(raw) else []
        cols = [c for c in cols if c]
        data = raw.iloc[h + 1:].dropna(how="all")
        title = _cell(raw.iloc[0, 0]) if h > 0 and len(raw) else ""
        rows = ["; ".join(_cell(v)[:18] for v in r[:8] if _cell(v)) for r in data.head(3).values.tolist()]
        parts.append(f"sheet '{name}'" + (f" (title row: \"{title[:80]}\")" if title else "")
                     + f": header at row {h + 1}, {len(data)} data rows x {len(cols)} cols; columns: {', '.join(c[:28] for c in cols[:12])}"
                     + (f"; first rows: {' // '.join(rows)}" if rows else ""))
    more = f" (+{len(xl.sheet_names) - max_sheets} more sheets)" if len(xl.sheet_names) > max_sheets else ""
    return f"Excel workbook with {len(xl.sheet_names)} sheet(s): " + " | ".join(parts) + more


def describe_r(path: str) -> str:
    import pyreadr

    res = pyreadr.read_r(path)
    parts = []
    for name, df in list(res.items())[:10]:
        cols = ", ".join(str(c) for c in list(df.columns)[:10])
        parts.append(f"object '{name}': {df.shape[0]} rows x {df.shape[1]} cols; columns: {cols}")
    return f"R data file with {len(res)} object(s): " + " | ".join(parts) + " (read in the sandbox with pyreadr.read_r(path)[name])"


def is_r_ext(path: str) -> bool:
    return os.path.splitext(path)[1].lower() in (".rda", ".rdata", ".rds")
