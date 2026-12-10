"""Comprobaciones estadísticas DETERMINISTAS (código puro; el modelo solo elige la relación y extrae los números).

Todas las tolerancias vienen del redondeo impreso: cada número x con d decimales representa [x-0.5*10^-d, x+0.5*10^-d],
y la relación se acepta si los intervalos resultantes (aritmética de intervalos sobre las esquinas) se solapan.

Tipos:
  proportion  count, total      -> pct              (porcentaje desde conteos)
  or_2x2      a, b, c, d        -> or, ci_low, ci_high  (OR y IC de Woolf al 95 % desde una tabla 2x2)
  est_ci_p    (ninguno)         -> estimate, ci_low, ci_high, [p]  (orden, simetría del IC y p implícito del IC)
  sum         part1..partN      -> total            (suma de partes)
  percent_sum part1..partN      -> (100)            (porcentajes que deben sumar ~100)
  difference  a, b              -> difference
  ratio       a, b              -> ratio
  mean_diff   m1, sd1, n1, m2, sd2, n2 -> difference, p   (diferencia de medias aproximada, Welch; ignora correlación intra-sujeto)
  group_trend e1,n1, e2,n2, ... [s1,s2,...] -> rate1..k (%), p_trend   (incidencia por grupo y prueba de tendencia Cochran-Armitage)
"""
from __future__ import annotations

import itertools
import math
from dataclasses import dataclass

from scipy.stats import norm

from .compare import parse_reported

Z95 = 1.959963984540054


@dataclass
class Check:
    label: str
    reported: str
    obtained: str
    status: str      # reproduced | mismatch | inconclusive
    detail: str


def _iv(text: str) -> tuple[float, float, float] | None:
    """(valor, mínimo, máximo) según el redondeo impreso."""
    p = parse_reported(text)
    if p is None:
        return None
    v, d = p
    h = 0.5 * 10 ** (-d)
    return v, v - h, v + h


def _overlap(a: tuple[float, float], b: tuple[float, float], eps: float = 1e-12) -> bool:
    return max(a[0], b[0]) <= min(a[1], b[1]) + eps


def _fmt(x: float) -> str:
    return f"{x:.6g}"


def _num_inputs(inputs: dict[str, str], names: list[str]):
    out = {}
    for n in names:
        iv = _iv(inputs.get(n, ""))
        if iv is None:
            return None
        out[n] = iv
    return out


# ------------------------------------------------------------------ relaciones ----------------
def _proportion(inputs, reported) -> list[Check]:
    iv = _num_inputs(inputs, ["count", "total"])
    rep = reported.get("pct")
    if iv is None or rep is None or _iv(rep) is None:
        return [Check("pct", rep or "", "", "inconclusive", "missing or unparsable count/total/pct")]
    c, t = iv["count"][0], iv["total"][0]
    if t <= 0:
        return [Check("pct", rep, "", "inconclusive", "total must be positive")]
    is_pct = "%" in rep or _iv(rep)[0] > 1.0
    obtained = 100 * c / t if is_pct else c / t
    lo = min(100 * a / b if is_pct else a / b for a, b in itertools.product((iv["count"][1], iv["count"][2]), (iv["total"][1], iv["total"][2])))
    hi = max(100 * a / b if is_pct else a / b for a, b in itertools.product((iv["count"][1], iv["count"][2]), (iv["total"][1], iv["total"][2])))
    r = _iv(rep)
    ok = _overlap((r[1], r[2]), (lo, hi))
    detail = f"{_fmt(c)}/{_fmt(t)} = {_fmt(obtained)}{'%' if is_pct else ''} vs reported {rep}"
    status = "reproduced" if ok else "mismatch"
    full = 100.0 if is_pct else 1.0
    if not ok and _overlap((r[1], r[2]), (full - hi, full - lo)):
        status = "inconclusive"
        detail += " | the reported value matches the COMPLEMENT of the computed proportion (e.g. specificity vs false-positive rate): the inputs are probably mapped to the wrong quantity"
    return [Check("pct", rep, _fmt(obtained), status, detail)]


