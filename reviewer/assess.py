"""Etapa 4: deficiencias, información faltante, preguntas y recomendación (modelo fuerte)."""
from __future__ import annotations

from . import prompts
import re

from .citations import normalize, numbers_in
from .repair import validate_with_repair
from .config import Settings, strong_model
from .labels import verdict_label
from .llm import LLM
from .metrics import Metrics
from .schemas import (ClaimResult, DataFileInfo, IssueResult, LlmAssessment, LlmIssueChecks, LlmRewrittenQuestions,
                      ReproductionItem)
from .config import flash_model
from .sources import PaperBundle


def _figures(text: str) -> set[str]:
    """Cifras 'comprobables': con decimales o de 2+ dígitos (se ignoran los enteros de una cifra y los años)."""
    out = set()
    for n in numbers_in(text):
        digits = re.sub(r"\D", "", n)
        if "." in n or (len(digits) >= 2 and not re.fullmatch(r"(19|20)\d\d", digits)):
            out.add(n.replace(",", ""))
    return out


def _filter_sentences(text: str, allowed: set[str]) -> tuple[str, int]:
    """Quita las oraciones que contienen una cifra que no aparece en `allowed` (cifras normalizadas sin comas)."""
    allowed_n = {a.replace(",", "") for a in allowed}
    parts = re.split(r"(?<=[.!?])\s+", text.strip())
    keep, dropped = [], 0
    for sent in parts:
        if _figures(sent) - allowed_n:
            dropped += 1
        else:
            keep.append(sent)
    return " ".join(keep), dropped


def _digest_claims(claims: list[ClaimResult]) -> str:
    rows = []
    for c in claims:
        ev = "; ".join(f'[{e.source_id} {e.unit_id}] "{e.quote[:140]}"' for e in c.evidence[:3]) or "no valid citation"
        imp = (f"\n   note: Imprecision - {c.imprecision}" if c.imprecision else "") + (f"\n   note: Minor deviation - {c.deviation}" if c.deviation else "")
        rows.append(f"#{c.number} [{verdict_label(c.verdict.value)}, {c.confidence.value}] {c.text}\n   reasoning: {c.reasoning[:350]}\n   evidence: {ev}{imp}")
    return "\n".join(rows) or "(no claims)"


def _digest_data(files: list[DataFileInfo]) -> str:
    return "\n".join(f"- {f.path}: {f.summary}" for f in files) or "(no data files)"


def _digest_repro(items: list[ReproductionItem], note: str) -> str:
    rows = "".join(
        f"\n- claim {i.claim_number}: {i.status} (relevance {i.relevance}) - {i.description} [{i.label}] reported {i.reported or '-'} / obtained {i.obtained or '-'}. {i.detail[:220]}"
        for i in items)
    return note + rows


