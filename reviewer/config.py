"""Configuración central: modelos, precios, límites. Todo se puede cambiar por variable de entorno.

No hay ninguna clave aquí: GEMINI_API_KEY se lee del entorno (.env con python-dotenv).
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field

PROVIDER = "Google Gemini API (google-genai)"


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


@dataclass(frozen=True)
class ModelSpec:
    name: str
    usd_per_m_input: float   # USD por millón de tokens de entrada (estimación)
    usd_per_m_output: float  # USD por millón de tokens de salida (incluye "thinking")


# Precios de lista aproximados; solo sirven para ESTIMAR el costo (se pueden ajustar por env).
def _price(env: str, default: float) -> float:
    try:
        return float(os.environ.get(env, default))
    except ValueError:
        return default


def flash_model() -> ModelSpec:
    return ModelSpec(
        os.environ.get("REVIEW_FLASH_MODEL", "gemini-3.5-flash-lite,gemini-3.1-flash-lite,gemini-2.5-flash"),
        _price("REVIEW_FLASH_IN_USD", 0.30),
        _price("REVIEW_FLASH_OUT_USD", 2.50),
    )


def strong_model() -> ModelSpec:
    return ModelSpec(
        os.environ.get("REVIEW_STRONG_MODEL", "gemini-3.5-flash,gemini-3.6-flash,gemini-3.5-flash-lite,gemini-3.1-flash-lite,gemini-2.5-pro"),
        _price("REVIEW_STRONG_IN_USD", 1.25),
        _price("REVIEW_STRONG_OUT_USD", 10.0),
    )


@dataclass
class Settings:
    cache_dir: str = "cache"
    use_cache: bool = True
    seed: int = field(default_factory=lambda: _env_int("REVIEW_SEED", 20261209))     # semilla fija en todas las llamadas (temperatura 0)
    seed_explicit: bool = field(default_factory=lambda: "REVIEW_SEED" in os.environ)   # solo entra en la clave de caché si se fija a propósito
    max_concurrency: int = field(default_factory=lambda: _env_int("REVIEW_MAX_CONCURRENCY", 6))
    max_paper_concurrency: int = field(default_factory=lambda: _env_int("REVIEW_MAX_PAPERS", 2))
    # Presupuestos de "thinking" por etapa (tokens). None = valor por defecto del modelo.
    thinking_extract: int = field(default_factory=lambda: _env_int("REVIEW_THINK_EXTRACT", 1024))
    thinking_verify: int = field(default_factory=lambda: _env_int("REVIEW_THINK_VERIFY", 6000))
    thinking_assess: int = field(default_factory=lambda: _env_int("REVIEW_THINK_ASSESS", 8000))
    # Límite de contexto enviado al modelo (caracteres; ~4 caracteres por token).
    max_context_chars: int = field(default_factory=lambda: _env_int("REVIEW_MAX_CONTEXT_CHARS", 1_400_000))
    # Límites de datos que se incluyen como fuentes citables (líneas).
    max_data_lines: int = 400
    max_data_file_bytes: int = 5_000_000
    max_claims: int = 15
    min_quote_chars_text: int = 15
    min_quote_chars_data: int = 6
    llm_max_retries: int = 8
    minor_dev_rel: float = field(default_factory=lambda: _price("REVIEW_MINOR_DEV_REL", 0.02))   # desviación menor: diferencia relativa máxima
    minor_dev_pp: float = field(default_factory=lambda: _price("REVIEW_MINOR_DEV_PP", 1.0))     # ... o puntos porcentuales si lo reportado es un %
    max_cost_usd: float = field(default_factory=lambda: _price("REVIEW_MAX_COST_USD", 0.0))   # 0 = sin tope; tope duro por paper
    # precio de los tokens de entrada servidos por la caché implícita del proveedor, como fracción del precio normal (estimación)
    provider_cache_price_factor: float = field(default_factory=lambda: _price("REVIEW_PROVIDER_CACHE_FACTOR", 0.25))
    summary_max_words: int = 150
    repair_enabled: bool = True
    rerun_degraded: bool = False      # --rerun-degraded: ignorar resultados cacheados hechos con modelos de reserva
    verify_batch_size: int = field(default_factory=lambda: _env_int("REVIEW_VERIFY_BATCH", 4))
    max_stat_checks: int = 12
    # --- reproducción de análisis ---
    repro_enabled: bool = True
    max_repro_analyses: int = 8
    max_repro_calls: int = field(default_factory=lambda: _env_int("REVIEW_REPRO_MAX_CALLS", 14))
    max_repro_tokens: int = field(default_factory=lambda: _env_int("REVIEW_REPRO_MAX_TOKENS", 400_000))
    repro_timeout_s: int = field(default_factory=lambda: _env_int("REVIEW_REPRO_TIMEOUT", 90))
    repro_memory_mb: int = field(default_factory=lambda: _env_int("REVIEW_REPRO_MEM_MB", 2048))
    repro_max_copy_mb: int = 300
    thinking_repro: int = field(default_factory=lambda: _env_int("REVIEW_THINK_REPRO", 6000))