def _or_2x2(inputs, reported, adjusted: bool = False) -> list[Check]:
    iv = _num_inputs(inputs, ["a", "b", "c", "d"])
    if iv is None:
        return [Check("or", reported.get("or", ""), "", "inconclusive", "missing or unparsable 2x2 counts")]
    a, b, c, d = (iv[k][0] for k in "abcd")
    if min(a, b, c, d) <= 0:
        return [Check("or", reported.get("or", ""), "", "inconclusive", "a zero cell: Woolf interval undefined")]
    orr = a * d / (b * c)
    se = math.sqrt(1 / a + 1 / b + 1 / c + 1 / d)
    lo, hi = math.exp(math.log(orr) - Z95 * se), math.exp(math.log(orr) + Z95 * se)
    out = []
    for name, val in (("or", orr), ("ci_low", lo), ("ci_high", hi)):
        rep = reported.get(name)
        if rep is None:
            continue
        r = _iv(rep)
        if r is None:
            out.append(Check(name, rep, _fmt(val), "inconclusive", "unparsable reported value"))
            continue
        ok = _overlap((r[1], r[2]), (val * 0.995, val * 1.005)) if name != "or" else _overlap((r[1], r[2]), (val - 1e-9, val + 1e-9)) or abs(val - r[0]) <= abs(r[2] - r[1]) / 2
        # los IC pueden calcularse con otros métodos (exacto, Cornfield): tolerancia relativa de 1.5 %
        detail = f"from 2x2 [{_fmt(a)},{_fmt(b)};{_fmt(c)},{_fmt(d)}]: crude {name} = {_fmt(val)}"
        if name != "or" and not ok and abs(val - r[0]) / max(abs(r[0]), 1e-12) <= 0.015:
            ok, detail = True, detail + " (within 1.5 %; the interval method may differ)"
        status = "reproduced" if ok else "mismatch"
        if adjusted and not ok:
            inside = lo <= r[0] <= hi
            rel = abs(val - r[0]) / max(abs(r[0]), 1e-12) * 100
            status = "recomputed_only"
            detail += (f" (crude OR {_fmt(orr)}, Woolf 95% CI {_fmt(lo)}-{_fmt(hi)}). The reported {name} {rep} is ADJUSTED, so equality with the "
                       f"crude value is not expected; it differs by {rel:.1f}% and {'lies inside' if inside else 'lies OUTSIDE'} the crude 95% CI")
        out.append(Check(name, rep, _fmt(val), status, detail))
    return out or [Check("or", "", _fmt(orr), "inconclusive", "no reported OR/CI to compare")]


