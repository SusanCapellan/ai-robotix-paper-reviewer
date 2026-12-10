"""Medición de tiempo, tokens y costo estimado por paper y por etapa."""
from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field


@dataclass
class CallRecord:
    stage: str
    model: str                  # modelo PEDIDO
    served_model: str = ""      # model_version que devuelve el proveedor (puede diferir del pedido)
    input_tokens: int = 0
    output_tokens: int = 0      # incluye tokens de "thinking"
    thinking_tokens: int = 0
    cached_input_tokens: int = 0   # tokens de entrada servidos por la caché implícita del proveedor (prefijo repetido)
    seconds: float = 0.0
    cached: bool = False        # True = respuesta servida desde cache/ (sin costo ni espera)
    cost_usd: float = 0.0       # costo real de esta ejecución (0 si vino de caché)
    cost_if_uncached_usd: float = 0.0
    attempts: int = 1


@dataclass
class Metrics:
    paper_id: str
    calls: list[CallRecord] = field(default_factory=list)
    stage_seconds: dict[str, float] = field(default_factory=dict)
    wall_seconds: float = 0.0
    counters: dict[str, int] = field(default_factory=dict)
    notes: dict = field(default_factory=dict)      # decisiones automáticas que conviene dejar por escrito (p. ej. ajustes de recomendación)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def add_call(self, rec: CallRecord) -> None:
        with self._lock:
            self.calls.append(rec)

    def count(self, name: str, n: int = 1) -> None:
        with self._lock:
            self.counters[name] = self.counters.get(name, 0) + n

    @contextmanager
    def stage(self, name: str):
        t0 = time.perf_counter()
        try:
            yield
        finally:
            with self._lock:
                self.stage_seconds[name] = self.stage_seconds.get(name, 0.0) + time.perf_counter() - t0

    def totals(self) -> dict:
        live = [c for c in self.calls if not c.cached]
        return {
            "model_calls": len(self.calls),
            "cache_hits": sum(1 for c in self.calls if c.cached),
            "input_tokens": sum(c.input_tokens for c in live),
            "provider_cached_input_tokens": sum(c.cached_input_tokens for c in live),
            "output_tokens": sum(c.output_tokens for c in live),
            "cost_usd": round(sum(c.cost_usd for c in live), 4),
            "cost_if_uncached_usd": round(sum(c.cost_if_uncached_usd for c in self.calls), 4),
            "tokens_if_uncached": sum(c.input_tokens + c.output_tokens for c in self.calls),
            "wall_seconds": round(self.wall_seconds, 2),
        }

    def per_stage(self) -> dict[str, dict]:
        out: dict[str, dict] = {}
        for c in self.calls:
            s = out.setdefault(c.stage, {"calls": 0, "cache_hits": 0, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0})
            s["calls"] += 1
            s["cache_hits"] += int(c.cached)
            if not c.cached:
                s["input_tokens"] += c.input_tokens
                s["output_tokens"] += c.output_tokens
                s["cost_usd"] = round(s["cost_usd"] + c.cost_usd, 4)
        for name, secs in self.stage_seconds.items():
            out.setdefault(name, {"calls": 0})["seconds"] = round(secs, 2)
        return out

    def to_dict(self) -> dict:
        return {
            "paper_id": self.paper_id,
            "totals": self.totals(),
            "citations": dict(self.counters),
            "notes": self.notes,
            "models": {
                "requested": sorted({c.model for c in self.calls}),
                "served": sorted({c.served_model for c in self.calls if c.served_model}),
                "by_stage": {st: {"requested": sorted({c.model for c in self.calls if c.stage == st}),
                                  "served": sorted({c.served_model for c in self.calls if c.stage == st and c.served_model})}
                             for st in sorted({c.stage for c in self.calls})},
            },
            "per_stage": self.per_stage(),
            "calls": [asdict(c) for c in self.calls],
        }
