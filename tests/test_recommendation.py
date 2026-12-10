"""Reglas por código de la recomendación y filtro de cifras."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from reviewer.assess import _figures, _filter_sentences
from reviewer.recommendation import apply_recommendation_rules as rules
from reviewer.schemas import CheckedCitation, ClaimResult, IssueResult, Level, Recommendation as R, Verdict


def claim(v=Verdict.VERIFIED, conf=Level.HIGH):
    return ClaimResult(number=1, text="x", kind="quantitative", verdict=v, confidence=conf)


def issue(sev):
    return IssueResult(title="t", description="d", severity=sev, related_claims=[], evidence=[])


def test_rules():
    assert rules(R.ACCEPT, [claim()], [])[0] == R.ACCEPT
    assert rules(R.ACCEPT, [claim(Verdict.CONTRADICTED)], [])[0] == R.MINOR
    assert rules(R.ACCEPT, [claim()], [issue("major")])[0] == R.MINOR
    assert rules(R.ACCEPT, [claim()], [issue("suspected"), issue("minor")])[0] == R.ACCEPT      # sin peso
    assert rules(R.MAJOR, [claim()], [issue("suspected")])[0] == R.MINOR                          # una sospecha no basta
    assert rules(R.MAJOR, [claim()], [issue("major")])[0] == R.MAJOR
    assert rules(R.MAJOR, [claim(Verdict.CONTRADICTED, Level.HIGH)], [])[0] == R.MAJOR
    assert rules(R.MAJOR, [claim(Verdict.CONTRADICTED, Level.LOW)], [])[0] == R.MINOR             # contradicción no material
    assert rules(R.REJECT, [claim()], [issue("major")])[0] == R.MAJOR
    assert rules(R.REJECT, [claim(Verdict.CONTRADICTED)], [issue("major")])[0] == R.REJECT


def test_figures():
    assert "11.9" in _figures("NRI of 11.9% in the young") and "22" in _figures("in 22 samples") and not _figures("in 5 cases in 2008")
    txt, n = _filter_sentences("Table 3 gives 19 of 22. The value was 0.55.", {"0.55", "22"})
    assert n == 1 and "0.55" in txt and "19" not in txt


def test_severity_check_with_stub():
    import asyncio
    from reviewer.assess import _check_severity
    from reviewer.metrics import Metrics
    from reviewer.schemas import CheckedCitation, LlmIssueCheck, LlmIssueChecks

    class Stub:
        def __init__(self, shows): self.shows = shows
        async def generate(self, **kw):
            return LlmIssueChecks(checks=[LlmIssueCheck(index=1, shows_problem=self.shows, reason="r")])

    def mk():
        return [IssueResult(title="t", description="d", severity="major", related_claims=[], evidence=[])]
    for shows, expect in ((True, "major"), (False, "suspected")):
        iss, m = mk(), Metrics(paper_id="x")
        asyncio.run(_check_severity(Stub(shows), iss, m))
        assert iss[0].severity == expect, (shows, iss[0].severity)
    iss = [IssueResult(title="t", description="d", severity="minor", related_claims=[], evidence=[])]
    asyncio.run(_check_severity(Stub(False), iss, Metrics(paper_id="x")))
    asyncio.run(_check_severity(Stub(True), (iss2 := [IssueResult(title="t", description="d", severity="minor", related_claims=[], evidence=[])]), Metrics(paper_id="x")))
    assert iss2[0].severity == "minor"
    assert iss[0].severity == "suspected"        # también las menores: sin ambos lados citados no hay peso


def test_rationale_cleaning():
    from reviewer.assess import clean_rationale
    allowed = {"155", "153", "2", "7", "812"}
    txt, n = clean_rationale("Two cases differ (155 vs 153). A 1-case difference was found. The paper is groundbreaking. Claims 7 and 9 are open. 7 of 812 were positive.",
                             allowed, "the authors report a cohort")
    assert n == 2 and "1-case" not in txt and "groundbreaking" not in txt and "Claims 7 and 9" in txt and "7 of 812" in txt, txt
    txt, n = clean_rationale("A novel approach.", set(), "this is a novel approach by the authors")
    assert n == 0                                   # si el paper usa la palabra, no es un adjetivo sin respaldo


def test_contradiction_confidence():
    from reviewer.evidence_rules import enforce_primary_rule as e
    mk = lambda conf, conflict: ClaimResult(number=1, text="x", kind="qualitative", verdict=Verdict.CONTRADICTED, confidence=conf,
                                            conflict=conflict, stated_at=CheckedCitation(source_id="p", unit_id="u", quote="q", role="context", status="exact"))
    r = e(mk(Level.HIGH, "inference"), "en")
    assert r.verdict == Verdict.CANNOT_ASSESS and r.confidence == Level.LOW and "inference" in r.notes[-1]
    assert e(mk(Level.HIGH, "direct"), "en").confidence == Level.HIGH
    assert e(mk(Level.HIGH, "none"), "en").confidence == Level.HIGH      # p. ej. contradicción por reproducción


def test_published_correction_is_documented():
    import asyncio
    from reviewer.assess import _check_severity, _published_correction
    from reviewer.metrics import Metrics
    from reviewer.schemas import CheckedCitation, LlmIssueCheck, LlmIssueChecks

    class Stub:
        async def generate(self, **kw):
            return LlmIssueChecks(checks=[LlmIssueCheck(index=1, shows_problem=False, reason="r")])

    def cite(src):
        return CheckedCitation(source_id=src, unit_id="p1.b1", quote="q", role="supports", status="exact")
    fix = IssueResult(title="Erratum", description="d", severity="minor", related_claims=[], evidence=[cite("supplements/correction.pdf")])
    other = IssueResult(title="Other", description="d", severity="minor", related_claims=[], evidence=[cite("paper.pdf")])
    assert _published_correction(fix) and not _published_correction(other)
    issues = [fix, other]
    asyncio.run(_check_severity(Stub(), issues, Metrics(paper_id="x")))
    assert fix.severity == "minor"                 # evidencia suficiente por sí sola
    assert other.severity == "suspected"


def test_label():
    from reviewer.labels import verdict_label
    assert verdict_label("cannot_assess") == "Cannot be assessed"


if __name__ == "__main__":
    test_published_correction_is_documented(); test_label(); test_severity_check_with_stub(); test_rationale_cleaning(); test_contradiction_confidence(); print("OK: severidad / racional / contradicciones")
