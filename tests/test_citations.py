"""Pruebas del validador de citas con una fuente sintética (sin PDFs ni API). Ejecutar: python -m pytest tests -q
o simplemente: python tests/test_citations.py"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from reviewer.citations import normalize, validate_citation  # noqa: E402
from reviewer.config import Settings  # noqa: E402
from reviewer.schemas import LlmCitation  # noqa: E402
from reviewer.sources import PaperBundle, Source, Unit  # noqa: E402


def make_bundle() -> PaperBundle:
    paper = Source("paper.pdf", "paper", [
        Unit("p1.b1", "The hazard ratio was 1.52 (95% CI, 1.21–1.90) in men.", page=1, section="Results"),
        Unit("p1.b2", "Participants were followed for a median of 7.4 years and the model improved discrimi-", page=1),
        Unit("p2.b1", "nation (C statistic 0.85).", page=2),
        Unit("p2.b2", "Table 2. Baseline characteristics.", page=2, element="Table 2"),
    ])
    paper.finalize()
    data = Source("data/t.csv", "data", [Unit("L1", "model,auc", line=1), Unit("L2", "full,0.85", line=2)])
    data.finalize()
    return PaperBundle("t", ".", [paper, data], [])


def cite(src, uid, quote, role="supports"):
    return LlmCitation(source_id=src, unit_id=uid, quote=quote, role=role)


def test_all():
    b, st = make_bundle(), Settings()
    # exacta (con guion tipográfico distinto)
    r = validate_citation(cite("paper.pdf", "p1.b1", "hazard ratio was 1.52 (95% CI, 1.21-1.90)"), b, st)
    assert r.status == "exact" and r.page == 1 and r.section == "Results"
    # número alterado -> inválida
    assert validate_citation(cite("paper.pdf", "p1.b1", "hazard ratio was 1.25 (95% CI, 1.21-1.90)"), b, st).status == "invalid"
    # unidad equivocada -> reubicada por código
    r = validate_citation(cite("paper.pdf", "p2.b1", "hazard ratio was 1.52 (95% CI, 1.21-1.90) in men"), b, st)
    assert r.status == "relocated" and r.unit_id == "p1.b1"
    # espacios no pueden fundir números
    assert validate_citation(cite("paper.pdf", "p1.b1", "ratio was 1.5 2 (95% CI"), b, st).status == "invalid"
    # inventada
    assert validate_citation(cite("paper.pdf", "p1.b1", "This sentence does not exist anywhere."), b, st).status == "invalid"
    # fuente inexistente
    assert validate_citation(cite("nope.pdf", "p1.b1", "hazard ratio was 1.52 (95% CI"), b, st).status == "invalid"
    # cruza dos bloques consecutivos
    r = validate_citation(cite("paper.pdf", "p1.b2", "the model improved discrimination (C statistic 0.85)"), b, st)
    assert r.status in ("exact", "relocated"), r
    # fuente por nombre de archivo sin carpeta
    assert validate_citation(cite("t.csv", "L2", "full,0.85"), b, st).status == "exact"
    # cita demasiado corta
    assert validate_citation(cite("paper.pdf", "p1.b1", "was"), b, st).status == "invalid"
    # elipsis: fragmentos en orden
    assert validate_citation(cite("paper.pdf", "p1.b1", "The hazard ratio was 1.52 ... 95% CI, 1.21-1.90) in men."), b, st).status == "exact"
    # pie de tabla
    assert validate_citation(cite("paper.pdf", "p2.b2", "Table 2. Baseline characteristics."), b, st).element == "Table 2"
    assert normalize("ﬁnd  “x”") == 'find "x"'


def test_new_rules():
    from reviewer.citations import classify_evidence, is_tabular
    from reviewer.evidence_rules import enforce_primary_rule
    from reviewer.repair import candidate_units
    from reviewer.schemas import CheckedCitation, ClaimResult, Level, Verdict

    paper = Source("paper.pdf", "paper", [
        Unit("p5.b1", "Each additional risk allele was associated with a higher risk", page=5),
        Unit("p5.b2", "of incident diabetes (odds ratio, 1.12; 95% CI, 1.07 to 1.18)", page=5),
        Unit("p5.b3", "in the pooled cohort after adjustment for age and sex.", page=5),
        Unit("p6.b1", "Model 1  0.534  0.581  0.01  0.62  0.71", page=6),
        Unit("p6.b2", "The \ufb01nal model had a net change of \u22120.25 points", page=6),
    ])
    paper.finalize()
    b = PaperBundle("t", ".", [paper], [])
    st = Settings()
    # menos Unicode + ligadura (U+FB01) + salto de línea
    assert validate_citation(cite("paper.pdf", "p6.b2", "The final model had a net change of -0.25 points"), b, st).status == "exact"
    assert validate_citation(cite("paper.pdf", "p6.b2", "The final model had\n a net change of \u22120.25 points"), b, st).status == "exact"
    # abarca tres bloques adyacentes desde el primero
    r = validate_citation(cite("paper.pdf", "p5.b1", "higher risk of incident diabetes (odds ratio, 1.12; 95% CI, 1.07 to 1.18) in the pooled cohort"), b, st)
    assert r.status == "exact" and r.unit_id == "p5.b1", r
    # número alterado dentro de bloques adyacentes -> inválida
    assert validate_citation(cite("paper.pdf", "p5.b1", "higher risk of incident diabetes (odds ratio, 1.21; 95% CI, 1.07 to 1.18)"), b, st).status == "invalid"
    # candidatos para reparar: incluye los bloques parecidos y sus vecinos
    cands = candidate_units(paper, "associated with higher risk of incident diabetes odds ratio 1.12", paper.get("p5.b2"))
    assert {"p5.b1", "p5.b2", "p5.b3"} <= {u.uid for u in cands}
    # tipo de evidencia
    assert is_tabular("Model 1  0.534  0.581  0.01  0.62  0.71")
    assert classify_evidence(paper, paper.get("p6.b1")) == "primary_evidence"
    assert classify_evidence(paper, paper.get("p5.b2")) == "author_statement"
    # regla: Verified numérico solo con declaración de autores => confianza máxima Medium + nota
    cc = CheckedCitation(source_id="paper.pdf", unit_id="p5.b2", quote="x", role="supports", status="exact")
    c = ClaimResult(number=1, text="t", kind="quantitative", verdict=Verdict.VERIFIED, confidence=Level.HIGH, evidence=[cc])
    out = enforce_primary_rule(c, "en")
    assert out.confidence == Level.MEDIUM and out.notes
    cp = cc.model_copy(update={"evidence_type": "primary_evidence"})
    assert enforce_primary_rule(c.model_copy(update={"evidence": [cp]}), "en").confidence == Level.HIGH
    # afirmación cualitativa: no se limita
    assert enforce_primary_rule(c.model_copy(update={"kind": "qualitative"}), "en").confidence == Level.MEDIUM


if __name__ == "__main__":
    test_new_rules()
    test_all()
    print("OK: validador de citas")
