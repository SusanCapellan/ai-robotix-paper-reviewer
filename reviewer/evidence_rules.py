"""Reglas de tipo de evidencia.

1. Un Verified sobre un resultado numérico exige al menos una evidencia PRIMARIA (tabla, valor en tabla, archivo de datos,
   código o resultado reproducido). Si solo hay declaraciones de los autores, la confianza máxima es Medium, con una nota.
2. Un resultado DEGRADADO (emitido por un modelo de reserva, no el principal) NUNCA puede quedar en Verified sin evidencia
   primaria (pasa a Cannot be assessed) y su confianza máxima es Medium. Se puede repetir con --rerun-degraded.
3. Se avisa si el archivo de datos solo transcribe una tabla del paper.
"""
from __future__ import annotations

from .schemas import ClaimResult, Level, Verdict

_N = {
    "en": {
        "cap": "Confidence capped at Medium: the support for this claim consists only of author statements (no table, data file or genuine re-computation)",
        "transcription": "the supporting data file only transcribes numbers printed in the paper, so it is not independent of the paper's own tables",
        "degraded_cap": "Degraded result (produced by a fallback model, not the preferred one): confidence capped at Medium; re-run with --rerun-degraded when the preferred model is available",
        "inference": "Downgraded from Contradicted: the discrepancy rests only on inference (an internal tension of the paper), with no quote that directly and explicitly states the opposite; it is raised as a reporting problem and a question for the authors",
        "extraction": "Downgraded from Contradicted: the claim's own wording could not be located in the paper (possible extraction error), so a contradiction cannot be asserted",
        "degraded_down": "Downgraded from Verified: this verdict comes from a fallback model and has no primary evidence (table, data file or reproduced result); re-run with --rerun-degraded when the preferred model is available",
    },
    "es": {
        "cap": "Confianza limitada a Medium: el apoyo a esta afirmación son solo declaraciones de los autores (sin tabla, archivo de datos ni resultado reproducido)",
        "transcription": "el archivo de datos de apoyo solo transcribe números impresos en el paper, por lo que no es independiente de las tablas del propio paper",
        "degraded_cap": "Resultado degradado (lo produjo un modelo de reserva, no el preferido): confianza limitada a Medium; repetir con --rerun-degraded cuando el modelo preferido esté disponible",
        "inference": "Degradado desde Contradicted: la discrepancia se basa solo en inferencia (una tensión interna del paper), sin una cita que diga lo contrario de forma directa y explícita; queda como deficiencia y como pregunta a los autores",
        "extraction": "Degradado desde Contradicted: la redacción de la afirmación no se pudo ubicar en el paper (posible error de extracción), así que no se puede afirmar una contradicción",
        "degraded_down": "Degradado desde Verified: este veredicto viene de un modelo de reserva y no tiene evidencia primaria (tabla, archivo de datos o resultado reproducido); repetir con --rerun-degraded cuando el modelo preferido esté disponible",
    },
}


def downgrade_inference(claim: ClaimResult, lang: str) -> ClaimResult:
    """Contradicted que depende solo de inferencia (sin cita opuesta directa y explícita) -> Cannot be assessed."""
    if claim.verdict != Verdict.CONTRADICTED or claim.conflict != "inference":
        return claim
    T = _N.get(lang, _N["en"])
    evidence = [e.model_copy(update={"role": "qualifies"}) if e.role == "contradicts" else e for e in claim.evidence]
    # quita la nota anterior (tope de confianza a Medium), que ya no describe el veredicto
    reasoning = claim.reasoning.split(" [Note: this contradiction")[0].split(" [Nota: esta contradicción")[0]
    notes = [n for n in claim.notes if not n.startswith(("Confidence capped at Medium: the contradiction", "Confianza limitada a Medium: la contradicción"))]
    return claim.model_copy(update={"verdict": Verdict.CANNOT_ASSESS, "confidence": Level.LOW, "evidence": evidence,
                                    "reasoning": reasoning, "notes": notes + [T["inference"]]})


def enforce_primary_rule(claim: ClaimResult, lang: str) -> ClaimResult:
    claim = downgrade_inference(claim, lang)
    T = _N.get(lang, _N["en"])
    notes = list(claim.notes)
    conf, verdict = claim.confidence, claim.verdict
    capped = claim.capped_from

    def note(msg: str) -> None:
        if msg not in notes:
            notes.append(msg)

    prim = [e for e in claim.evidence if e.role in ("supports", "qualifies") and e.evidence_type == "primary_evidence"]
    # un recálculo real (no solo coherencia) que coincide con lo reportado cuenta como evidencia primaria
    has_primary = bool(prim) or claim.recomputed

    if verdict == Verdict.CONTRADICTED and claim.stated_at is None:   # el texto de la afirmación no está respaldado por el paper
        verdict, conf = Verdict.CANNOT_ASSESS, Level.LOW
        note(T["extraction"])

    if claim.degraded:
        if verdict == Verdict.VERIFIED and not has_primary:
            verdict, conf = Verdict.CANNOT_ASSESS, Level.LOW
            note(T["degraded_down"])
        elif conf == Level.HIGH:
            conf = Level.MEDIUM
            note(T["degraded_cap"])

    if verdict == Verdict.VERIFIED:      # tope Medium si solo hay texto de los autores (cuantitativa o cualitativa)
        if not has_primary:
            if conf == Level.HIGH:
                capped = Level.HIGH
                conf = Level.MEDIUM
            note(T["cap"])
        else:
            if capped is not None and not claim.degraded and conf == Level.MEDIUM:   # el tope ya no aplica: se restaura
                conf, capped = capped, None
                notes = [n for n in notes if n != T["cap"]]
        if has_primary and prim and all(e.transcription for e in prim) and not claim.recomputed:
            note(T["transcription"])
    return claim.model_copy(update={"confidence": conf, "verdict": verdict, "notes": notes, "capped_from": capped})
