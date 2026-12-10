"""Pruebas de las comprobaciones estadísticas deterministas. Ejecutar: python tests/test_stats_checks.py"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from reviewer.stats_checks import run_relation  # noqa: E402


def st(res, label):
    return next(c.status for c in res if c.label == label)


def test_proportion():
    assert st(run_relation("proportion", "ratio", {"count": "345", "total": "1000"}, {"pct": "34.5%"}, True), "pct") == "reproduced"
    assert st(run_relation("proportion", "ratio", {"count": "345", "total": "1000"}, {"pct": "35.5%"}, True), "pct") == "mismatch"
    assert st(run_relation("proportion", "ratio", {"count": "1,208", "total": "4,000"}, {"pct": "30.2"}, True), "pct") == "reproduced"
    # sin garantía de relación exacta, una discrepancia no es concluyente
    assert st(run_relation("proportion", "ratio", {"count": "345", "total": "1000"}, {"pct": "40%"}, False), "pct") == "inconclusive"


def test_or():
    # a=30,b=70,c=10,d=90 -> OR = 3*... = (30*90)/(70*10)=3.857; Woolf CI ≈ 1.76-8.46
    r = run_relation("or_2x2", "ratio", {"a": "30", "b": "70", "c": "10", "d": "90"},
                     {"or": "3.86", "ci_low": "1.76", "ci_high": "8.46"}, True)
    assert [c.status for c in r] == ["reproduced"] * 3, [(c.label, c.status, c.detail) for c in r]
    r = run_relation("or_2x2", "ratio", {"a": "30", "b": "70", "c": "10", "d": "90"}, {"or": "2.10"}, True)
    assert r[0].status == "mismatch"
    r = run_relation("or_2x2", "ratio", {"a": "0", "b": "70", "c": "10", "d": "90"}, {"or": "2.10"}, True)
    assert r[0].status == "inconclusive"


def test_est_ci_p():
    # OR 1.52 (1.21-1.90): midpoint geométrico = 1.516; p ≈ 0.0002
    ok = run_relation("est_ci_p", "ratio", {}, {"estimate": "1.52", "ci_low": "1.21", "ci_high": "1.90", "p": "<0.001"}, True)
    assert all(c.status == "reproduced" for c in ok), [(c.label, c.status, c.detail) for c in ok]
    # estimación fuera del IC
    bad = run_relation("est_ci_p", "ratio", {}, {"estimate": "2.50", "ci_low": "1.21", "ci_high": "1.90"}, True)
    assert st(bad, "ordering") == "mismatch"
    # IC asimétrico incoherente
    bad = run_relation("est_ci_p", "ratio", {}, {"estimate": "1.30", "ci_low": "1.21", "ci_high": "1.90"}, True)
    assert st(bad, "symmetry") == "mismatch"
    # p incoherente con el IC (IC cruza 1 pero p<0.001)
    bad = run_relation("est_ci_p", "ratio", {}, {"estimate": "1.10", "ci_low": "0.90", "ci_high": "1.34", "p": "0.001"}, True)
    assert st(bad, "p_vs_ci") == "mismatch"
    # diferencia de medias 5.0 (2.0 a 8.0), p = 0.001
    d = run_relation("est_ci_p", "difference", {}, {"estimate": "5.0", "ci_low": "2.0", "ci_high": "8.0", "p": "0.001"}, True)
    assert all(c.status == "reproduced" for c in d), [(c.label, c.status, c.detail) for c in d]


def test_sums():
    assert run_relation("sum", "ratio", {"p1": "120", "p2": "80", "p3": "50"}, {"total": "250"}, True)[0].status == "reproduced"
    assert run_relation("sum", "ratio", {"p1": "120", "p2": "80", "p3": "50"}, {"total": "260"}, True)[0].status == "mismatch"
    assert run_relation("percent_sum", "ratio", {"a": "33.3", "b": "33.3", "c": "33.3"}, {}, True)[0].status == "reproduced"
    assert run_relation("percent_sum", "ratio", {"a": "40.0", "b": "35.0", "c": "30.0"}, {}, True)[0].status == "mismatch"


def test_percent_sum_accepts_fractions():
    assert run_relation("percent_sum", "ratio", {"a": "0.50", "b": "0.50"}, {}, True)[0].status == "reproduced"
    assert run_relation("percent_sum", "ratio", {"a": "0.50", "b": "0.40"}, {}, True)[0].status == "mismatch"
    assert run_relation("percent_sum", "ratio", {"a": "50%", "b": "50%"}, {}, True)[0].status == "reproduced"


def test_complement_is_not_a_contradiction():
    # 7 falsos positivos de 812 con "especificidad 99": es el complemento -> inconcluso, nunca discrepancia
    r = run_relation("proportion", "ratio", {"count": "7", "total": "812"}, {"pct": "99%"}, True)
    assert r[0].status == "inconclusive" and "COMPLEMENT" in r[0].detail


def test_qualified_numbers():
    from reviewer.reproduce import _is_qualified
    assert _is_qualified("99%", "The specificity of CancerSEEK was greater than 99%: only 7 of 812 scored positive.")
    assert _is_qualified("5", "with at least 5 events")
    assert _is_qualified("0.001", "p < 0.001")
    assert not _is_qualified("34.5%", "Prevalence was 34.5% in men.")


def test_adjusted_reported_value_is_recomputed_not_contradicted():
    # conteos 2x2 de un archivo de datos: crudo OR = 3.857 (IC 1.76-8.46); el paper reporta un OR AJUSTADO 3.20
    r = run_relation("or_2x2", "ratio", {"a": "30", "b": "70", "c": "10", "d": "90"}, {"or": "3.20"}, True, adjusted=True)
    assert r[0].status == "recomputed_only", (r[0].status, r[0].detail)
    assert "ADJUSTED" in r[0].detail and "lies inside" in r[0].detail and "3.857" in r[0].detail
    # ajustado fuera del IC crudo
    r = run_relation("or_2x2", "ratio", {"a": "30", "b": "70", "c": "10", "d": "90"}, {"or": "1.20"}, True, adjusted=True)
    assert r[0].status == "recomputed_only" and "OUTSIDE" in r[0].detail
    # sin ajuste, la misma discrepancia sí es una discrepancia
    assert run_relation("or_2x2", "ratio", {"a": "30", "b": "70", "c": "10", "d": "90"}, {"or": "3.20"}, True)[0].status == "mismatch"
    # si coincide aunque se declare ajustado, se reproduce
    assert run_relation("or_2x2", "ratio", {"a": "30", "b": "70", "c": "10", "d": "90"}, {"or": "3.86"}, True, adjusted=True)[0].status == "reproduced"


def test_diff_ratio():
    assert run_relation("difference", "ratio", {"a": "12.4", "b": "9.1"}, {"difference": "3.3"}, True)[0].status == "reproduced"
    assert run_relation("difference", "ratio", {"a": "12.4", "b": "9.1"}, {"difference": "4.3"}, True)[0].status == "mismatch"
    assert run_relation("ratio", "ratio", {"a": "6", "b": "4"}, {"ratio": "1.5"}, True)[0].status == "reproduced"


if __name__ == "__main__":
    for f in (test_proportion, test_or, test_est_ci_p, test_sums, test_percent_sum_accepts_fractions, test_complement_is_not_a_contradiction, test_qualified_numbers, test_adjusted_reported_value_is_recomputed_not_contradicted, test_diff_ratio):
        f()
    print("OK: comprobaciones estadísticas")
