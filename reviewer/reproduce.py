"""Etapa 3: reproducción de análisis con los datos del paper.

Flujo (todo general, nada específico de un paper):
  1. PLAN  (modelo fuerte): decide qué números reportados se pueden rehacer con los archivos entregados,
     escribe el código y lista lo que NO es reproducible con el motivo concreto.
  2. RUN   (sandbox.py): ejecuta cada script en subprocess aislado. Si falla: UN solo reintento con el error
     corregido por el modelo.
  3. COMPARE (compare.py): comparación numérica por código, con tolerancia de redondeo.
  4. REVIEW (modelo fuerte): si no coincide, una revisión independiente del código decide si es correcto.
     Solo con código correcto la afirmación pasa a Contradicted; si es dudoso, Cannot be assessed.
  5. Cada resultado cita el archivo y la línea de datos realmente usados (texto leído del archivo por código).
Control de costo: máximo de llamadas y de tokens por paper (Settings.max_repro_calls / max_repro_tokens).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re

from . import prompts
from .citations import normalize, validate_citation
from .compare import _NUM, compare
from .config import Settings, strong_model
from .llm import LLM, LLMError
from .metrics import Metrics
from .sandbox import SandboxResult, run_python
from .stats_checks import run_relation
from .schemas import (
    CheckedCitation, ClaimResult, Level, LlmAnalysis, LlmCodeReviewBatch, LlmFixedCode, LlmRelation, LlmRelationReview, LlmReproPlan,
    ReproductionItem, Verdict,
)
from .evidence_rules import enforce_primary_rule
from .sources import PaperBundle, _read_text, render_for_model
from .citations import dedupe_citations
from .stats_checks import RECOMPUTE_KINDS

log = logging.getLogger(__name__)

_TXT = {
    "en": {"match": "Re-analysis reproduced", "mismatch": "Re-analysis did NOT reproduce", "obt": "obtained", "rep": "reported",
           "partial": "re-analysis reproduced part of this claim", "doubt": "re-analysis disagreed but the code could not be confirmed as correct, so the verdict was not changed",
           "conflict": "re-analysis reproduced the reported numbers; the contradiction comes from other evidence",
           "minor": "Minor deviation (beyond rounding but within tolerance; does not change the conclusion)", "approx": "Approximate recomputation (ignores clustering/adjustment; not counted as reproduced)", "cons": "Consistency check (not a re-analysis)", "recomp": "Recomputed from data (informational; the reported value is adjusted, so it does not decide the verdict)",
           "lookup": "support rests on values read directly from a data file (consistency with the paper), not on recomputing the analysis"},
    "es": {"match": "El re-análisis reprodujo", "mismatch": "El re-análisis NO reprodujo", "obt": "obtenido", "rep": "reportado",
           "partial": "el re-análisis reprodujo solo una parte de esta afirmación", "doubt": "el re-análisis discrepó pero no se pudo confirmar que el código sea correcto; el veredicto no cambió",
           "conflict": "el re-análisis reprodujo los números reportados; la contradicción proviene de otra evidencia",
           "minor": "Desviación menor (fuera del redondeo pero dentro de la tolerancia; no cambia la conclusión)", "approx": "Recálculo aproximado (ignora clustering/ajustes; no cuenta como reproducido)", "cons": "Comprobación de coherencia (no es un re-análisis)", "recomp": "Recalculado desde los datos (informativo; el valor reportado es ajustado, así que no decide el veredicto)",
           "lookup": "el apoyo se basa en valores leídos directamente de un archivo de datos (consistencia con el paper), no en recalcular el análisis"},
}


# ------------------------------------------------------------------ presupuesto ---------------
def _budget_ok(st: Settings, metrics: Metrics) -> tuple[bool, str]:
    calls = [c for c in metrics.calls if c.stage.startswith("repro")]
    tokens = sum(c.input_tokens + c.output_tokens for c in calls)
    if len(calls) >= st.max_repro_calls:
        return False, f"reproduction call limit reached ({st.max_repro_calls})"
    if tokens >= st.max_repro_tokens:
        return False, f"reproduction token budget reached ({st.max_repro_tokens:,})"
    return True, ""


# ------------------------------------------------------------------ utilidades ----------------
def _data_digest(bundle: PaperBundle) -> str:
    return "\n".join(f"- {f.path} ({f.size_bytes:,} bytes): {f.summary}" for f in bundle.data_files) or "(none)"


def _safe_rel(bundle: PaperBundle, rel: str) -> str | None:
    rel = rel.replace("\\", "/").strip().lstrip("./") if rel else ""
    if not rel or rel.startswith("/") or ".." in rel.split("/") or ":" in rel:
        return None
    full = os.path.join(bundle.root, *rel.split("/"))
    return rel if os.path.isfile(full) else None


def _cell_citations(bundle: PaperBundle, cells: list, allowed: set[str], role: str, cap: int = 5) -> list[CheckedCitation]:
    out: list[CheckedCitation] = []
    for c in cells or []:
        if not isinstance(c, dict):
            continue
        rel = _safe_rel(bundle, str(c.get("file", "")))
        if not rel or rel not in allowed:
            continue
        if rel.lower().endswith((".xlsx", ".xlsm")):
            cite = _excel_cell(bundle, rel, str(c.get("sheet", "")), str(c.get("cell", "")), role)
            if cite:
                out.append(cite)
            if len(out) >= cap:
                break
            continue
        try:
            line = int(c.get("line"))
        except (TypeError, ValueError):
            continue
        lines = _read_text(os.path.join(bundle.root, *rel.split("/"))).splitlines()
        if not 1 <= line <= len(lines) or not lines[line - 1].strip():
            continue
        out.append(CheckedCitation(source_id=rel, unit_id=f"L{line}", line=line, quote=lines[line - 1].strip()[:300],
                                   role=role, status="exact", evidence_type="primary_evidence",
                                   transcription=bool(getattr(bundle.source(rel), "transcription", False))))
        if len(out) >= cap:
            break
    return out


def _excel_cell(bundle: PaperBundle, rel: str, sheet: str, cell: str, role: str) -> CheckedCitation | None:
    """Cita de una celda de Excel: el texto citado es el valor REAL de la celda, leído aquí por código."""
    try:
        import openpyxl

        wb = openpyxl.load_workbook(os.path.join(bundle.root, *rel.split("/")), read_only=True, data_only=True)
        try:
            if sheet not in wb.sheetnames:
                return None
            val = wb[sheet][cell.strip().upper()].value
        finally:
            wb.close()
    except Exception:  # noqa: BLE001
        return None
    if val is None or str(val).strip() == "":
        return None
    return CheckedCitation(source_id=rel, unit_id=f"{sheet}!{cell.strip().upper()}", section=f"sheet {sheet}", quote=f"{val}"[:300],
                           role=role, status="exact", evidence_type="primary_evidence")


def _parse_result(stdout: str) -> tuple[dict, dict] | None:
    for ln in reversed(stdout.splitlines()):
        if ln.startswith("RESULT_JSON:"):
            try:
                obj = json.loads(ln[len("RESULT_JSON:"):].strip())
                vals, cells = obj.get("values"), obj.get("cells", {})
                if isinstance(vals, dict):
                    return vals, cells if isinstance(cells, dict) else {}
            except json.JSONDecodeError:
                return None
    return None


def _reported_in_quote(reported_text: str, quote: str) -> bool:
    m = _NUM.search(normalize(reported_text).replace("−", "-"))
    flat = lambda x: re.sub(r"[\s,]+", "", x)      # '1,031' y '1031' son el mismo número impreso
    return bool(m) and flat(m.group(0)) in flat(normalize(quote))


_QUALIFIERS = re.compile(r"(>|<|\u2265|\u2264|~|\u2248|\b(?:greater|less|more|fewer|higher|lower|larger|smaller)\s+than\b|\bat\s+(?:least|most)\b|"
                         r"\b(?:over|above|below|under|up\s+to|approximately|about|nearly|almost|roughly|around|exceed\w*)\b)\s*$", re.I)


def _is_qualified(reported_text: str, quote: str) -> bool:
    """True si en la cita el número va precedido de un calificador (desigualdad / aproximación): no es una igualdad exacta."""
    q = normalize(quote)
    m = _NUM.search(normalize(reported_text))
    if not m:
        return False
    i = q.find(m.group(0))
    return i > 0 and bool(_QUALIFIERS.search(q[max(0, i - 28):i].rstrip()))


def _problem(res: SandboxResult, labels: list[str]) -> str | None:
    """Devuelve una descripción del problema o None si la ejecución fue limpia y completa."""
    if res.timed_out:
        return f"timeout after {res.seconds:.0f}s"
    if res.memory_killed:
        return "memory limit exceeded"
    if res.returncode != 0:
        return "script crashed:\n" + res.stderr[-1500:]
    parsed = _parse_result(res.stdout)
    if parsed is None:
        return "no valid 'RESULT_JSON: {...}' line on stdout.\nstdout tail:\n" + res.stdout[-600:]
    missing = [l for l in labels if l not in parsed[0]]
    if missing:
        return f"values missing for labels {missing}"
    return None


# ------------------------------------------------------------------ una analysis --------------
async def _run_analysis(llm: LLM, st: Settings, bundle: PaperBundle, sources_text: str, claim_text: str,
                        k: int, an: LlmAnalysis, lang: str, metrics: Metrics, out_dir: str,
                        sem: asyncio.Semaphore, pending: list, prechecked: dict | None = None) -> list[ReproductionItem]:
    def not_run(reason: str, retried: bool = False, code_file: str | None = None) -> list[ReproductionItem]:
        return [ReproductionItem(claim_number=an.claim_number, label=t.label, description=an.title, status="not_run",
                                 reported=t.reported_text, detail=reason, covers_claim_fully=an.covers_claim_fully,
                                 retried=retried, code_file=code_file) for t in an.targets] or [
            ReproductionItem(claim_number=an.claim_number, description=an.title, status="not_run", detail=reason)]

    code_file = os.path.join("repro", f"analysis_{k}.py")
    if not an.targets or not an.code.strip():
        return not_run("the model proposed an analysis without code or targets")

    files: dict[str, str] = {}
    for rel in an.data_files:
        safe = _safe_rel(bundle, rel)
        if safe is None:
            return not_run(f"data file {rel!r} is not among the provided files")
        full = os.path.join(bundle.root, *safe.split("/"))
        files[safe] = full
    if sum(os.path.getsize(p) for p in files.values()) > st.repro_max_copy_mb * 1024 * 1024:
        return not_run("input files too large to copy into the sandbox")

    # citas del valor reportado: la cita debe existir y contener el número
    import dataclasses
    st_num = dataclasses.replace(st, min_quote_chars_text=6, min_quote_chars_data=6)   # fragmentos cortos con el número
    pcites: dict[str, CheckedCitation | None] = {}
    for t in an.targets:
        cc = (prechecked or {}).get((k, t.label)) or validate_citation(t.paper_citation, bundle, st_num)
        pcites[t.label] = cc if cc.ok and _reported_in_quote(t.reported_text, cc.quote) else None

    labels = [t.label for t in an.targets]
    code, retried = an.code, False

    async def execute(src: str) -> SandboxResult:
        async with sem:
            return await asyncio.to_thread(run_python, src, files, timeout_s=st.repro_timeout_s, memory_mb=st.repro_memory_mb)

    res = await execute(code)
    problem = _problem(res, labels)
    if problem:
        ok, why = _budget_ok(st, metrics)
        if not ok:
            return not_run(f"script failed ({problem.splitlines()[0]}); no retry: {why}", code_file=code_file)
        try:
            fixed = await llm.generate(stage="repro_fix", spec=strong_model(), system=prompts.SYSTEM_RULES,
                                       prompt=prompts.repro_fix_prompt(code, problem, _data_digest(bundle)),
                                       schema=LlmFixedCode, metrics=metrics, thinking_budget=st.thinking_repro)
        except LLMError as e:
            return not_run(f"script failed ({problem.splitlines()[0]}); the correction call failed: {str(e)[:100]}", code_file=code_file)
        code, retried = fixed.code, True
        res = await execute(code)
        problem = _problem(res, labels)
    _save_code(out_dir, code_file, code, res, problem)
    if problem:
        return not_run(f"script failed twice. Last problem: {problem.splitlines()[0][:200]}", retried=True, code_file=code_file)

    values, cells = _parse_result(res.stdout)  # type: ignore[misc]
    allowed = set(files)
    items: list[ReproductionItem] = []
    for t in an.targets:
        try:
            obtained = float(values[t.label])
        except (TypeError, ValueError):
            obtained = None  # type: ignore[assignment]
        status, detail = compare(t.reported_text, t.comparison, obtained, st.minor_dev_rel, st.minor_dev_pp)
        pc = pcites[t.label]
        if pc is None:
            status, detail = "inconclusive", "the reported value could not be located literally in the cited paper text; " + detail
        role = "contradicts" if status == "mismatch" else "supports"
        items.append(ReproductionItem(
            claim_number=an.claim_number, label=t.label, description=an.title, status=status,  # type: ignore[arg-type]
            reported=t.reported_text, obtained="" if obtained is None else f"{obtained:.6g}", detail=detail,
            covers_claim_fully=an.covers_claim_fully, derivation=t.derivation, code_file=code_file, retried=retried, seconds=res.seconds,
            paper_citation=pc, evidence=_cell_citations(bundle, cells.get(t.label, []), allowed, role)))

    # si hay discrepancia, la revisión del código se hace DESPUÉS, en una sola llamada para todos los análisis
    if any(i.status == "mismatch" for i in items):
        pending.append({"claim": claim_text, "title": an.title, "code": code, "items": items})
    return items


async def _review_codes(llm: LLM, st: Settings, bundle: PaperBundle, sources_text: str, pending: list, metrics: Metrics) -> None:
    """UNA llamada revisa el código de todos los análisis con discrepancia. Solo con código correcto la discrepancia se mantiene."""
    if not pending:
        return
    ok, why = _budget_ok(st, metrics)
    reviews: dict[int, object] = {}
    if ok:
        entries = [{"claim": p["claim"][:300], "title": p["title"], "code": p["code"],
                    "rows": "\n".join(f"- {i.label}: reported {i.reported}, obtained {i.obtained} ({i.detail})" for i in p["items"])}
                   for p in pending]
        try:
            rv = await llm.generate(stage="repro_review", spec=strong_model(), system=prompts.SYSTEM_RULES,
                                    prompt=prompts.repro_review_batch_prompt(sources_text, entries, _data_digest(bundle)),
                                    schema=LlmCodeReviewBatch, metrics=metrics, thinking_budget=st.thinking_repro)
            reviews = {r.index: r for r in rv.reviews}
        except LLMError as e:
            why = f"review call failed: {str(e)[:100]}"
    for k, p in enumerate(pending):
        r = reviews.get(k)
        good = r is not None and r.code_correct and r.confidence != Level.LOW
        concerns = r.concerns if r is not None else why
        for i in p["items"]:
            if i.status == "mismatch":
                i.code_review = "ok" if good else "doubtful"
                if not good:
                    i.status = "inconclusive"
                    i.detail += f" | code NOT confirmed as correct: {concerns[:300]}"
                else:
                    i.detail += f" | code review: {concerns[:200]}"


def _save_code(out_dir: str, rel: str, code: str, res: SandboxResult, problem: str | None) -> None:
    try:
        path = os.path.join(out_dir, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(code)
        with open(path + ".log", "w", encoding="utf-8") as f:
            f.write(f"returncode={res.returncode} seconds={res.seconds:.1f} problem={problem}\n--- stdout\n{res.stdout}\n--- stderr\n{res.stderr}")
    except OSError as e:
        log.warning("could not save repro code: %s", e)


# ------------------------------------------------------------------ comprobaciones estadísticas --------
async def run_stat_checks(llm: LLM, st: Settings, bundle: PaperBundle, sources_text: str, claims: list[ClaimResult],
                          relations: list[LlmRelation], metrics: Metrics, lang: str) -> list[ReproductionItem]:
    """El modelo eligió la relación y extrajo los números (con cita); aquí SOLO se valida y se calcula por código."""
    valid_nums = {c.number for c in claims}
    # las citas de números de una comprobación son fragmentos cortos ('17.7±2.7'): se validan igual de literalmente, con umbral de longitud menor
    import dataclasses
    st_num = dataclasses.replace(st, min_quote_chars_text=6, min_quote_chars_data=6)
    items: list[ReproductionItem] = []
    owner: dict[int, LlmRelation] = {}     # id(item) -> relación (para la revisión de correspondencia)
    by_text = {c.number: c for c in claims}
    for rel in relations[: st.max_stat_checks]:
        if rel.claim_number not in valid_nums:
            metrics.count("stat_checks_discarded_unknown_claim")
            continue

        def mk(**kw) -> ReproductionItem:
            return ReproductionItem(claim_number=rel.claim_number, description=rel.description, derivation="recomputed",
                                    check_type="stat_check", code_review="deterministic", relevance=rel.relevance, **kw)

        cites: list[CheckedCitation] = []
        bad = ""
        for inp in [*rel.inputs, *rel.reported]:
            cc = validate_citation(inp.citation, bundle, st_num)
            if not (cc.ok and _reported_in_quote(inp.text, cc.quote)):
                bad = f"the number {inp.text!r} ({inp.name}) could not be located literally in its cited quote"
                break
            cites.append(cc)
        if bad:       # un chequeo cuyo número no se localiza en su cita no se muestra: se descarta y se cuenta
            metrics.count("stat_checks_discarded_unlocatable")
            log.info("stat check discarded: %s", bad)
            continue
        owner_claim = _bind_check(rel, by_text, bundle)
        if owner_claim is None:
            metrics.count("stat_checks_discarded_not_in_claim")
            log.info("stat check %s discarded: none of its numbers appears in a claim", rel.kind)
            continue
        rel = rel.model_copy(update={"claim_number": owner_claim})
        qualified = any(_is_qualified(r.text, validate_citation(r.citation, bundle, st_num).quote) for r in rel.reported)
        res = run_relation(rel.kind, rel.scale, {i.name: i.text for i in rel.inputs}, {i.name: i.text for i in rel.reported},
                           rel.exact_relation and not qualified, adjusted=rel.reported_is_adjusted)
        from_data = any((bundle.source(c.source_id) is not None and bundle.source(c.source_id).kind in ("data", "code"))
                        for c in cites[: len(rel.inputs)])
        for chk in res:
            detail = chk.detail + (" | the reported number is qualified in the text (inequality/approximation), so it is not an exact equality"
                                   if qualified and chk.status == "inconclusive" else "")
            role = {"mismatch": "contradicts", "recomputed_only": "context"}.get(chk.status, "supports")
            if rel.relevance == "context":
                role = "context"
            ev = [c.model_copy(update={"role": role}) for c in cites]
            it = mk(label=f"{rel.kind}:{chk.label}", status=chk.status, reported=chk.reported,
                    obtained=chk.obtained or ("ordering holds" if "ordering" in chk.label else "n/a"),
                    detail=detail, evidence=ev, paper_citation=cites[-1] if cites else None,
                    input_source="data" if from_data else "paper", reported_is_adjusted=rel.reported_is_adjusted)
            items.append(it)
            owner[id(it)] = rel

    # una discrepancia determinista NO contradice a una afirmación sin una revisión independiente de la correspondencia
    mism = [i for i in items if i.status == "mismatch"]
    if mism:
        ok, why = _budget_ok(st, metrics)
        verdicts = {}
        if ok:
            by_num = {c.number: c.text for c in claims}
            rows = []
            for k, it in enumerate(mism):
                rel = owner[id(it)]
                ins = "; ".join(f"{x.name}={x.text} [\"{x.citation.quote[:160]}\"]" for x in rel.inputs)
                reps = "; ".join(f"{x.name}={x.text} [\"{x.citation.quote[:160]}\"]" for x in rel.reported)
                rows.append(f"#{k} claim: {by_num.get(rel.claim_number, '')[:200]}\n   relation: {rel.kind} ({rel.description})\n   inputs: {ins}\n   reported: {reps}\n   computed: {it.obtained} ; result: {it.detail}")
            try:
                rv = await llm.generate(stage="repro_review", spec=strong_model(), system=prompts.SYSTEM_RULES,
                                        prompt=prompts.relation_review_prompt(sources_text, "\n".join(rows)),
                                        schema=LlmRelationReview, metrics=metrics, thinking_budget=st.thinking_repro)
                verdicts = {v.index: v for v in rv.verdicts}
            except LLMError as e:
                why = f"review call failed: {str(e)[:100]}"
        for k, it in enumerate(mism):
            v = verdicts.get(k)
            if v is not None and v.mapping_correct and v.confidence != Level.LOW:
                it.code_review = "ok"
                it.detail += f" | independent review confirmed the mapping: {v.concern[:200]}"
            else:
                it.status = "inconclusive"
                it.code_review = "doubtful"
                it.evidence = [e.model_copy(update={"role": "context"}) for e in it.evidence]
                it.detail += " | NOT confirmed: " + (v.concern[:250] if v is not None else (why or "no review available"))
    return items


# ------------------------------------------------------------------ efecto en los veredictos ---
def _claim_evidence(i: ReproductionItem) -> list[CheckedCitation]:
    """Citas de un chequeo que se muestran en la afirmación: celdas/líneas de datos que contienen el valor reportado (lecturas) o,
    en recálculos, los datos usados; de un chequeo sobre números del paper solo la cita del número reportado, si es una frase completa."""
    out = []
    rep_digits = re.sub(r"[^\d.]", "", i.reported or "")
    for e in i.evidence:
        from_file = not e.source_id.lower().endswith(".pdf")
        if from_file:
            if i.derivation == "lookup" and rep_digits and rep_digits not in re.sub(r"[^\d.]", "", e.quote):
                continue          # la línea del CSV no contiene lo afirmado
            out.append(e)
        elif i.check_type != "stat_check" or (len(e.quote) >= 25 and e.role != "context"):
            out.append(e)
    return out


def apply_reproduction(claims: list[ClaimResult], items: list[ReproductionItem], lang: str) -> list[ClaimResult]:
    T = _TXT.get(lang, _TXT["en"])
    by_claim: dict[int, list[ReproductionItem]] = {}
    for i in items:
        if i.claim_number is not None:
            by_claim.setdefault(i.claim_number, []).append(i)
    out: list[ClaimResult] = []
    for c in claims:
        its = by_claim.get(c.number)
        if not its:
            out.append(c)
            continue
        verdict, conf, notes = c.verdict, c.confidence, list(c.notes)
        ev = list(c.evidence)
        seen = {(e.source_id, e.unit_id, e.role) for e in ev}

        def add(cites):
            for e in cites:
                k = (e.source_id, e.unit_id, e.role)
                if k not in seen:
                    seen.add(k)
                    ev.append(e)

        all_its = its
        its = [x for x in its if x.relevance != "context"]       # solo los chequeos que prueban ESTA afirmación
        lines = []
        for i in its:
            if i.status == "minor_deviation":
                lines.append(f"{T['minor']} '{i.label}': {T['obt']} {i.obtained} vs {T['rep']} {i.reported}.")
            elif i.status == "approximate":
                lines.append(f"{T['approx']} '{i.label}': {T['obt']} {i.obtained} vs {T['rep']} {i.reported}.")
            elif i.status == "consistent":
                lines.append(f"{T['cons']} '{i.label}': {T['obt']} {i.obtained} vs {T['rep']} {i.reported}.")
            elif i.status == "recomputed_only":
                lines.append(f"{T['recomp']} '{i.label}': {T['obt']} {i.obtained} vs {T['rep']} {i.reported}.")
            elif i.status in ("reproduced", "mismatch"):
                head = T["match"] if i.status == "reproduced" else T["mismatch"]
                lines.append(f"{head} '{i.label}': {T['obt']} {i.obtained} vs {T['rep']} {i.reported}.")
        reasoning = c.reasoning + (" " + " ".join(lines) if lines else "")

        for i in (x for x in its if x.status == "recomputed_only"):
            add([e for e in i.evidence])          # evidencia de contexto (datos usados); no cambia el veredicto
        minors = [x for x in its if x.status == "minor_deviation"]
        deviation = "; ".join(f"{x.label}: obtained {x.obtained} vs reported {x.reported} ({x.detail.split(": ", 1)[-1]})" for x in minors) or None
        if minors:
            add([e for x in minors for e in _claim_evidence(x)])
        its = [x for x in its if x.status not in ("recomputed_only", "minor_deviation")]
        if not its:
            out.append(c.model_copy(update={"reasoning": reasoning, "evidence": dedupe_citations(ev), "deviation": deviation}))
            continue
        mism = [i for i in its if i.status == "mismatch"]
        repro = [i for i in its if i.status in ("reproduced", "approximate", "consistent")]
        recomputed_flag = any(i.status == "reproduced" for i in its) and not mism
        approx = [i for i in its if i.status == "approximate"]
        if mism:
            cites = [e for i in mism for e in i.evidence]
            if cites:
                add([i.paper_citation.model_copy(update={"role": "context"}) for i in mism if i.paper_citation])
                add(cites)
                verdict, conf = Verdict.CONTRADICTED, Level.MEDIUM
            else:
                notes.append(T["doubt"])
        elif any(i.status == "inconclusive" and i.code_review == "doubtful" for i in its):
            notes.append(T["doubt"])
        if repro:
            # solo evidencia que apoya de verdad: sin fragmentos sueltos, sin tamaños de muestra ni entradas del cálculo que viven en el paper
            add([i.paper_citation.model_copy(update={"role": "context"}) for i in repro
                 if i.paper_citation and i.check_type != "stat_check" and len(i.paper_citation.quote) >= 25])
            add([e for i in repro for e in _claim_evidence(i)])
            if not mism:
                every = all(i.status in ("reproduced", "approximate", "consistent") for i in its) and any(i.covers_claim_fully for i in its)
                has_cells = any(e.role == "supports" and (e.line is not None or "!" in e.unit_id) for e in ev)
                if every and has_cells:
                    if verdict == Verdict.CANNOT_ASSESS:
                        # solo "lookup" (leer el mismo número del archivo) => confianza baja
                        recomputed = recomputed_flag
                        verdict, conf = Verdict.VERIFIED, (Level.MEDIUM if recomputed else Level.LOW)
                        if not recomputed:
                            notes.append(T["lookup"])
                    elif verdict == Verdict.CONTRADICTED:
                        notes.append(T["conflict"])
                else:
                    notes.append(T["partial"])
        out.append(enforce_primary_rule(c.model_copy(update={"verdict": verdict, "confidence": conf, "notes": notes, "evidence": dedupe_citations(ev), "reasoning": reasoning,
                                              "recomputed": c.recomputed or recomputed_flag, "deviation": deviation}), lang))
    return out


def _bind_check(rel: LlmRelation, claims: dict, bundle: PaperBundle) -> int | None:
    """Ata el chequeo a la afirmación que de verdad prueba: debe compartir un número (entrada o reportado) con el texto de la afirmación
    o ser una comprobación sobre un archivo de datos ligado a ella. Se prefiere la afirmación indicada por el modelo; si no, la de más solapamiento."""
    from .claims import _sig_numbers

    nums = {n.replace(",", "") for i in [*rel.inputs, *rel.reported] for n in _sig_numbers(i.text)}
    files = {i.citation.source_id for i in rel.inputs}

    def score(c) -> int:
        sc = len(nums & _sig_numbers(c.text))
        if files & set(c.data_files):
            sc += 1
        return sc

    cand = claims.get(rel.claim_number)
    if cand is not None and score(cand) > 0:
        return cand.number
    best = max(claims.values(), key=score, default=None)
    return best.number if best is not None and score(best) > 0 else None


def _kofn_items(claims: list[ClaimResult]) -> list[ReproductionItem]:
    """Chequeo aritmético 'k de N' sobre el texto de cada afirmación (código puro, sin modelo)."""
    from .kofn import check_text

    out = []
    for c in claims:
        for r in check_text(c.text):
            cite = c.stated_at.model_copy(update={"role": "context"}) if c.stated_at else None
            out.append(ReproductionItem(claim_number=c.number, label="k_of_n", description=f"Arithmetic check of '{r.detail.split(':')[0]}' stated in the claim",
                                        status="consistent" if r.ok else "inconclusive", reported=r.reported, obtained=r.obtained,
                                        detail=r.detail, check_type="stat_check", code_review="deterministic", derivation="recomputed",
                                        paper_citation=cite, evidence=[cite] if cite else []))
    return out


def _relabel(items: list[ReproductionItem]) -> None:
    """'reproduced' solo para RECÁLCULOS reales; coherencia interna y lecturas de un archivo pasan a 'consistent'."""
    for i in items:
        if i.status != "reproduced":
            continue
        if i.check_type == "stat_check":
            kind = i.label.split(":")[0]
            if kind not in RECOMPUTE_KINDS:
                i.status = "consistent"
            elif kind == "mean_diff" or i.label == "group_trend:p_trend":
                i.status = "approximate"      # ignora clustering / medidas repetidas / ajuste
        elif i.derivation == "lookup":
            i.status = "consistent"


# ------------------------------------------------------------------ punto de entrada ----------
async def reproduce_analyses(
    llm: LLM, st: Settings, bundle: PaperBundle, claims: list[ClaimResult], lang: str, metrics: Metrics,
    sources_text: str, out_dir: str,
) -> tuple[list[ReproductionItem], str, list[ClaimResult]]:
    if not st.repro_enabled:
        return [], "Analysis reproduction is disabled in this run.", claims
    ok, why = _budget_ok(st, metrics)
    if not ok:
        return [], f"Analysis reproduction skipped: {why}.", claims

    # contexto del plan limitado por el presupuesto de tokens de reproducción
    cap = int(st.max_repro_tokens * 4 * 0.5)
    ctx = sources_text if len(sources_text) <= cap else render_for_model(bundle, cap)[0]
    digest = "\n".join(f"#{c.number} [{c.kind}] {c.text}" for c in claims)
    try:
        plan = await llm.generate(
            stage="repro_plan", spec=strong_model(), system=prompts.SYSTEM_RULES,
            prompt=prompts.repro_plan_prompt(ctx, digest, _data_digest(bundle), st.max_repro_analyses if bundle.data_files else 0, lang, st.max_stat_checks),
            schema=LlmReproPlan, metrics=metrics, thinking_budget=st.thinking_repro)
    except LLMError as e:
        return [], f"Analysis reproduction could not be planned (model call failed: {str(e)[:150]}).", claims

    valid_nums = {c.number for c in claims}
    by_num = {c.number: c for c in claims}
    sem = asyncio.Semaphore(3)
    analyses = [a for a in plan.analyses if a.claim_number in valid_nums][: st.max_repro_analyses]
    pending: list = []
    # las citas del valor reportado de TODOS los objetivos se validan juntas (con un único reintento de reparación si alguna falla)
    import dataclasses
    from .repair import validate_with_repair
    st_num0 = dataclasses.replace(st, min_quote_chars_text=6, min_quote_chars_data=6)
    keys = [(k, t.label) for k, a in enumerate(analyses, 1) for t in a.targets]
    flat = [t.paper_citation for a in analyses for t in a.targets]
    try:
        checked = await validate_with_repair(llm, st_num0, bundle, flat, metrics, lang, "repro") if flat else []
    except LLMError:
        checked = []
    prechecked = dict(zip(keys, checked)) if len(checked) == len(keys) else {}
    results = await asyncio.gather(*(
        _run_analysis(llm, st, bundle, ctx, by_num[a.claim_number].text, k, a, lang, metrics, out_dir, sem, pending, prechecked)
        for k, a in enumerate(analyses, 1)))
    await _review_codes(llm, st, bundle, ctx, pending, metrics)
    items: list[ReproductionItem] = [i for r in results for i in r]
    items += await run_stat_checks(llm, st, bundle, ctx, claims, plan.statistical_checks, metrics, lang)
    items += _kofn_items(claims)
    for nr in plan.not_reproducible:
        if nr.claim_number in valid_nums:
            items.append(ReproductionItem(claim_number=nr.claim_number, description="(not reproducible with the provided files)",
                                          status="not_run", detail=nr.reason.strip()))

    _relabel(items)
    cnt = {s: sum(1 for i in items if i.status == s) for s in ("reproduced", "approximate", "consistent", "minor_deviation", "mismatch", "inconclusive", "not_run", "recomputed_only")}
    n_stat = sum(1 for i in items if i.check_type == "stat_check")
    n_real = sum(1 for i in items if i.status in ("reproduced", "mismatch", "recomputed_only") and i.check_type in ("analysis", "stat_check"))
    note = (f"{len(analyses)} analysis script(s) were generated and executed in an isolated sandbox "
            f"(subprocess, time/memory limits, read-only copy of the data) and {n_stat} deterministic statistical check(s) "
            f"were computed by code. {n_real} result(s) are genuine RE-COMPUTATIONS (status reproduced / mismatch / recomputed-only); "
            f"{cnt['consistent']} are only consistency checks (internal coherence of printed numbers, or a value read from a data file), "
            f"which are NOT re-analyses. Outcomes: {cnt['reproduced']} reproduced, {cnt['approximate']} approximate recomputation(s) (ignoring clustering/adjustment; not counted as reproduced), {cnt['consistent']} consistent, "
            f"{cnt['minor_deviation']} minor deviation(s) (within tolerance), {cnt['mismatch']} material deviation(s) confirmed by review, {cnt['recomputed_only']} recomputed but not comparable (reported value adjusted), "
            f"{cnt['inconclusive']} inconclusive, {cnt['not_run']} not run.")
    return items, note, apply_reproduction(claims, items, lang)
