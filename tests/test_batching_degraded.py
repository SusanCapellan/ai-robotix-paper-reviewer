"""Lotes de verificación, reparación agrupada, regla de degradado y --rerun-degraded. SIN llamadas a la API (LLM simulado).
Ejecutar: python tests/test_batching_degraded.py"""
import asyncio
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from reviewer.response_store import DiskCache  # noqa: E402
from reviewer.config import Settings  # noqa: E402
from reviewer.llm import LLM, Generated, LLMError  # noqa: E402
from reviewer.metrics import Metrics  # noqa: E402
from reviewer.schemas import (ClaimResult, Level, LlmBatchVerdicts, LlmCitation, LlmClaimVerdict,  # noqa: E402
                              LlmRepair, LlmRepairItem, Verdict)
from reviewer.sources import PaperBundle, Source, Unit  # noqa: E402
from reviewer.verify import verify_claims  # noqa: E402


def bundle():
    paper = Source("paper.pdf", "paper", [
        Unit("p1.b1", "The hazard ratio was 1.52 in the exposed group of this cohort study.", page=1),
        Unit("p2.b1", "Model 1  0.534  0.581  0.01  0.62  0.71  0.90", page=2),      # fila de tabla => evidencia primaria
    ])
    paper.finalize()
    return PaperBundle("t", ".", [paper], [])


def cite(unit, quote, role="supports"):
    return LlmCitation(source_id="paper.pdf", unit_id=unit, quote=quote, role=role)


class FakeLLM:
    """Responde según el esquema pedido y cuenta las llamadas por etapa."""
    def __init__(self, degraded=False, omit=None, bad_quote_claims=()):
        self.calls = []
        self.degraded, self.omit, self.bad = degraded, omit, set(bad_quote_claims)

    async def generate(self, **kw):
        return (await self.generate_ex(**kw)).value

    async def generate_ex(self, *, stage, schema, prompt, **kw):
        self.calls.append(stage)
        if schema is LlmBatchVerdicts:
            nums = [int(x) for x in __import__("re").findall(r"CLAIM #(\d+):", prompt)]
            out = []
            for n in nums:
                if n == self.omit and self.calls.count("verify_claim") == 1:
                    continue
                if n in self.bad:
                    ev = [cite("p1.b1", "The hazard ratio was 1.52 in the exposed cohort of this study.")]   # mal copiada
                elif n % 2:
                    ev = [cite("p1.b1", "The hazard ratio was 1.52 in the exposed group")]                  # narrativa
                else:
                    ev = [cite("p2.b1", "Model 1  0.534  0.581  0.01  0.62  0.71  0.90")]                  # tabla
                out.append(LlmClaimVerdict(claim_number=n, verdict=Verdict.VERIFIED, reasoning="r", evidence=ev, confidence=Level.HIGH))
            return Generated(LlmBatchVerdicts(verdicts=out), "primary-model" if not self.degraded else "fallback-model", self.degraded)
        if schema is LlmRepair:
            items = [LlmRepairItem(index=int(i), unit_id="p1.b1", quote="The hazard ratio was 1.52 in the exposed group")
                     for i in __import__("re").findall(r"--- CITATION (\d+)", prompt)]
            return Generated(LlmRepair(citations=items), "flash", False)
        raise AssertionError(schema)


def claims(n):
    return [ClaimResult(number=i, text=f"claim {i}", kind="quantitative") for i in range(1, n + 1)]


def run(coro):
    return asyncio.run(coro)


def test_batches_reduce_calls():
    st, m = Settings(verify_batch_size=4), Metrics("t")
    llm = FakeLLM()
    out = run(verify_claims(llm, st, bundle(), "ctx", claims(10), "en", m))
    assert llm.calls.count("verify_claim") == 3, llm.calls          # 10 afirmaciones / 4 por lote = 3 llamadas (antes: 10)
    assert len(out) == 10 and all(c.verdict == Verdict.VERIFIED for c in out)
    # numérica con SOLO declaración de autores => confianza máx. Medium; con tabla => High
    assert out[0].confidence == Level.MEDIUM and out[1].confidence == Level.HIGH


