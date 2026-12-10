"""Comparación numérica reportado vs. obtenido, con tolerancias por tipo de valor. Código puro (sin modelo).

  approx       -> coincide si el valor obtenido redondeado a los decimales del texto reportado da el reportado
                  (tolerancia = media unidad del último decimal). 4.1% -> ±0.05; 0.85 -> ±0.005; 1,234 -> ±0.5.
  less_than    -> obtenido < umbral reportado (p. ej. 'p<0.001').
  greater_than -> obtenido > umbral reportado.
"""
from __future__ import annotations

import math
import re
import unicodedata

_NUM = re.compile(r"[-+]?\d[\d,]*\.?\d*(?:[eE][-+]?\d+)?|[-+]?\.\d+")


def parse_reported(text: str) -> tuple[float, int] | None:
    """Devuelve (valor, decimales) del primer número del texto reportado, o None."""
    t = unicodedata.normalize("NFKC", text).replace("−", "-").replace("–", "-")
    m = _NUM.search(t)
    if not m:
        return None
    tok = m.group(0)
    mant = tok.split("e")[0].split("E")[0]
    dec = len(mant.split(".")[1]) if "." in mant else 0
    try:
        val = float(tok.replace(",", ""))
    except ValueError:
        return None
    if "e" in tok.lower():
        exp = int(re.split("[eE]", tok)[1])
        dec = max(dec - exp, 0)
    return val, dec


def compare(reported_text: str, comparison: str, obtained: float | None, minor_rel: float = 0.0, minor_pp: float = 0.0) -> tuple[str, str]:
    """Devuelve (estado, detalle): reproduced | minor_deviation | mismatch (= desviación material) | inconclusive.
    minor_deviation: fuera del redondeo pero dentro de la tolerancia configurable (relativa, o en puntos porcentuales si lo reportado es un %)."""
    if obtained is None or isinstance(obtained, bool) or (isinstance(obtained, float) and not math.isfinite(obtained)):
        return "inconclusive", "the script did not produce a finite numeric value"
    parsed = parse_reported(reported_text)
    if parsed is None:
        return "inconclusive", f"could not parse a number from the reported text {reported_text!r}"
    rep, dec = parsed
    if comparison == "less_than":
        ok = obtained < rep
        return ("reproduced" if ok else "mismatch"), f"obtained {obtained:.6g} {'<' if ok else 'is not <'} {rep:g}"
    if comparison == "greater_than":
        ok = obtained > rep
        return ("reproduced" if ok else "mismatch"), f"obtained {obtained:.6g} {'>' if ok else 'is not >'} {rep:g}"
    tol = 0.5 * 10 ** (-dec) * (1 + 1e-9) + 1e-12
    diff = abs(obtained - rep)
    if diff <= tol:
        return "reproduced", f"|{obtained:.6g} - {rep:g}| = {diff:.3g} <= {tol:.3g} (rounding of the reported value)"
    rel = diff / abs(rep) if rep else float("inf")
    is_pct = "%" in reported_text
    if (minor_rel and rel <= minor_rel) or (minor_pp and is_pct and diff <= minor_pp):
        return "minor_deviation", (f"|{obtained:.6g} - {rep:g}| = {diff:.3g}: beyond rounding but within the minor-deviation tolerance "
                                   f"({rel * 100:.2f}% relative{', ' + format(diff, '.2g') + ' percentage points' if is_pct else ''}); explicable by rounding of intermediate "
                                   f"values or by filtering/definition choices, and it does not change the conclusion")
    near = " (close, but beyond rounding)" if rel <= 0.05 else ""
    return "mismatch", f"|{obtained:.6g} - {rep:g}| = {diff:.3g} > {tol:.3g}{near}"
