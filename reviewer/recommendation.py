"""Comprobación por código de la recomendación: el modelo propone, el código impone reglas mínimas de coherencia.

- Accept    -> solo si no hay afirmaciones Contradicted ni deficiencias con peso (major/critical con cita que las muestra).
- Major     -> solo con una deficiencia con peso o una contradicción material.
- Reject    -> solo con ambas cosas a la vez (deficiencia con peso Y contradicción material).
Las deficiencias 'suspected' (sin cita que las muestre) no pesan.
"""
from __future__ import annotations

from .schemas import ClaimResult, IssueResult, Level, Recommendation, Verdict

WEIGHTED = ("major", "critical")
_ORDER = [Recommendation.ACCEPT, Recommendation.MINOR, Recommendation.MAJOR, Recommendation.REJECT]


def apply_recommendation_rules(rec: Recommendation, claims: list[ClaimResult], issues: list[IssueResult]
                               ) -> tuple[Recommendation, list[str]]:
    weighted = [i for i in issues if i.severity in WEIGHTED]
    contradicted = [c for c in claims if c.verdict == Verdict.CONTRADICTED]
    material = [c for c in contradicted if c.confidence != Level.LOW]
    new, why = rec, []

    if new == Recommendation.REJECT and not (weighted and material):
        new = Recommendation.MAJOR
        why.append("Reject requires both a validated major issue and a material contradiction")
    if new == Recommendation.MAJOR and not (weighted or material):
        new = Recommendation.MINOR
        why.append("Major revision requires a validated major issue or a material contradiction (none found)")
    if new == Recommendation.ACCEPT and (contradicted or weighted):
        new = Recommendation.MINOR        # ajuste mínimo: no se sube a Major por cuenta propia
        why.append("Accept requires no Contradicted claims and no weighted issues "
                   f"(found {len(contradicted)} contradicted, {len(weighted)} weighted issue(s))")
    return new, why
