"""Cliente del modelo (Gemini). Única puerta de salida hacia la API.

Garantías de cumplimiento:
  * NUNCA se pasan `tools` (ni Google Search ni grounding): la llamada solo recibe texto del paper.
  * La clave viene de GEMINI_API_KEY (entorno / .env); jamás se escribe en código ni logs.
  * Salida siempre con esquema pydantic; respuestas cacheadas en disco.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from dataclasses import dataclass
from typing import TypeVar

from pydantic import BaseModel, ValidationError

from .response_store import DiskCache
from .config import ModelSpec, Settings
from .metrics import CallRecord, Metrics

log = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)


class LLMError(RuntimeError):
    pass


def _cost(spec: ModelSpec, tin: int, tout: int) -> float:
    return tin / 1e6 * spec.usd_per_m_input + tout / 1e6 * spec.usd_per_m_output


def _is_unavailable(msg: str) -> bool:
    if "429" in msg and ("PerDay" in msg or "per day" in msg.lower()):
        return True   # cuota DIARIA agotada para este modelo: esperar no sirve, se usa el siguiente de la cadena
    return "404" in msg and ("NOT_FOUND" in msg or "no longer available" in msg or "not found" in msg.lower())


@dataclass
class Generated:
    """Respuesta del modelo + con qué modelo se obtuvo. degraded=True si NO fue el modelo principal de la cadena."""
    value: object
    model: str
    degraded: bool


class LLM:
    def __init__(self, settings: Settings):
        self._dead: set[str] = set()   # modelos que esta clave no puede usar (404)
        self.st = settings
        self.cache = DiskCache(settings.cache_dir, settings.use_cache)
        self._sem = asyncio.Semaphore(settings.max_concurrency)
        self._client = None

    def _get_client(self):
        if self._client is None:
            key = os.environ.get("GEMINI_API_KEY")
            if not key:
                raise LLMError("GEMINI_API_KEY is not set (put it in a .env file or the environment).")
            from google import genai

            self._client = genai.Client(api_key=key)
        return self._client

    async def generate(self, **kw):
        """Atajo: solo el objeto parseado (sin saber qué modelo respondió)."""
        return (await self.generate_ex(**kw)).value

    async def generate_ex(
        self,
        *,
        stage: str,
        spec: ModelSpec,
        system: str,
        prompt: str,
        schema: type[T],
        metrics: Metrics,
        thinking_budget: int | None = None,
        temperature: float = 0.0,
    ) -> Generated:
        candidates = [m.strip() for m in spec.name.split(",") if m.strip()]

        def key_for(model: str) -> str:
            return DiskCache.make_key(model=model, system=system, prompt=prompt, schema=schema.model_json_schema(),
                                      temperature=temperature, thinking=thinking_budget, v=3,
                                      **({"seed": self.st.seed} if self.st.seed_explicit else {}))

        primary = candidates[0]
        for n_cand, cand in enumerate(candidates):   # el modelo principal tiene prioridad sobre las reservas
            if n_cand > 0 and self.st.rerun_degraded:
                break                                # --rerun-degraded: no se reutilizan resultados de modelos de reserva
            hit = self.cache.get(key_for(cand))
            if hit is None:
                continue
            try:
                parsed = schema.model_validate_json(hit["text"])
            except ValidationError:
                log.warning("[%s] cache entry no longer matches the schema; ignoring it", stage)
                continue
            u = hit.get("usage", {})
            cspec = ModelSpec(cand, spec.usd_per_m_input, spec.usd_per_m_output)
            metrics.add_call(CallRecord(
                stage=stage, model=cand, served_model=str(hit.get("served_model", "")), input_tokens=u.get("input", 0), output_tokens=u.get("output", 0),
                thinking_tokens=u.get("thinking", 0), seconds=0.0, cached=True, cost_usd=0.0,
                cost_if_uncached_usd=_cost(cspec, u.get("input", 0), u.get("output", 0)),
            ))
            log.info("[%s] cache hit (%s)", stage, cand)
            return Generated(parsed, cand, cand != primary)

        if self.st.max_cost_usd and metrics.totals()["cost_usd"] >= self.st.max_cost_usd:
            raise LLMError(f"cost cap reached (${metrics.totals()['cost_usd']:.2f} >= ${self.st.max_cost_usd:.2f}); no more API calls for this paper")
        from google.genai import types

        use_thinking = thinking_budget is not None
        last_err: Exception | None = None
        live = [m for m in candidates if m not in self._dead] or candidates
        active = live[0]
        spec = ModelSpec(active, spec.usd_per_m_input, spec.usd_per_m_output)
        for attempt in range(1, self.st.llm_max_retries + 1):
            cfg = types.GenerateContentConfig(
                system_instruction=system,
                temperature=temperature,
                seed=self.st.seed,
                response_mime_type="application/json",
                response_schema=schema,
                # sin `tools`: prohibido búsqueda web / grounding
                **({"thinking_config": types.ThinkingConfig(thinking_budget=thinking_budget)} if use_thinking else {}),
            )
            t0 = time.perf_counter()
            try:
                async with self._sem:
                    resp = await self._get_client().aio.models.generate_content(
                        model=spec.name, contents=prompt, config=cfg
                    )
                secs = time.perf_counter() - t0
                text = resp.text
                if not text:
                    raise LLMError(f"empty response (finish reason may be safety/length): {resp.candidates and resp.candidates[0].finish_reason}")
                parsed = schema.model_validate_json(text)   # puede lanzar ValidationError -> reintento
                um = resp.usage_metadata
                tin = int(getattr(um, "prompt_token_count", 0) or 0)
                think = int(getattr(um, "thoughts_token_count", 0) or 0)
                tout = int(getattr(um, "candidates_token_count", 0) or 0) + think
                served = str(getattr(resp, "model_version", "") or "")
                cached_in = int(getattr(um, "cached_content_token_count", 0) or 0)
                cost = _cost(spec, tin - cached_in, tout) + _cost(spec, cached_in, 0) * self.st.provider_cache_price_factor
                self.cache.put(key_for(active), {"text": text, "usage": {"input": tin, "output": tout, "thinking": think},
                                     "model": spec.name, "served_model": served, "stage": stage})
                metrics.add_call(CallRecord(stage=stage, model=spec.name, served_model=served, input_tokens=tin, output_tokens=tout,
                                            thinking_tokens=think, cached_input_tokens=cached_in, seconds=secs, cached=False, cost_usd=cost,
                                            cost_if_uncached_usd=cost, attempts=attempt))
                log.info("[%s] %s ok in %.1fs (in=%d out=%d think=%d ~$%.4f)", stage, spec.name, secs, tin, tout, think, cost)
                return Generated(parsed, spec.name, spec.name != primary)
            except ValidationError as e:
                last_err = e
                log.warning("[%s] invalid JSON for schema (attempt %d): %s", stage, attempt, str(e)[:200])
            except Exception as e:  # noqa: BLE001  (errores de red / cuota / servidor)
                last_err = e
                msg = str(e)
                if _is_unavailable(msg):
                    self._dead.add(active)
                    nxt = [m for m in candidates if m not in self._dead]
                    if nxt:
                        log.warning("[%s] model %s unavailable for this key; falling back to %s", stage, active, nxt[0])
                        active = nxt[0]
                        spec = ModelSpec(active, spec.usd_per_m_input, spec.usd_per_m_output)
                        continue
                    break
                if "thinking" in msg.lower() and use_thinking:
                    log.warning("[%s] model rejected thinking config; retrying without it", stage)
                    use_thinking = False
                    continue
                retryable = any(t in msg for t in ("429", "500", "502", "503", "504", "UNAVAILABLE", "RESOURCE_EXHAUSTED",
                                                   "DEADLINE", "timed out", "Timeout", "ConnectError", "empty response"))
                log.warning("[%s] call failed (attempt %d): %s", stage, attempt, msg[:200])
                if ("503" in msg or "UNAVAILABLE" in msg) and attempt % 2 == 0 and len(candidates) > 1:
                    pool = [m for m in candidates if m not in self._dead]
                    if len(pool) > 1:   # sobrecarga persistente: rota al siguiente modelo de la cadena
                        active = pool[(pool.index(active) + 1) % len(pool)] if active in pool else pool[0]
                        spec = ModelSpec(active, spec.usd_per_m_input, spec.usd_per_m_output)
                        log.warning("[%s] switching to %s because of overload", stage, active)
                if not retryable:
                    break
            quota = last_err is not None and "429" in str(last_err)
            await asyncio.sleep(min(2 ** attempt, 30) if not quota else min(15 * attempt, 75))
        raise LLMError(f"[{stage}] model call failed after retries: {type(last_err).__name__}: {str(last_err)[:300]}")
