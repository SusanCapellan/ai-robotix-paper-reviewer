"""Genera el dossier en Markdown (7 apartados + anexo técnico). Textos fijos en en/es; etiquetas desde labels.py."""
from __future__ import annotations

import os
from collections import Counter

from .citations import format_location
from .labels import CITATION_STATUS_LABELS, CONFIDENCE_LABELS, recommendation_label, verdict_label
from .schemas import CheckedCitation, PaperReview

T = {
    "en": {
        "title": "Review dossier",
        "paper_id": "Paper ID", "field": "Field", "s1": "1. Summary", "s2": "2. Main claims",
        "s3": "3. Evidence verification", "s4": "4. Data and code verification", "s5": "5. Reporting gaps",
        "s5a": "5.1 Documented problems\n\n_(each backed by a validated citation)_",
        "s5b": "5.2 Missing information\n\n_(absent from the provided files; not a documented error)_",
        "s6": "6. Questions for the authors", "s7": "7. Recommendation", "annex": "Annex: run details",
        "stated_at": "Stated at", "verdict": "Verdict", "confidence": "Confidence", "reasoning": "Reasoning",
        "evidence": "Evidence", "no_evidence": "No valid citation available.", "notes": "Notes",
        "supports": "supports", "contradicts": "contradicts", "qualifies": "qualifies (close but not exact)", "context": "context",
        "tally": "Verdict tally", "files": "Data files found", "none_files": "No data files were found in this folder.",
        "readable": "readable", "unreadable": "NOT readable", "repro": "Analysis reproduction",
        "none_issues": "No problem could be documented with a validated citation.",
        "none_missing": "No missing information was reported.", "why": "Why it matters", "expected": "Where it would be expected",
        "related": "Related claims", "severity": {"major": "major", "critical": "critical", "minor": "minor", "suspected": "suspected, not verified: no weight in the recommendation"},
        "rec": "Recommendation", "conf": "Confidence level", "rationale": "Rationale",
        "dropped": "Items the model proposed as documented problems but whose citations could not be validated were discarded: ",
        "claim": "Claim", "sources": "Source files analysed", "warnings": "Warnings", "quote": "quote",
        "repro_status": {"reproduced": "reproduced (genuine re-computation)", "approximate": "approximate recomputation (ignores clustering/adjustment; NOT counted as reproduced)", "consistent": "consistent (consistency check, NOT a re-analysis)", "minor_deviation": "minor deviation (beyond rounding, within tolerance; does not change the conclusion)", "mismatch": "MATERIAL deviation (code reviewed)", "inconclusive": "inconclusive", "not_run": "not run", "recomputed_only": "recomputed from data (reported value is adjusted: informational, not a contradiction)"},
        "degraded": "DEGRADED: fallback model", "degraded_rec": "This recommendation was produced by a fallback model (degraded); its confidence is capped at Medium.", "inputs_data": "inputs read from a data file", "degr_annex": "Degraded stages (fallback models)",
        "author_statement": "author statement", "primary_evidence": "primary evidence", "transcription": "data file whose numbers are also printed in the paper (table/figure transcription)", "data_file": "data file", "imprecision": "Imprecise wording (explained by rounding)", "table_loc": "table location", "raw_cells": "raw PDF cells", "repaired": "re-quoted after a failed first check", "stat_check": "deterministic check by code", "cits": "Citations", "checked": "checked", "exact_n": "literal", "reloc_n": "location corrected", "rep_n": "repaired after one retry", "disc_n": "discarded", "recomputed": "recomputed from data", "lookup": "value read from the data file", "reported": "reported", "obtained": "obtained", "retried": "needed one automatic fix", "review_ok": "code review: correct",
        "review_doubt": "code review: doubtful", "code": "code", "reported_at": "Reported at", "data_used": "Data used",
        "legend": "Verdicts are decided from the provided files only. A 'Verified' or 'Contradicted' verdict requires at least one citation whose text was checked literally against the source by code; otherwise it is downgraded to 'Cannot be assessed'.",
        "models": "Models", "time": "Wall time", "tokens": "Tokens (live calls)", "cost": "Estimated cost",
        "cached": "Model calls served from cache", "calls": "Model calls", "stage_table": "Per-stage detail",
    },
    "es": {
        "title": "Dossier de revisión",
        "paper_id": "ID del paper", "field": "Campo", "s1": "1. Resumen", "s2": "2. Afirmaciones principales",
        "s3": "3. Verificación de evidencia", "s4": "4. Verificación de datos y código", "s5": "5. Reporting gaps (informe de deficiencias)",
        "s5a": "5.1 Documented problems (problemas documentados)\n\n_(cada uno con cita validada)_",
        "s5b": "5.2 Missing information (información faltante)\n\n_(ausente de los archivos entregados; no es un error documentado)_",
        "s6": "6. Preguntas para los autores", "s7": "7. Recomendación", "annex": "Anexo: detalles de ejecución",
        "stated_at": "Declarada en", "verdict": "Veredicto", "confidence": "Confianza", "reasoning": "Razonamiento",
        "evidence": "Evidencia", "no_evidence": "Sin cita válida disponible.", "notes": "Notas",
        "supports": "apoya", "contradicts": "contradice", "qualifies": "matiza (cercana pero no exacta)", "context": "contexto",
        "tally": "Resumen de veredictos", "files": "Archivos de datos encontrados", "none_files": "No se encontraron archivos de datos en esta carpeta.",
        "readable": "legible", "unreadable": "NO legible", "repro": "Reproducción de análisis",
        "none_issues": "No se pudo documentar ningún problema con una cita validada.",
        "none_missing": "No se reportó información faltante.", "why": "Por qué importa", "expected": "Dónde se esperaría",
        "related": "Afirmaciones relacionadas", "severity": {"major": "mayor", "critical": "crítica", "minor": "menor", "suspected": "sospecha sin verificar: sin peso en la recomendación"},
        "rec": "Recomendación", "conf": "Nivel de confianza", "rationale": "Justificación",
        "dropped": "Elementos que el modelo propuso como problemas documentados pero cuyas citas no se pudieron validar fueron descartados: ",
        "claim": "Afirmación", "sources": "Archivos fuente analizados", "warnings": "Advertencias", "quote": "cita",
        "repro_status": {"reproduced": "reproducido (recálculo real)", "approximate": "recálculo aproximado (ignora clustering/ajustes; NO cuenta como reproducido)", "consistent": "consistente (comprobación de coherencia, NO un re-análisis)", "minor_deviation": "desviación menor (fuera del redondeo, dentro de la tolerancia; no cambia la conclusión)", "mismatch": "desviación MATERIAL (código revisado)", "inconclusive": "no concluyente", "not_run": "no ejecutado", "recomputed_only": "recalculado desde los datos (el valor reportado es ajustado: informativo, no una contradicción)"},
        "degraded": "DEGRADADO: modelo de reserva", "degraded_rec": "Esta recomendación la produjo un modelo de reserva (degradada); su confianza está limitada a Medium.", "inputs_data": "entradas leídas de un archivo de datos", "degr_annex": "Etapas degradadas (modelos de reserva)",
        "author_statement": "declaración de los autores", "primary_evidence": "evidencia primaria", "transcription": "archivo de datos cuyos números también están impresos en el paper (transcripción de tabla/figura)", "data_file": "archivo de datos", "imprecision": "Redacción imprecisa (explicada por redondeo)", "table_loc": "ubicación en la tabla", "raw_cells": "celdas crudas del PDF", "repaired": "vuelta a citar tras un primer fallo", "stat_check": "comprobación determinista por código", "cits": "Citas", "checked": "revisadas", "exact_n": "literales", "reloc_n": "ubicación corregida", "rep_n": "reparadas tras un reintento", "disc_n": "descartadas", "recomputed": "recalculado desde los datos", "lookup": "valor leído del archivo de datos", "reported": "reportado", "obtained": "obtenido", "retried": "necesitó una corrección automática", "review_ok": "revisión del código: correcto",
        "review_doubt": "revisión del código: dudoso", "code": "código", "reported_at": "Reportado en", "data_used": "Datos usados",
        "legend": "Los veredictos se deciden solo con los archivos entregados. 'Verified' o 'Contradicted' exigen al menos una cita cuyo texto fue comprobado literalmente contra la fuente por código; si no, se degrada a 'Cannot be assessed'.",
        "models": "Modelos", "time": "Tiempo total", "tokens": "Tokens (llamadas reales)", "cost": "Costo estimado",
        "cached": "Llamadas servidas desde caché", "calls": "Llamadas al modelo", "stage_table": "Detalle por etapa",
    },
}