def _est_ci_p(inputs, reported, scale: str) -> list[Check]:
    est, lo, hi = (_iv(reported.get(k, "")) for k in ("estimate", "ci_low", "ci_high"))
    if est is None or lo is None or hi is None:
        return [Check("est_ci_p", "", "", "inconclusive", "estimate / ci_low / ci_high missing or unparsable")]
    out: list[Check] = []
    rep_txt = f"{reported['estimate']} ({reported['ci_low']}-{reported['ci_high']})"
    ordered = lo[1] <= est[2] and est[1] <= hi[2] and lo[0] <= hi[0]
    out.append(Check("ordering", rep_txt, "", "reproduced" if ordered else "mismatch",
                     "lower <= estimate <= upper" if ordered else "estimate lies outside its confidence interval"))
    ratio = scale == "ratio"
    if ratio and min(lo[1], est[1], hi[1]) <= 0:
        out.append(Check("symmetry", rep_txt, "", "inconclusive", "ratio scale needs positive values"))
        return out
    corners = list(itertools.product((lo[1], lo[2]), (hi[1], hi[2])))
    centers = [math.sqrt(l * h) if ratio else (l + h) / 2 for l, h in corners]
    cmin, cmax = min(centers), max(centers)
    sym = _overlap((est[1], est[2]), (cmin, cmax))
    mid = math.sqrt(lo[0] * hi[0]) if ratio else (lo[0] + hi[0]) / 2
    out.append(Check("symmetry", rep_txt, _fmt(mid), "reproduced" if sym else "mismatch",
                     f"estimate vs {'geometric' if ratio else 'arithmetic'} midpoint of the CI: {_fmt(mid)}"))
    if reported.get("p"):
        ptxt = reported["p"]
        pr = _iv(ptxt)
        if pr is None:
            out.append(Check("p_vs_ci", ptxt, "", "inconclusive", "unparsable p"))
            return out
        ps = []
        for e, l, h in itertools.product((est[1], est[2]), (lo[1], lo[2]), (hi[1], hi[2])):
            if ratio and min(e, l, h) <= 0:
                continue
            se = (math.log(h) - math.log(l)) / (2 * Z95) if ratio else (h - l) / (2 * Z95)
            if se <= 0:
                continue
            z = (math.log(e) if ratio else e) / se
            ps.append(2 * norm.sf(abs(z)))
        if not ps:
            out.append(Check("p_vs_ci", ptxt, "", "inconclusive", "cannot derive p from the CI"))
            return out
        pmin, pmax = min(ps), max(ps)
        pc = _fmt(sum(ps) / len(ps))
        if "<" in ptxt:
            ok = pmin < pr[0] * 1.0001 or pmin < pr[2]
        elif ">" in ptxt:
            ok = pmax > pr[0]
        else:
            ok = _overlap((pr[1], pr[2]), (pmin, pmax))
            if not ok:   # IC y p pueden venir de métodos distintos (Wald vs verosimilitud): se tolera 10 % en z
                zr, zc = norm.isf(max(pr[0], 1e-300) / 2), norm.isf(max(sum(ps) / len(ps), 1e-300) / 2)
                ok = zr > 0 and abs(zr - zc) / zr <= 0.10
        out.append(Check("p_vs_ci", ptxt, pc, "reproduced" if ok else "mismatch",
                         f"p implied by the confidence interval ≈ {pc} (range {_fmt(pmin)}-{_fmt(pmax)}) vs reported {ptxt}"))
    return out


def _sum(inputs, reported, expect_100: bool = False) -> list[Check]:
    parts = [_iv(v) for v in inputs.values()]
    if not parts or any(p is None for p in parts):
        return [Check("total", "", "", "inconclusive", "missing or unparsable parts")]
    lo, hi = sum(p[1] for p in parts), sum(p[2] for p in parts)
    total = sum(p[0] for p in parts)
    if expect_100:
        # porcentajes (suman 100) o proporciones (suman 1): se decide por el '%' impreso o por la magnitud
        pct = any("%" in v for v in inputs.values()) or total > 1.5
        target = 100.0 if pct else 1.0
        ok = lo <= target + 1e-9 and hi >= target - 1e-9
        return [Check("sum_100" if pct else "sum_1", _fmt(target), _fmt(total), "reproduced" if ok else "mismatch",
                      f"{'percentages' if pct else 'proportions'} sum to {_fmt(total)} (rounding allows {_fmt(lo)}-{_fmt(hi)}; expected {_fmt(target)})")]
    rep = _iv(reported.get("total", ""))
    if rep is None:
        return [Check("total", reported.get("total", ""), _fmt(total), "inconclusive", "unparsable reported total")]
    ok = _overlap((rep[1], rep[2]), (lo, hi))
    return [Check("total", reported["total"], _fmt(total), "reproduced" if ok else "mismatch",
                  f"sum of parts = {_fmt(total)} vs reported total {reported['total']}")]


def _diff_or_ratio(inputs, reported, kind: str) -> list[Check]:
    iv = _num_inputs(inputs, ["a", "b"])
    rep = _iv(reported.get(kind, ""))
    if iv is None or rep is None:
        return [Check(kind, reported.get(kind, ""), "", "inconclusive", "missing or unparsable inputs")]
    vals = []
    for x, y in itertools.product((iv["a"][1], iv["a"][2]), (iv["b"][1], iv["b"][2])):
        if kind == "ratio":
            if y == 0:
                return [Check(kind, reported[kind], "", "inconclusive", "division by zero")]
            vals.append(x / y)
        else:
            vals.append(x - y)
    obtained = iv["a"][0] / iv["b"][0] if kind == "ratio" and iv["b"][0] else iv["a"][0] - iv["b"][0]
    ok = _overlap((rep[1], rep[2]), (min(vals), max(vals)))
    return [Check(kind, reported[kind], _fmt(obtained), "reproduced" if ok else "mismatch",
                  f"{kind} of the printed inputs = {_fmt(obtained)} vs reported {reported[kind]}")]