async def assess_paper(
    llm: LLM, st: Settings, bundle: PaperBundle, sources_text: str, claims: list[ClaimResult],
    repro: list[ReproductionItem], repro_note: str, lang: str, metrics: Metrics,
) -> tuple[LlmAssessment, list[IssueResult], int]:
    raw = await llm.generate(
        stage="assess",
        spec=strong_model(),
        system=prompts.SYSTEM_RULES,
        prompt=prompts.assessment_prompt(
            sources_text, _digest_claims(claims), _digest_data(bundle.data_files), _digest_repro(repro, repro_note), lang
        ),
        schema=LlmAssessment,
        metrics=metrics,
        thinking_budget=st.thinking_assess,
    )
    issues: list[IssueResult] = []
    dropped = 0
    # cifras permitidas: las de las citas de la deficiencia O las del texto fuente del paper
    all_text = " ".join(u.text for src in bundle.sources for u in src.units)
    allowed_all = {a.replace(",", "") for a in numbers_in(all_text)}
    flat = [c for it in raw.documented_issues for c in it.evidence]
    checked_all = await validate_with_repair(llm, st, bundle, flat, metrics, lang, "assess")
    pos = 0
    for it in raw.documented_issues:
        chk = checked_all[pos:pos + len(it.evidence)]
        pos += len(it.evidence)
        ok = [c for c in chk if c.ok]
        if not ok:           # un problema "documentado" sin cita válida no se puede presentar como documentado
            dropped += 1
            continue
        allowed = {a.replace(",", "") for a in numbers_in(" ".join(c.quote for c in ok))} | allowed_all
        if _figures(it.title) - allowed:                                        # cifra del título sin respaldo
            dropped += 1
            metrics.count("unsupported_figures_removed")
            continue
        desc, nd = _filter_sentences(it.description, allowed)
        if nd:
            metrics.count("unsupported_figures_removed", nd)
        if not desc.strip():
            dropped += 1
            continue
        issues.append(IssueResult(title=it.title.strip(), description=desc, severity=it.severity,
                                  related_claims=it.related_claims, evidence=ok))

    await _check_severity(llm, issues, metrics)

    # preguntas: toda cifra debe existir en los archivos del paper; si no, se reformula sin ella (o se quita)
    qs, bad = [], []
    for q in raw.questions_for_authors:
        miss = sorted(_figures(q) - allowed_all)
        (bad.append((q, miss)) if miss else qs.append(q))
    if bad:
        metrics.count("unsupported_figures_removed", len(bad))
        try:
            rw = await llm.generate(stage="rewrite_questions", spec=flash_model(), system=prompts.SYSTEM_RULES,
                                    prompt=prompts.rewrite_questions_prompt(bad, lang), schema=LlmRewrittenQuestions,
                                    metrics=metrics, thinking_budget=st.thinking_extract)
            for new in rw.questions[:len(bad)]:
                if new.strip() and not (_figures(new) - allowed_all):
                    qs.append(new.strip())
                    metrics.count("questions_rewritten")
        except Exception:  # noqa: BLE001  (si falla la reformulación, la pregunta simplemente se quita)
            pass
    raw.questions_for_authors = qs
    # racional: sin cifras sin respaldo ni adjetivos valorativos sin respaldo
    paper_only = " ".join(u.text for src in bundle.sources if src.source_id.lower().endswith(".pdf") for u in src.units)
    raw.rationale, nr = clean_rationale(raw.rationale, support_numbers(claims, issues, repro), paper_only)
    if nr:
        metrics.count("rationale_sentences_removed", nr)
    if not raw.rationale.strip():
        raw.rationale = ("See the claim-by-claim verdicts, the reporting gaps and the questions above." if lang == "en"
                         else "Véanse los veredictos por afirmación, el informe de deficiencias y las preguntas anteriores.")
    return raw, issues, dropped


async def _check_severity(llm: LLM, issues: list[IssueResult], metrics: Metrics) -> None:
    """TODA deficiencia documentada (major, critical o minor) exige citas que, por sí solas, muestren el problema (en una discrepancia,
    ambos lados); si no, pasa a 'suspected' (sospecha sin verificar, sin peso en la recomendación)."""
    heavy = [(n, i) for n, i in enumerate(issues, 1)
             if i.severity in ("major", "critical", "minor") and not _published_correction(i)]
    if not heavy:
        return
    try:
        res = await llm.generate(
            stage="issue_support", spec=strong_model(), system=prompts.SYSTEM_RULES,
            prompt=prompts.issue_support_prompt([(n, i.title, i.description, [e.quote for e in i.evidence]) for n, i in heavy]),
            schema=LlmIssueChecks, metrics=metrics, thinking_budget=1024)
        verdicts = {c.index: c for c in res.checks}
    except Exception:  # noqa: BLE001
        verdicts = {}
    for n, i in heavy:
        c = verdicts.get(n)
        if c is None or not c.shows_problem:        # sin comprobación afirmativa no se le da peso
            i.severity = "suspected"
            metrics.count("issues_downgraded_to_suspected")
            metrics.notes.setdefault("severity_downgrades", []).append(
                {"issue": i.title, "reason": c.reason if c else "support check unavailable"})


