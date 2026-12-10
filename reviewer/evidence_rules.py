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
        "inference": "Confidence capped at Medium: the contradiction is an inference or an internal tension of the paper, not an explicit opposite number or statement",
        "extraction": "Downgraded from Contradicted: the claim's own wording could not be located in the paper (possible extraction error), so a contradiction cannot be asserted",
        "degraded_down": "Downgraded from Verified: this verdict comes from a fallback model and has no primary evidence (table, data file or reproduced result); re-run with --rerun-degraded when the preferred model is available",
    },
    "es": {
        "cap": "Confianza limitada a Medium: el apoyo a esta afirmación son solo declaraciones de los autores (sin tabla, archivo de datos ni resultado reproducido)",
        "transcription": "el archivo de datos de apoyo solo transcribe números impresos en el paper, por lo que no es independiente de las tablas del propio paper",
        "degraded_cap": "Resultado degradado (lo produjo un modelo de reserva, no el preferido): confianza limitada a Medium; repetir con --rerun-degraded cuando el modelo preferido esté disponible",
        "inference": "Confianza limitada a Medium: la contradicción es una inferencia o una tensión interna del paper, no un número o enunciado opuesto explícito",
        "extraction": "Degradado desde Contradicted: la redacción de la afirmación no se pudo ubicar en el paper (posible error de extracción), así que no se puede afirmar una contradicción",
        "degraded_down": "Degradado desde Verified: este veredicto viene de un modelo de reserva y no tiene evidencia primaria (tabla, archivo de datos o resultado reproducido); repetir con --rerun-degraded cuando el modelo preferido esté disponible",
    },
}


def enforce_primary_rule(claim: ClaimResult, lang: str) -> ClaimResult:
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

    reasoning = claim.reasoning
    if verdict == Verdict.CONTRADICTED and claim.conflict == "inference" and conf == Level.HIGH:
        conf = Level.MEDIUM
        note(T["inference"])
        reasoning = (reasoning + " " if reasoning else "") + ("[Note: this contradiction is an inference / internal tension, not an explicit opposite statement, so confidence is Medium.]"
                                                              if lang == "en" else "[Nota: esta contradicción es una inferencia o tensión interna, no un enunciado opuesto explícito, por eso la confianza es Medium.]")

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
    return claim.model_copy(update={"confidence": conf, "verdict": verdict, "notes": notes, "capped_from": capped, "reasoning": reasoning})
