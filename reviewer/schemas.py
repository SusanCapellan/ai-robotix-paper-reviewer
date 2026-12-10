"""Esquemas pydantic.

Dos grupos:
  * `Llm*`  -> lo que se le pide al modelo (JSON estructurado).
  * resto   -> resultados internos ya validados por código.
"""
from __future__ import annotations

from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field


class Verdict(str, Enum):
    VERIFIED = "verified"
    CONTRADICTED = "contradicted"
    CANNOT_ASSESS = "cannot_assess"


class Recommendation(str, Enum):
    ACCEPT = "accept"
    MINOR = "minor_revision"
    MAJOR = "major_revision"
    REJECT = "reject"


class Level(str, Enum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


# ------------------------------------------------------------------ salidas del modelo -------
class LlmCitation(BaseModel):
    source_id: str = Field(description="Exact source id as shown in the === SOURCE ... === header, e.g. 'paper.pdf'.")
    unit_id: str = Field(description="Exact unit tag as shown in square brackets, e.g. 'p3.b12' or 'L45'.")
    quote: str = Field(description="Verbatim, contiguous text copied from that unit. No ellipses, no paraphrase.")
    role: Literal["supports", "contradicts", "qualifies", "context"]
    column: str = Field(default="", description="ONLY when the quote is a table row/cell: the exact column header the cited value sits under (e.g. 'With genotype score'). Empty otherwise.")


class LlmClaim(BaseModel):
    text: str = Field(description="Self-contained statement of the claim, close to the authors' wording.")
    kind: Literal["quantitative", "qualitative", "methodological"]
    stated_at: LlmCitation = Field(description="Where the paper itself states the claim (role='context').")
    in_abstract_or_conclusion: bool = Field(default=False, description="True if the paper states this claim in its abstract or conclusions/discussion summary.")
    trivial: bool = Field(default=False, description="True for descriptive or housekeeping statements (cohort description, where the data are, how many files) that are not a scientific result or conclusion.")
    data_files: list[str] = Field(default_factory=list, description="Source ids (as in the === SOURCE headers) of PROVIDED data files whose contents would allow re-computing or checking this claim. Empty if none.")


class LlmLinkedClaims(BaseModel):
    claims: list[LlmClaim]


class LlmExtraction(BaseModel):
    title: str
    field_of_study: str
    summary: str = Field(description="Neutral summary of the paper, at most 150 words.")
    claims: list[LlmClaim]


class LlmNumericGap(BaseModel):
    claimed_text: str = Field(description="The number as written in the CLAIM, e.g. '4'.")
    observed_text: str = Field(description="The differing number as written in the paper, e.g. '4.1'.")
    relation: Literal["at_most", "at_least", "approx", "equal"] = Field(description="How the claim relates to its number: 'at most X', 'at least X', 'about X', or equals X.")


class LlmVerdict(BaseModel):
    verdict: Verdict
    reasoning: str = Field(description="At most ~120 words: what was compared with what, and why this verdict.")
    evidence: list[LlmCitation]
    confidence: Level
    numeric_gap: LlmNumericGap | None = Field(default=None, description="Fill this when (and only when) the verdict is Contradicted because ONE number in the paper differs from ONE number in the claim.")
    conflict: Literal["direct", "inference", "none"] = Field(default="none", description="Only for Contradicted. 'direct' = a quote states the OPPOSITE number or statement outright. 'inference' = the conflict is derived by reasoning (an internal tension between abstract and results, a result that implies something different, an omission). Use 'none' when the verdict is not Contradicted.")


class LlmClaimVerdict(LlmVerdict):
    claim_number: int


class LlmBatchVerdicts(BaseModel):
    verdicts: list[LlmClaimVerdict]


class LlmIssue(BaseModel):
    title: str
    description: str
    severity: Literal["major", "minor"]
    related_claims: list[int] = Field(description="Claim numbers affected (may be empty).")
    evidence: list[LlmCitation]


class LlmIssueCheck(BaseModel):
    index: int = Field(description="Number of the issue, as given in the prompt.")
    shows_problem: bool = Field(description="True ONLY if the quotes listed for that issue, read on their own, literally show the problem described in its title (for an inconsistency: BOTH conflicting statements are quoted).")
    reason: str = Field(description="One sentence: what the quotes show, or what is missing from them.")


class LlmIssueChecks(BaseModel):
    checks: list[LlmIssueCheck]


class LlmRewrittenQuestions(BaseModel):
    questions: list[str] = Field(description="One entry per input question, same order. Empty string if it cannot be asked without the figure.")


class LlmMissing(BaseModel):
    item: str = Field(description="What information is absent from the provided files.")
    why_it_matters: str
    where_expected: str = Field(description="Where a reader would expect to find it (section, table, supplement...).")


class LlmAssessment(BaseModel):
    documented_issues: list[LlmIssue]
    missing_information: list[LlmMissing]
    questions_for_authors: list[str]
    recommendation: Recommendation
    confidence: Level
    rationale: str


class LlmTarget(BaseModel):
    label: str = Field(description="Short unique key (snake_case) the script uses for this number in its output.")
    reported_text: str = Field(description="The number exactly as the authors print it, e.g. '0.85', '1.52', '4.1%', '<0.001', '12,345'.")
    comparison: Literal["approx", "less_than", "greater_than"] = Field(
        description="'approx' for a point value (compared within the rounding of reported_text); 'less_than' for '<x' reports; 'greater_than' for '>x'.")
    derivation: Literal["recomputed", "lookup"] = Field(
        description="'recomputed' if the script CALCULATES the number from data (counts, rates, CIs, tests, models...). 'lookup' if it merely reads the same number from a data file.")
    paper_citation: LlmCitation = Field(description="Verbatim quote from the paper where the authors report this number (role='context').")


class LlmAnalysis(BaseModel):
    claim_number: int
    title: str
    covers_claim_fully: bool = Field(description="True only if reproducing these targets would settle the WHOLE claim, not just a part.")
    data_files: list[str] = Field(description="Relative paths (exactly as listed) of the provided files the script reads.")
    code: str = Field(description="Complete Python script. See the rules in the task.")
    targets: list[LlmTarget]


class LlmRepairItem(BaseModel):
    index: int
    unit_id: str
    quote: str = Field(description="Verbatim text copied from the given block(s); empty string if none of the blocks contains the evidence.")


class LlmRepair(BaseModel):
    citations: list[LlmRepairItem]


class LlmRelInput(BaseModel):
    name: str = Field(description="Role of the number in the relation (see the allowed names for the kind).")
    text: str = Field(description="The number exactly as printed in the paper, e.g. '34.5', '1,208', '0.85'.")
    citation: LlmCitation = Field(description="Verbatim quote containing this number (role='context').")


class LlmRelation(BaseModel):
    claim_number: int
    kind: Literal["proportion", "or_2x2", "est_ci_p", "sum", "percent_sum", "difference", "ratio", "mean_diff", "group_trend"]
    description: str
    scale: Literal["ratio", "difference"] = Field(default="ratio", description="Only for est_ci_p: 'ratio' for OR/RR/HR (log scale), 'difference' for means/risk differences.")
    exact_relation: bool = Field(description="True only if, by the paper's own description, the reported number is computed directly from exactly these inputs (crude/unadjusted, same population). False if adjustment or other inputs may be involved.")
    relevance: Literal["direct", "context"] = Field(default="direct", description="'direct' ONLY if this check tests the specific statement of the claim; 'context' if it checks something else (e.g. sample sizes or percentages of a different quantity).")
    reported_is_adjusted: bool = Field(default=False, description="True if the paper says the reported number is adjusted (covariates / model-based), so exact equality with a crude recomputation from counts is NOT expected.")
    inputs: list[LlmRelInput]
    reported: list[LlmRelInput]


class LlmNotReproducible(BaseModel):
    claim_number: int
    reason: str = Field(description="Concrete reason: which data/variable/method/library is missing or why it cannot be redone.")


class LlmReproPlan(BaseModel):
    analyses: list[LlmAnalysis]
    not_reproducible: list[LlmNotReproducible]
    statistical_checks: list[LlmRelation] = Field(default_factory=list)


class LlmFixedCode(BaseModel):
    diagnosis: str
    code: str


class LlmCodeReviewItem(BaseModel):
    index: int
    code_correct: bool
    concerns: str
    confidence: Level


class LlmCodeReviewBatch(BaseModel):
    reviews: list[LlmCodeReviewItem]


class LlmRelationVerdict(BaseModel):
    index: int
    mapping_correct: bool = Field(description="True only if every input has exactly the meaning the relation needs AND the paper states the reported number is exactly that quantity (not a complement, bound, approximation or adjusted estimate).")
    concern: str
    confidence: Level


class LlmRelationReview(BaseModel):
    verdicts: list[LlmRelationVerdict]


class LlmCodeReview(BaseModel):
    code_correct: bool = Field(description="True only if the code faithfully implements the analysis the authors describe, on the right data/columns/units.")
    concerns: str
    confidence: Level


# ------------------------------------------------------------------ resultados validados -----
class CheckedCitation(BaseModel):
    source_id: str
    unit_id: str
    page: int | None = None
    line: int | None = None
    section: str | None = None
    element: str | None = None     # "Table 2", "Figure 1"... si el bloque es un pie de tabla/figura
    quote: str
    role: str
    status: Literal["exact", "relocated", "invalid"]
    evidence_type: Literal["author_statement", "primary_evidence"] = "author_statement"
    transcription: bool = False    # archivo de datos que solo transcribe números impresos en el paper
    table_ref: str | None = None   # 'Table 3, row \'Odds ratio\', column \'With genotype score\'' (tabla y fila las comprueba el código)
    cells_text: str | None = None  # celdas crudas del bloque de tabla del PDF, separadas por ' | ' ('—' = celda vacía)
    repaired: bool = False         # la cita falló, el modelo la volvió a citar y el código la revalidó

    @property
    def ok(self) -> bool:
        return self.status != "invalid"


class ClaimResult(BaseModel):
    number: int
    text: str
    kind: str
    stated_at: CheckedCitation | None = None
    verdict: Verdict = Verdict.CANNOT_ASSESS
    reasoning: str = ""
    evidence: list[CheckedCitation] = []
    confidence: Level = Level.LOW
    notes: list[str] = []          # p. ej. "degradado por falta de cita válida"
    data_files: list[str] = []     # archivos de datos que permiten recalcular/comprobar esta afirmación
    capped_from: Level | None = None  # confianza original si se limitó a Medium por falta de evidencia primaria
    recomputed: bool = False       # al menos un recálculo real (no solo coherencia) coincide con lo reportado
    deviation: str | None = None   # desviación menor entre un recálculo y lo reportado (no cambia el veredicto)
    imprecision: str | None = None # diferencia explicable por el redondeo del número de la afirmación
    conflict: str = "none"         # solo Contradicted: 'direct' (número/texto opuesto explícito) o 'inference' (tensión interna o razonamiento)
    degraded: bool = False         # el veredicto lo emitió un modelo de reserva (no el principal)
    model_used: str = ""


class IssueResult(BaseModel):
    title: str
    description: str
    severity: str
    related_claims: list[int]
    evidence: list[CheckedCitation]


class ReproductionItem(BaseModel):
    """Resultado de intentar rehacer un número reportado con los datos del paper.

    reproduced   -> RECÁLCULO real que coincide dentro de la tolerancia
    minor_deviation -> fuera del redondeo pero dentro de la tolerancia configurable: NO cambia el veredicto
    approximate  -> recálculo APROXIMADO (ignora clustering/ajustes): informativo, no cuenta como reproducido
    consistent   -> comprobación de coherencia (suma, orden de un IC, lectura del mismo número en un archivo): no es un recálculo
    recomputed_only -> recalculado de verdad desde los datos, pero el valor reportado es ajustado: informativo, no decide veredictos
    mismatch     -> NO coincide y la revisión del código lo considera correcto (base para 'Contradicted')
    inconclusive -> no coincide / falló, pero el código es dudoso o la ejecución no fue limpia
    not_run      -> no se intentó (sin datos, no reproducible, presupuesto agotado...)
    """
    claim_number: int | None = None
    label: str = ""
    description: str
    status: Literal["reproduced", "approximate", "consistent", "minor_deviation", "mismatch", "inconclusive", "not_run", "recomputed_only"]
    reported: str = ""
    obtained: str = ""
    detail: str = ""
    covers_claim_fully: bool = False
    relevance: str = "direct"                # direct | context (el chequeo no prueba la afirmación misma)
    derivation: str = "recomputed"
    check_type: str = "analysis"            # analysis (script en sandbox) | stat_check (comprobación determinista)
    input_source: str = "paper"             # de dónde salen los números de entrada: paper | data (archivo de datos)
    reported_is_adjusted: bool = False      # el valor reportado es ajustado: no se espera igualdad con el recálculo crudo
    code_file: str | None = None
    retried: bool = False
    code_review: str = "not_reviewed"      # ok | doubtful | not_reviewed
    seconds: float = 0.0
    paper_citation: CheckedCitation | None = None
    evidence: list[CheckedCitation] = []   # celdas/líneas de los archivos de datos realmente usadas


class DataFileInfo(BaseModel):
    path: str
    size_bytes: int
    readable: bool
    summary: str
    transcription_of_paper: bool = False


class PaperReview(BaseModel):
    paper_id: str
    title: str
    field_of_study: str
    summary: str
    lang: str
    claims: list[ClaimResult]
    data_files: list[DataFileInfo]
    reproduction: list[ReproductionItem]
    reproduction_note: str
    issues: list[IssueResult]
    dropped_issues: int = 0
    missing_information: list[LlmMissing]
    questions_for_authors: list[str]
    recommendation: Recommendation
    confidence: Level
    rationale: str
    sources: list[str]
    warnings: list[str] = []
    degraded_parts: dict[str, str] = {}   # etapa -> modelos de reserva usados (resultado degradado)


class LlmCrossFinding(BaseModel):
    papers: list[str] = Field(description="Paper ids (exactly as listed) involved.")
    claims: list[str] = Field(description="Claim references like '01_x#3' (paper id # claim number) that support this observation.")
    description: str


class LlmCollection(BaseModel):
    contradictions: list[LlmCrossFinding] = Field(description="Claims of DIFFERENT papers that conflict with each other, based ONLY on the claim lists given.")
    shared_data: list[LlmCrossFinding] = Field(description="Papers that appear to rely on the same underlying data/cohort/dataset, based ONLY on the information given.")
    additional_tests: list[str] = Field(description="Concrete additional analyses or evidence that would resolve open points across the collection.")
