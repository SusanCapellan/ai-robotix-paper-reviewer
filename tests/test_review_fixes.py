"""Redondeo, 'consistent' vs 'reproduced', deduplicación, tendencia por grupos y diferencia de medias, secciones. Sin API.
Ejecutar: python tests/test_review_fixes.py"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from reviewer.citations import dedupe_citations  # noqa
from reviewer.imprecision import explained_by_rounding  # noqa
from reviewer.pdf_reader import _canon_heading  # noqa
from reviewer.reproduce import _relabel  # noqa
from reviewer.schemas import (CheckedCitation, ClaimResult, Level, LlmCitation, LlmNumericGap, LlmVerdict,  # noqa
                              ReproductionItem, Verdict)
from reviewer.stats_checks import run_relation  # noqa
from reviewer.verify import apply_evidence_rules  # noqa
from reviewer.evidence_rules import enforce_primary_rule  # noqa


def test_rounding():
    assert explained_by_rounding(LlmNumericGap(claimed_text="4", observed_text="4.1", relation="at_most"))[0]
    assert not explained_by_rounding(LlmNumericGap(claimed_text="4", observed_text="5.2", relation="at_most"))[0]
    assert not explained_by_rounding(LlmNumericGap(claimed_text="4.0", observed_text="4.3", relation="at_most"))[0]
    assert explained_by_rounding(LlmNumericGap(claimed_text="10", observed_text="9.6", relation="at_least"))[0]
    assert not explained_by_rounding(LlmNumericGap(claimed_text="10", observed_text="9.0", relation="approx"))[0]
    # el veredicto: Contradicted por una diferencia de redondeo => Verified con nota de imprecisión
    c = CheckedCitation(source_id="paper.pdf", unit_id="p1.b1", quote="the genotype score reclassified 4.1% of subjects", role="contradicts", status="exact")
    base = ClaimResult(number=1, text="at most 4%", kind="quantitative", stated_at=c)
    raw = LlmVerdict(verdict=Verdict.CONTRADICTED, reasoning="r", evidence=[], confidence=Level.HIGH,
                     numeric_gap=LlmNumericGap(claimed_text="4", observed_text="4.1", relation="at_most"))
    out = apply_evidence_rules(base, raw, [c])
    assert out.verdict == Verdict.VERIFIED and out.imprecision and out.confidence != Level.HIGH
    raw2 = raw.model_copy(update={"numeric_gap": LlmNumericGap(claimed_text="4", observed_text="7.5", relation="at_most"), "conflict": "direct"})
    assert apply_evidence_rules(base, raw2, [c]).verdict == Verdict.CONTRADICTED


def test_contradicted_needs_claim_located():
    from reviewer.evidence_rules import enforce_primary_rule as e
    c = ClaimResult(number=1, text="x", kind="quantitative", verdict=Verdict.CONTRADICTED, confidence=Level.HIGH)
    assert e(c, "en").verdict == Verdict.CANNOT_ASSESS


def test_relabel_and_recomputed_rule():
    its = [ReproductionItem(claim_number=1, description="d", status="reproduced", check_type="stat_check", label="sum:total"),
           ReproductionItem(claim_number=1, description="d", status="reproduced", check_type="stat_check", label="mean_diff:p"),
           ReproductionItem(claim_number=1, description="d", status="reproduced", derivation="lookup"),
           ReproductionItem(claim_number=1, description="d", status="reproduced", derivation="recomputed")]
    _relabel(its)
    assert [i.status for i in its] == ["consistent", "approximate", "consistent", "reproduced"]
    # tope de confianza: sin primaria ni recálculo => Medium; con recálculo real => se mantiene
    cl = ClaimResult(number=1, text="x", kind="quantitative", verdict=Verdict.VERIFIED, confidence=Level.HIGH,
                     evidence=[CheckedCitation(source_id="paper.pdf", unit_id="p1.b1", quote="q", role="supports", status="exact")])
    assert enforce_primary_rule(cl, "en").confidence == Level.MEDIUM
    assert enforce_primary_rule(cl.model_copy(update={"recomputed": True}), "en").confidence == Level.HIGH


def test_dedupe_and_section():
    a = CheckedCitation(source_id="p", unit_id="u1", quote="same  text", role="context", status="exact")
    b = a.model_copy(update={"role": "supports", "quote": "same text"})
    assert len(dedupe_citations([a, b])) == 1 and dedupe_citations([a, b])[0].role == "supports"
    assert _canon_heading("Abstr act") == "Abstract" and _canon_heading("Related work") == "Related work"


def test_trend_and_meandiff():
    r = run_relation("group_trend", "ratio", {"e1": "41", "n1": "605", "e2": "169", "n2": "1562", "e3": "45", "n3": "267"},
                     {"rate1": "6.8", "rate2": "10.8", "rate3": "16.9", "p_trend": "<0.001"}, True)
    assert [c.status for c in r] == ["reproduced"] * 4, [(c.label, c.status) for c in r]
    r = run_relation("group_trend", "ratio", {"e1": "41", "n1": "605", "e2": "169", "n2": "1562"}, {"rate1": "9.9"}, True)
    assert r[0].status == "mismatch"
    r = run_relation("mean_diff", "difference", {"m1": "17.7", "sd1": "2.7", "n1": "255", "m2": "17.1", "sd2": "2.6", "n2": "5875"},
                     {"difference": "0.6", "p": "<0.001"}, True)
    assert all(c.status == "reproduced" for c in r) and "approximate" in r[0].detail


def test_consistency_and_binding():
    from reviewer.consistency import fix_mentions, prune_fragments
    from reviewer.reproduce import _bind_check
    from reviewer.schemas import LlmRelInput, LlmRelation
    from reviewer.sources import PaperBundle
    c1 = CheckedCitation(source_id="paper.pdf", unit_id="p9.b11", quote="Net reclassification improvement — % 4.1", role="supports",
                         status="exact", section="Results", table_ref="Table 4, row 'NRI'")
    c2 = CheckedCitation(source_id="paper.pdf", unit_id="p1.b13", quote="(P<0.001)", role="context", status="exact", section="Abstract")
    keep, n = prune_fragments([c1, c2])
    assert n == 1 and keep == [c1]
    txt, removed = fix_mentions("Table 4 and Table 3 show it; see Figure 1 and the Results section.", [c1])
    assert "Table 4" in txt and "Table 3" not in txt and "Figure 1" not in txt and "Results section" in txt and len(removed) == 2
    cit = LlmCitation(source_id="data/f.csv", unit_id="L2", quote="x", role="supports")
    rel = LlmRelation(claim_number=1, kind="group_trend", description="d", exact_relation=True, inputs=[LlmRelInput(name="e1", text="605", citation=cit)],
                      reported=[LlmRelInput(name="p_trend", text="0.001", citation=cit)])
    cl = {1: ClaimResult(number=1, text="no numbers here", kind="quantitative"),
          2: ClaimResult(number=2, text="605 participants had a low score", kind="quantitative")}
    assert _bind_check(rel, cl, None) == 2
    assert _bind_check(rel, {1: cl[1]}, None) is None


if __name__ == "__main__":
    for f in (test_rounding, test_contradicted_needs_claim_located, test_relabel_and_recomputed_rule, test_dedupe_and_section, test_trend_and_meandiff, test_consistency_and_binding):
        f()
    print("OK: correcciones de revision")


def test_new_general_rules():
    import pandas as pd
    from reviewer.assess import _filter_sentences, _figures
    from reviewer.claims import _dedupe_by_meaning
    from reviewer.kofn import check_text
    from reviewer.schemas import LlmClaim
    from reviewer.tabular import header_row
    from reviewer.compare import compare
    # cifras sin respaldo: se quita solo la oración con la cifra inventada
    txt, n = _filter_sentences("The score reclassified 4.1% overall. It reached 11.9% in the young subgroup.", {"4.1"})
    assert n == 1 and "11.9" not in txt and "4.1" in txt
    assert _figures("n=7, 2008, 0.55") == {"0.55"}
    # filas de título en Excel
    raw = pd.DataFrame([["Table S1. Title", None, None], [None, None, None], ["Patient", "Stage", "Result"], ["A", "I", "Positive"]])
    assert header_row(raw) == 2
    # k de N con umbral y complemento
    assert check_text("specificity greater than 99%, only 7 of 812 scored positive")[0].ok
    assert not check_text("12 of 50 had it (30%)")[0].ok
    # tres niveles de desviación
    assert compare("95%", "approx", 94.4, 0.02, 1.0)[0] == "minor_deviation"
    assert compare("95%", "approx", 80.0, 0.02, 1.0)[0] == "mismatch"
    assert compare("95%", "approx", 94.6, 0.02, 1.0)[0] == "reproduced"
    # deduplicación por significado
    mk = lambda t, u: LlmClaim(text=t, kind="quantitative", stated_at=LlmCitation(source_id="paper.pdf", unit_id=u, quote="q", role="context"))
    kept = _dedupe_by_meaning([mk("The study identified 1,031 unique differentially expressed genes", "p1.b1"),
                               mk("The analysis identified 1,031 unique differentially expressed genes in total", "p1.b1"),
                               mk("Neurons were downregulated", "p2.b1")])
    assert len(kept) == 2


if __name__ == "__main__":
    test_new_general_rules()
    print("OK: reglas nuevas")