# tipos que RECALCULAN una estadística (no solo comprueban coherencia interna)
RECOMPUTE_KINDS = {"or_2x2", "mean_diff", "group_trend"}


def _p_less_than(reported_p: str, p: float) -> tuple[str, str]:
    """Compara un p calculado con el p reportado ('<0.001', '0.004', ...)."""
    t = reported_p.replace(" ", "").replace("\u2009", "")
    if t[:1] in "<\u2264":
        thr = parse_reported(t[1:])
        if thr is None:
            return "inconclusive", "unparsable reported p"
        return ("reproduced" if p <= thr[0] * 1.0000001 else "mismatch"), f"p = {p:.3g} vs reported {reported_p}"
    pr = _iv(t)
    if pr is None:
        return "inconclusive", "unparsable reported p"
    # un p aproximado (ignora correlación entre observaciones) solo permite concluir el orden de magnitud
    same = abs(math.log10(max(p, 1e-300)) - math.log10(max(pr[0], 1e-300))) <= 0.7
    return ("reproduced" if same else "inconclusive"), f"approximate p = {p:.3g} vs reported {reported_p} (order of magnitude only)"


def _mean_diff(inputs, reported) -> list[Check]:
    iv = _num_inputs(inputs, ["m1", "sd1", "n1", "m2", "sd2", "n2"])
    if iv is None:
        return [Check("mean_diff", "", "", "inconclusive", "missing or unparsable inputs (need m1, sd1, n1, m2, sd2, n2)")]
    m1, sd1, n1, m2, sd2, n2 = (iv[k][0] for k in ("m1", "sd1", "n1", "m2", "sd2", "n2"))
    if n1 <= 1 or n2 <= 1:
        return [Check("mean_diff", "", "", "inconclusive", "sample sizes too small")]
    d = m1 - m2
    se = math.sqrt(sd1 ** 2 / n1 + sd2 ** 2 / n2)
    z = d / se if se else float("inf")
    p = 2 * norm.sf(abs(z))
    lo, hi = d - Z95 * se, d + Z95 * se
    note = (f"approximate Welch comparison from the printed summary statistics: difference {_fmt(d)} "
            f"(95% CI {_fmt(lo)} to {_fmt(hi)}), z = {_fmt(z)}, p = {p:.3g}; it ignores repeated measures/clustering and adjustment, so it is approximate")
    out = []
    if "difference" in reported:
        rep = _iv(reported["difference"])
        if rep is not None:
            # incertidumbre por redondeo de las medias impresas
            lo_d = iv["m1"][1] - iv["m2"][2]
            hi_d = iv["m1"][2] - iv["m2"][1]
            ok = _overlap((rep[1], rep[2]), (lo_d, hi_d))
            out.append(Check("difference", reported["difference"], _fmt(d), "reproduced" if ok else "mismatch", note))
    if "p" in reported:
        st, det = _p_less_than(reported["p"], p)
        out.append(Check("p", reported["p"], f"{p:.3g}", st, det + "; " + note))
    if not out:
        out.append(Check("mean_diff", "", f"{_fmt(d)} (p={p:.3g})", "recomputed_only", note))
    return out


