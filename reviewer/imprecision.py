"""Diferencias explicables por redondeo: una afirmación con un número impreso con pocos decimales ('como máximo 4 %') no queda
contradicha por un valor que el redondeo de ese número explica (4,1 %). Decisión por CÓDIGO, no por el modelo."""
from __future__ import annotations

from .compare import parse_reported
from .schemas import LlmNumericGap


def explained_by_rounding(gap: LlmNumericGap) -> tuple[bool, str]:
    c, o = parse_reported(gap.claimed_text), parse_reported(gap.observed_text)
    if c is None or o is None:
        return False, ""
    cv, cd = c
    ov, od = o
    half_c = 0.5 * 10 ** (-cd)          # el número de la afirmación está redondeado a cd decimales
    half_o = 0.5 * 10 ** (-od)
    if gap.relation == "at_most":       # ≤ cv  (se admite hasta cv + media unidad del redondeo de cv)
        ok = ov - half_o <= cv + half_c + 1e-12
        lim = f"<= {cv + half_c:g}"
    elif gap.relation == "at_least":
        ok = ov + half_o >= cv - half_c - 1e-12
        lim = f">= {cv - half_c:g}"
    else:                                # approx / equal
        ok = abs(ov - cv) <= half_c + half_o + 1e-12
        lim = f"within {half_c + half_o:g} of {cv:g}"
    if not ok:
        return False, ""
    return True, (f"claim says {gap.relation.replace('_', ' ')} {gap.claimed_text} (rounded to {cd} decimal(s)); the paper reports "
                  f"{gap.observed_text}, which rounding of the claim's number explains (range {lim}): imprecise wording, not a contradiction")
