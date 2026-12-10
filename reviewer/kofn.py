"""Chequeo aritmético 'k de N' (código puro): '7 de 812', '7 of 812', '7/812' y umbrales '>99 %' dentro de una afirmación.
Compara el porcentaje k/N (o su complemento, p. ej. especificidad = 1 - falsos positivos) con los porcentajes de la afirmación,
con tolerancia de redondeo. Nunca produce una contradicción por sí solo: solo 'consistent' o 'inconclusive'."""
from __future__ import annotations

import re
from dataclasses import dataclass

_NUM = r"\d[\d,]*(?:\.\d+)?"
_KN = re.compile(rf"(?<![\d.,/])({_NUM})\s*(?:of|out\s+of|de|/)\s*({_NUM})(?![\d.,]*\s*%)", re.I)
_PCT = re.compile(rf"(?P<q>(?:greater\s+than|more\s+than|higher\s+than|at\s+least|less\s+than|fewer\s+than|lower\s+than|at\s+most|over|above|below|under|up\s+to|>=|<=|>|<|≥|≤|~|≈|about|approximately)\s*)?(?P<v>{_NUM})\s*%", re.I)
_GT = ("greater", "more", "higher", "over", "above", ">")
_LT = ("less", "fewer", "lower", "below", "under", ">=", "<=")


@dataclass
class KofN:
    k: float
    n: float
    pct: float
    reported: str
    obtained: str
    ok: bool
    detail: str


def _f(s: str) -> float:
    return float(s.replace(",", ""))


def check_text(text: str) -> list[KofN]:
    out: list[KofN] = []
    pcts = [(m.group("q") or "", m.group("v")) for m in _PCT.finditer(text)]
    if not pcts:
        return out
    for m in _KN.finditer(text):
        try:
            k, n = _f(m.group(1)), _f(m.group(2))
        except ValueError:
            continue
        if n <= 0 or k > n or n < 10:
            continue
        pct = 100.0 * k / n
        cands = {"k/N": pct, "complement (100 - k/N)": 100.0 - pct}
        for q, v in pcts:
            d = len(v.split(".")[1]) if "." in v else 0
            P = _f(v)
            half = 0.5 * 10 ** (-d)
            ql = q.strip().lower()
            hit = None
            for name, c in cands.items():
                if ql.startswith(("greater", "more", "higher", "over", "above", ">", "at least", "≥")) and not ql.startswith(("<", "≤")):
                    ok = c > P - half if ql in ("at least", "≥", ">=") else c > P
                elif ql.startswith(("less", "fewer", "lower", "below", "under", "<", "≤", "at most", "up to")):
                    ok = c < P + half if ql in ("at most", "up to", "≤", "<=") else c < P
                elif ql:   # aproximado
                    ok = abs(c - P) <= max(half, 0.5)
                else:
                    ok = abs(c - P) <= half + 1e-9
                if ok:
                    hit = name
                    break
            rep = f"{q.strip()} {v}%".strip()
            obt = f"{pct:.3g}% (k/N), {100 - pct:.3g}% (complement)"
            det = f"{m.group(0).strip()}: {k:g}/{n:g} = {pct:.3f}%; complement {100 - pct:.3f}%; claim states {rep}"
            out.append(KofN(k, n, pct, rep, obt, hit is not None, det + (f" -> consistent via {hit}" if hit else " -> does not match k/N or its complement (the numbers may refer to different things)")))
    return out