def test_missing_claim_is_retried_once_in_one_batch():
    st, m = Settings(verify_batch_size=4), Metrics("t")
    llm = FakeLLM(omit=2)
    out = run(verify_claims(llm, st, bundle(), "ctx", claims(8), "en", m))
    assert llm.calls.count("verify_claim") == 3                      # 2 lotes + 1 reintento solo para la que faltó
    assert all(c.verdict == Verdict.VERIFIED for c in out)


def test_single_repair_call_for_all_claims():
    st, m = Settings(verify_batch_size=4), Metrics("t")
    llm = FakeLLM(bad_quote_claims=(1, 3, 5))
    out = run(verify_claims(llm, st, bundle(), "ctx", claims(6), "en", m))
    assert llm.calls.count("repair_citations") == 1, llm.calls       # una sola llamada de reparación para las 3 citas malas
    assert m.counters.get("citations_repaired") == 3
    assert all(c.verdict == Verdict.VERIFIED for c in out)


def test_degraded_never_verified_without_primary_evidence():
    st, m = Settings(verify_batch_size=4), Metrics("t")
    out = run(verify_claims(FakeLLM(degraded=True), st, bundle(), "ctx", claims(4), "en", m))
    by = {c.number: c for c in out}
    assert all(c.degraded and c.model_used == "fallback-model" for c in out)
    for n in (1, 3):    # solo declaración de autores => ya no es Verified
        assert by[n].verdict == Verdict.CANNOT_ASSESS and by[n].confidence == Level.LOW, by[n]
    for n in (2, 4):    # con tabla (evidencia primaria) sigue Verified pero con confianza máx. Medium
        assert by[n].verdict == Verdict.VERIFIED and by[n].confidence == Level.MEDIUM, by[n]
        assert any("Degraded" in x for x in by[n].notes)


def test_rerun_degraded_cache_semantics():
    os.environ.pop("GEMINI_API_KEY", None)
    tmp = tempfile.mkdtemp()
    from reviewer.config import ModelSpec
    from pydantic import BaseModel

    class Out(BaseModel):
        x: int

    spec = ModelSpec("primary,fallback", 1.0, 1.0)
    key = DiskCache.make_key(model="fallback", system="s", prompt="p", schema=Out.model_json_schema(), temperature=0.0, thinking=None, v=3)
    DiskCache(tmp).put(key, {"text": '{"x": 7}', "usage": {"input": 1, "output": 1, "thinking": 0}})
    kw = dict(stage="t", spec=spec, system="s", prompt="p", schema=Out, metrics=Metrics("t"))
    # normal: reutiliza el resultado de reserva (marcado degradado), sin llamar a la API
    g = run(LLM(Settings(cache_dir=tmp)).generate_ex(**kw))
    assert g.value.x == 7 and g.degraded and g.model == "fallback"
    # --rerun-degraded: NO lo reutiliza; intenta llamar al modelo principal (aquí falla por no haber clave => prueba que no usó la caché)
    try:
        run(LLM(Settings(cache_dir=tmp, rerun_degraded=True)).generate_ex(**kw))
        raise AssertionError("should not reuse the degraded cache entry")
    except LLMError as e:
        assert "GEMINI_API_KEY" in str(e)
    # un resultado del modelo principal en caché SÍ se reutiliza con --rerun-degraded
    key2 = DiskCache.make_key(model="primary", system="s", prompt="p", schema=Out.model_json_schema(), temperature=0.0, thinking=None, v=3)
    DiskCache(tmp).put(key2, {"text": '{"x": 9}', "usage": {"input": 1, "output": 1, "thinking": 0}})
    g = run(LLM(Settings(cache_dir=tmp, rerun_degraded=True)).generate_ex(**kw))
    assert g.value.x == 9 and not g.degraded


if __name__ == "__main__":
    for f in (test_batches_reduce_calls, test_missing_claim_is_retried_once_in_one_batch, test_single_repair_call_for_all_claims,
              test_degraded_never_verified_without_primary_evidence, test_rerun_degraded_cache_semantics):
        f()
    print("OK: lotes / degradado / rerun-degraded")