# ------------------------------------------------------------------ racional de la recomendación -----
_EVALUATIVE = ("groundbreaking", "ground-breaking", "landmark", "remarkable", "outstanding", "excellent", "impressive", "seminal",
               "pioneering", "revolutionary", "exceptional", "brilliant", "compelling", "robust", "rigorous", "elegant", "important",
               "novel", "innovative", "significant contribution", "high-quality", "well-designed", "well-supported", "strong")
_REF = re.compile(r"(?i)(?:\b(?:claims?|affirmations?|afirmaci[oó]n(?:es)?|an[aá]lisis|analys[ie]s|stage|etapa)\s*|#)#?\d+(?:\s*(?:,|and|y|&|/)\s*#?\d+)*")


def _num_tokens(text: str) -> set[str]:
    return {n.replace(",", "") for n in numbers_in(_REF.sub(" ", text))}


def support_numbers(claims: list[ClaimResult], issues: list[IssueResult], repro: list[ReproductionItem]) -> set[str]:
    """Números con respaldo para el racional: citas de afirmaciones y deficiencias, texto de las afirmaciones (extraídas del paper),
    resultados de los chequeos (reportado, obtenido, detalle, diferencia) y recuentos (afirmaciones por veredicto, deficiencias)."""
    chunks: list[str] = []
    for c in claims:
        chunks += [c.text, c.deviation or "", c.imprecision or ""] + [e.quote for e in c.evidence]
    for i in issues:
        chunks += [i.title, i.description] + [e.quote for e in i.evidence]
    allowed = set()
    for r in repro:
        chunks += [r.reported or "", r.obtained or "", r.detail or "", r.description or ""]
        try:
            rep = float(re.sub(r"[^\d.\-]", "", (r.reported or "").replace(",", "")))
            obt = float(re.sub(r"[^\d.\-]", "", (r.obtained or "").replace(",", "")))
            for v in (abs(obt - rep), round(abs(obt - rep), 2)):
                allowed.add(f"{v:g}")
        except ValueError:
            pass
    for ch in chunks:
        allowed |= _num_tokens(ch)
    counts = collections_counter([c.verdict.value for c in claims])
    allowed |= {str(len(claims)), str(len(issues)), *map(str, counts.values())}
    return allowed


def collections_counter(xs):
    import collections
    return collections.Counter(xs)


def clean_rationale(text: str, allowed: set[str], paper_text: str) -> tuple[str, int]:
    """Quita del racional las oraciones con cifras sin respaldo (cualquier cifra, incluidas las de un dígito) o con adjetivos
    valorativos que el paper no usa. Devuelve (texto, oraciones quitadas)."""
    low_paper = paper_text.lower()
    keep, dropped = [], 0
    for sent in re.split(r"(?<=[.!?])\s+", text.strip()):
        bad_num = _num_tokens(sent) - allowed
        bad_adj = [w for w in _EVALUATIVE if re.search(rf"\b{re.escape(w)}\b", sent.lower()) and w not in low_paper]
        if bad_num or bad_adj:
            dropped += 1
        else:
            keep.append(sent)
    return " ".join(keep), dropped


_CORRECTION_FILE = re.compile(r"(?i)(erratum|errata|corrigend|correction|retraction|expression[-_ ]of[-_ ]concern)")


def _published_correction(issue: IssueResult) -> bool:
    """Una fe de erratas / corrección publicada por los autores y entregada como archivo es evidencia suficiente por sí sola:
    la deficiencia citada de ese archivo queda como problema documentado (no pasa por la comprobación de dos lados)."""
    return any(_CORRECTION_FILE.search(e.source_id) for e in issue.evidence)