def _group_trend(inputs, reported) -> list[Check]:
    ks = sorted({int(k[1:]) for k in inputs if len(k) > 1 and k[0] in "en" and k[1:].isdigit()})
    if len(ks) < 2:
        return [Check("group_trend", "", "", "inconclusive", "need at least two groups (e1,n1,e2,n2,...)")]
    ev, tot, sc = [], [], []
    for k in ks:
        e, n = _iv(inputs.get(f"e{k}", "")), _iv(inputs.get(f"n{k}", ""))
        if e is None or n is None or n[0] <= 0 or e[0] > n[0]:
            return [Check("group_trend", "", "", "inconclusive", f"group {k}: missing/invalid events or total")]
        ev.append(e[0]); tot.append(n[0])
        s = _iv(inputs.get(f"s{k}", ""))
        sc.append(s[0] if s else float(k))
    N, R = sum(tot), sum(ev)
    pbar = R / N
    rates = [100 * e / n for e, n in zip(ev, tot)]
    T = sum(s * (e - n * pbar) for s, e, n in zip(sc, ev, tot))
    sbar = sum(s * n for s, n in zip(sc, tot)) / N
    var = pbar * (1 - pbar) * sum(n * (s - sbar) ** 2 for s, n in zip(sc, tot))
    z = T / math.sqrt(var) if var > 0 else 0.0
    p = 2 * norm.sf(abs(z))
    out: list[Check] = []
    for i, r in enumerate(rates, 1):
        key = f"rate{i}"
        if key in reported:
            rep = _iv(reported[key])
            if rep is not None:
                ok = rep[1] - 1e-9 <= r <= rep[2] + 1e-9
                out.append(Check(key, reported[key], _fmt(r), "reproduced" if ok else "mismatch",
                                 f"group {i}: {_fmt(ev[i-1])}/{_fmt(tot[i-1])} = {r:.2f}%"))
    note = (f"recomputed from group counts: incidence per group = " + ", ".join(f"{r:.1f}%" for r in rates) +
            f"; Cochran-Armitage trend test z = {_fmt(z)}, p = {p:.3g} (crude, unadjusted, scores {', '.join(_fmt(x) for x in sc)})")
    if "p_trend" in reported:
        st, det = _p_less_than(reported["p_trend"], p)
        out.append(Check("p_trend", reported["p_trend"], f"{p:.3g}", st, det + "; " + note))
    if not out:
        out.append(Check("group_trend", "", ", ".join(f"{r:.1f}%" for r in rates) + f"; p_trend={p:.3g}", "recomputed_only", note))
    return out


def run_relation(kind: str, scale: str, inputs: dict[str, str], reported: dict[str, str], exact_relation: bool,
                 adjusted: bool = False) -> list[Check]:
    inputs = {k.lower().strip(): v for k, v in inputs.items()}
    reported = {k.lower().strip(): v for k, v in reported.items()}
    try:
        if kind == "proportion":
            res = _proportion(inputs, reported)
        elif kind == "or_2x2":
            res = _or_2x2(inputs, reported, adjusted)
        elif kind == "est_ci_p":
            res = _est_ci_p(inputs, reported, scale)
        elif kind == "sum":
            res = _sum(inputs, reported)
        elif kind == "percent_sum":
            res = _sum(inputs, reported, expect_100=True)
        elif kind in ("difference", "ratio"):
            res = _diff_or_ratio(inputs, reported, kind)
        elif kind == "mean_diff":
            res = _mean_diff(inputs, reported)
        elif kind == "group_trend":
            res = _group_trend(inputs, reported)
        else:
            res = [Check(kind, "", "", "inconclusive", f"unknown relation kind {kind!r}")]
    except (ValueError, ZeroDivisionError, OverflowError) as e:
        res = [Check(kind, "", "", "inconclusive", f"calculation error: {e}")]
    if adjusted:             # valor reportado ajustado: el recálculo crudo es informativo, no una discrepancia
        for c in res:
            if c.status == "mismatch":
                c.status = "recomputed_only"
                c.detail += " | the reported value is adjusted: this crude recomputation is informational (exact equality is not expected)"
    if not exact_relation:   # puede haber ajuste / otras entradas: una discrepancia no es concluyente
        for c in res:
            if c.status == "mismatch":
                c.status = "inconclusive"
                c.detail += " | the paper does not state that this number is computed directly from these inputs (adjustment possible)"
    return res
