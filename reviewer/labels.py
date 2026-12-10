"""ÚNICO lugar donde se definen las etiquetas visibles de veredictos y recomendaciones.

El modelo y el código usan códigos internos estables (p. ej. "verified"); aquí se traducen a
la etiqueta que se muestra en el dossier. Para cambiar las etiquetas (p. ej. a los términos
exactos de la rúbrica original) basta con editar estos diccionarios.
"""
from __future__ import annotations

# --- Veredictos por afirmación -------------------------------------------------------------
VERDICT_LABELS = {
    "verified": "Verified",
    "contradicted": "Contradicted",
    "cannot_assess": "Cannot be assessed",
}

# --- Recomendación final -------------------------------------------------------------------
RECOMMENDATION_LABELS = {
    "accept": "Accept",
    "minor_revision": "Minor revision",
    "major_revision": "Major revision",
    "reject": "Reject",
}

# --- Nivel de confianza (texto libre del dossier; sí se traduce por idioma) -----------------
CONFIDENCE_LABELS = {
    "en": {"high": "High", "medium": "Medium", "low": "Low"},
    "es": {"high": "Alta", "medium": "Media", "low": "Baja"},
}

# --- Estado de la validación de una cita ---------------------------------------------------
CITATION_STATUS_LABELS = {
    "en": {
        "exact": "literal match at cited location",
        "relocated": "literal match; location corrected by code",
        "invalid": "NOT FOUND - citation discarded",
    },
    "es": {
        "exact": "coincidencia literal en la ubicación citada",
        "relocated": "coincidencia literal; ubicación corregida por código",
        "invalid": "NO ENCONTRADA - cita descartada",
    },
}


def verdict_label(code: str) -> str:
    return VERDICT_LABELS.get(code, code)


def recommendation_label(code: str) -> str:
    return RECOMMENDATION_LABELS.get(code, code)