def _q(text: str) -> str:
    return text.replace("\n", " ").strip()


def _cite(c: CheckedCitation, t: dict, lang: str, pid: str | None = None) -> str:
    mark = {"exact": "✓", "relocated": "✓*"}.get(c.status, "✗")
    tags = [t[c.evidence_type]]
    if not c.source_id.lower().endswith(".pdf") and c.evidence_type == "primary_evidence" and c.line is not None:
        tags.append(t["data_file"])
    if c.transcription:
        tags.append(t["transcription"])
    if c.repaired:
        tags.append(t["repaired"])
    table = ""
    if c.table_ref:
        table = f"    <sub>{t['table_loc']}: {c.table_ref} · {t['raw_cells']}: {c.cells_text}</sub>  \n"
    return (
        f"  - **{t.get(c.role, c.role)}** — {format_location(c, pid)}  \n"
        f"    “{_q(c.quote)}”  \n{table}"
        f"    <sub>{mark} {CITATION_STATUS_LABELS[lang][c.status]} · {' · '.join(tags)}</sub>"
    )


def render(r: PaperReview, metrics: dict, models: dict[str, str]) -> str:
    lang = r.lang if r.lang in T else "en"
    t = T[lang]
    L: list[str] = []
    a = L.append
    a(f"# {t['title']}: {r.title}\n")
    a(f"**{t['paper_id']}:** `{r.paper_id}` · **{t['field']}:** {r.field_of_study}\n")

    a(f"## {t['s1']}\n\n{r.summary}\n")

    a(f"## {t['s2']}\n")
    for c in r.claims:
        loc = f" — _{t['stated_at']}: {format_location(c.stated_at, r.paper_id)}_" if c.stated_at else ""
        a(f"{c.number}. {c.text}{loc}")
    a("")

    a(f"## {t['s3']}\n")
    a(f"> {t['legend']}\n")
    tally = Counter(c.verdict.value for c in r.claims)
    a(f"**{t['tally']}:** " + " · ".join(f"{verdict_label(k)}: {tally.get(k, 0)}" for k in ("verified", "contradicted", "cannot_assess")) + "\n")
    for c in r.claims:
        deg = f" · ⚠ {t['degraded']} `{c.model_used}`" if c.degraded else ""
        a(f"### {t['claim']} {c.number} — **{verdict_label(c.verdict.value)}**{deg}\n")
        a(f"{c.text}\n")
        a(f"- **{t['confidence']}:** {CONFIDENCE_LABELS[lang][c.confidence.value]}")
        a(f"- **{t['reasoning']}:** {_q(c.reasoning)}")
        if c.evidence:
            a(f"- **{t['evidence']}:**")
            for e in c.evidence:
                a(_cite(e, t, lang, r.paper_id))
        else:
            a(f"- **{t['evidence']}:** {t['no_evidence']}")
        if c.notes:
            a(f"- **{t['notes']}:** " + "; ".join(c.notes))
        a("")

    a(f"## {t['s4']}\n")
    a(f"**{t['files']}:**\n")
    if r.data_files:
        for f in r.data_files:
            a(f"- `{f.path}` ({f.size_bytes:,} bytes) — {t['readable'] if f.readable else t['unreadable']}: {f.summary}")
    else:
        a(t["none_files"])
    a(f"\n**{t['repro']}:** {r.reproduction_note}\n")
    for i in r.reproduction:
        who = f"claim {i.claim_number}: " if i.claim_number else ""
        what = f"{i.description}" + (f" [{i.label}]" if i.label else "")
        nums = f" — {t['reported']}: {i.reported} · {t['obtained']}: {i.obtained or '-'}" if i.reported else ""
        extra = []
        if i.check_type == "stat_check":
            extra.append(t["stat_check"])
            if i.input_source == "data":
                extra.append(t["inputs_data"])
        elif i.status in ("reproduced", "approximate", "consistent", "minor_deviation", "mismatch") and i.reported:
            extra.append(t["recomputed"] if i.derivation == "recomputed" else t["lookup"])
        if i.retried:
            extra.append(t["retried"])
        if i.code_review == "ok":
            extra.append(t["review_ok"])
        elif i.code_review == "doubtful":
            extra.append(t["review_doubt"])
        if i.code_file:
            extra.append(f"{t['code']}: `repro/{os.path.basename(i.code_file)}`")
        a(f"- {who}{what}{nums} — **{t['repro_status'][i.status]}**" + (f" ({'; '.join(extra)})" if extra else ""))
        if i.detail:
            a(f"  - {i.detail}")
        if i.paper_citation:
            a(f"  - {t['reported_at']}: {format_location(i.paper_citation, r.paper_id)}: “{_q(i.paper_citation.quote)}”")
        seen_q: set = set()
        for e in i.evidence:
            k = (e.source_id, e.unit_id, e.quote)
            if k in seen_q:
                continue
            seen_q.add(k)
            if len(seen_q) <= 4:
                a(f"  - {t['data_used']}: {format_location(e, r.paper_id)}: `{_q(e.quote)[:160]}`")
    a("")

    a(f"## {t['s5']}\n\n### {t['s5a']}\n")
    if r.issues:
        order = {"critical": 0, "major": 1, "minor": 2, "suspected": 3}
        for n, i in enumerate(sorted(r.issues, key=lambda x: order.get(x.severity, 2)), 1):
            rel = f" — {t['related']}: " + ", ".join(f"#{x}" for x in i.related_claims) if i.related_claims else ""
            a(f"**{n}. {i.title}** ({t['severity'].get(i.severity, i.severity)}){rel}\n")
            a(f"{i.description}\n")
            for e in i.evidence:
                a(_cite(e, t, lang, r.paper_id))
            a("")
    else:
        a(t["none_issues"] + "\n")
    if r.dropped_issues:
        a(f"<sub>{t['dropped']}{r.dropped_issues}</sub>\n")
    a(f"### {t['s5b']}\n")
    if r.missing_information:
        for m in r.missing_information:
            a(f"- **{m.item}** — {t['why']}: {m.why_it_matters} ({t['expected']}: {m.where_expected})")
    else:
        a(t["none_missing"])
    a("")

    a(f"## {t['s6']}\n")
    for n, q in enumerate(r.questions_for_authors, 1):
        a(f"{n}. {q}")
    a("")

    a(f"## {t['s7']}\n")
    a(f"**{t['rec']}: {recommendation_label(r.recommendation.value)}** · **{t['conf']}:** {CONFIDENCE_LABELS[lang][r.confidence.value]}\n")
    a(f"{t['rationale']}: {r.rationale}\n")
    if "assess" in r.degraded_parts:
        a(f"> ⚠ {t['degraded_rec']}\n")

    tot = metrics["totals"]
    a(f"## {t['annex']}\n")
    a(f"- **{t['models']}:** " + ", ".join(f"{k}: `{v}`" for k, v in models.items()))
    a(f"- **{t['time']}:** {tot['wall_seconds']} s · **{t['calls']}:** {tot['model_calls']} ({t['cached']}: {tot['cache_hits']})")
    a(f"- **{t['tokens']}:** in {tot['input_tokens']:,} ({tot.get('provider_cached_input_tokens', 0):,} from the provider's context cache) / out {tot['output_tokens']:,} · **{t['cost']}:** ${tot['cost_usd']:.4f} (uncached equivalent: ${tot['cost_if_uncached_usd']:.4f})")
    ct = metrics.get("citations", {})
    if ct:
        a(f"- **{t['cits']}:** {ct.get('citations_checked', 0)} {t['checked']} · {ct.get('citations_exact', 0)} {t['exact_n']} · "
          f"{ct.get('citations_relocated', 0)} {t['reloc_n']} · {ct.get('citations_repaired', 0)} {t['rep_n']} (incl.) · {ct.get('citations_discarded', 0)} {t['disc_n']}")
    a(f"- **{t['sources']}:** " + ", ".join(f"`{s}`" for s in r.sources))
    if r.degraded_parts:
        a(f"- **{t['degr_annex']}:** " + "; ".join(f"{k}: `{v}`" for k, v in r.degraded_parts.items()))
    if r.warnings:
        a(f"- **{t['warnings']}:** " + "; ".join(r.warnings))
    a("")
    return "\n".join(L)
