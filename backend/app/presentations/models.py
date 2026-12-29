from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, ValidationError, field_validator
from pydantic.json_schema import SkipJsonSchema


class Model(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)


class Rule(Model):
    id: str
    group: str
    requirement: str
    correct: str
    incorrect: str
    scope: Literal['slide', 'deck'] = 'deck'
    kind: Literal['requirement', 'recommendation'] = 'requirement'
    severity: Literal['major', 'minor'] = 'major'
    weight: float = Field(default=1, gt=0)
    guidance: list[str] = Field(default_factory=list)
    verifyPass: bool = False


class Evidence(Model):
    slideNumber: int = Field(ge=1)
    source: Literal['text', 'image']
    blockId: str | None = None
    quote: str = ''
    bbox: list[float] | None = Field(
        default=None, min_length=4, max_length=4,
        description='[x0,y0,x1,y1] from top left. For model image evidence use raster_px and the given imageId.',
    )
    coordinateSpace: str | None = Field(
        default=None, description='raster_px in model image evidence; pdf_points in validated stored evidence.',
    )
    imageId: str | None = Field(default=None, description='Exact imageId given for this slide in the input.')
    observation: str = ''
    blockIds: SkipJsonSchema[list[str] | None] = None
    recovery: SkipJsonSchema[Literal['normalized_text', 'adjacent_text_blocks'] | None] = None


class Fact(Model):
    kind: Literal['task', 'method', 'result', 'metric', 'experiment', 'abbreviation',
                  'limitation', 'claim', 'comparison', 'conclusion']
    value: str = Field(min_length=1, max_length=4000)
    evidence: list[Evidence] = Field(min_length=1, max_length=20)

    @field_validator('kind', mode='before')
    @classmethod
    def normalize_kind(cls, value):
        # Real model responses used these precise semantic aliases. Normalize
        # only known aliases; arbitrary labels and invalid evidence still fail.
        return {'problem': 'task', 'tool': 'method'}.get(value, value) if isinstance(value, str) else value


class SlideAnalysis(Model):
    title: str = Field(max_length=300)
    types: list[str] = Field(default_factory=list, max_length=10)
    description: str = Field(max_length=2400)
    facts: list[Fact] = Field(default_factory=list, max_length=20)


class Section(Model):
    title: str
    slideNumbers: list[int] = Field(min_length=1)


class Structure(Model):
    sections: list[Section]


class Candidate(Model):
    ruleId: str
    status: Literal['pass', 'violation', 'uncertain', 'not_applicable']
    explanation: str = Field(min_length=1, max_length=5000)
    evidence: list[Evidence] = Field(default_factory=list, max_length=30)
    rootCause: str = Field(default='', max_length=300)
    basis: Literal['observed', 'absence'] = 'observed'


class CheckResponse(Model):
    results: list[Candidate]


class Verification(Model):
    verdict: Literal['confirmed', 'rejected', 'uncertain']
    reason: str = Field(min_length=1, max_length=3000)
    correction: Candidate | None = None


class NumericRow(Model):
    label: str
    values: list[float | None] = Field(min_length=1, max_length=20)


class NumericTable(Model):
    metric: str
    columns: list[str] = Field(min_length=1, max_length=20)
    rows: list[NumericRow] = Field(min_length=1, max_length=100)
    higherIsBetter: bool = True
    evidence: list[Evidence] = Field(min_length=1, max_length=8)


class NumericAudit(Model):
    metric: str
    columns: list[str]
    rows: list[NumericRow]
    completeRows: list[str]
    excludedRows: list[str]
    means: dict[str, float]
    wins: dict[str, int]
    higherIsBetter: bool
    evidence: list[Evidence]


class VisualObservation(Model):
    slideNumber: int = Field(ge=1)
    relation: Literal['supports', 'contradicts', 'neutral', 'unclear']
    explanation: str = Field(min_length=1, max_length=2500)
    evidence: list[Evidence] = Field(default_factory=list, max_length=8)
    numericTables: list[NumericTable] = Field(default_factory=list, max_length=3)

    @field_validator('numericTables', mode='before')
    @classmethod
    def keep_valid_optional_tables(cls, value):
        # Optional arithmetic must not discard an otherwise usable source scan.
        if not isinstance(value, list):
            return []
        tables = []
        for item in value[:3]:
            try:
                tables.append(NumericTable.model_validate(item))
            except (ValidationError, TypeError):
                continue
        return tables


class VisualReviewBatch(Model):
    observations: list[VisualObservation] = Field(min_length=1, max_length=6)
    _received: dict[int, int] | None = PrivateAttr(default=None)


class Summary(Model):
    text: str = Field(min_length=1, max_length=8000)


class TextSpan(Model):
    text: str
    font: str
    size: float
    bbox: list[float] = Field(min_length=4, max_length=4)


class TextBlock(Model):
    id: str
    text: str
    bbox: list[float] = Field(min_length=4, max_length=4)
    spans: list[TextSpan]


class SlideImage(Model):
    path: str
    mimeType: Literal['image/png']
    width: int = Field(gt=0)
    height: int = Field(gt=0)
    sha256: str | None = Field(default=None, pattern=r'^[a-f0-9]{64}$')


class SlideSnapshot(Model):
    number: int = Field(ge=1)
    width: float = Field(gt=0)
    height: float = Field(gt=0)
    text: str
    textBlocks: list[TextBlock]
    image: SlideImage
    textExtraction: Literal['native', 'image_only']


class PresentationSource(Model):
    name: str
    sha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    size: int = Field(gt=0)
    format: Literal['pdf']


class PresentationSnapshot(Model):
    schemaVersion: Literal[1] = 1
    source: PresentationSource
    slides: list[SlideSnapshot] = Field(min_length=1)


class CriteriaProfile(Model):
    id: str
    label: str
    source: str
    revision: str
    policyRevision: str | None = None
    rules: list[Rule]


class CheckCoverage(Model):
    complete: bool
    slideNumbers: list[int]


class VisualSlideOutcome(Model):
    slideNumber: int
    imageId: str | None = None
    received: int
    outcome: Literal['supports', 'contradicts', 'neutral', 'unclear', 'missing', 'invalid']
    reason: str | None = None


class VisualBatchAudit(Model):
    id: str
    retryOf: str | None = None
    slides: list[VisualSlideOutcome]
    unexpectedSlideNumbers: list[int] = Field(default_factory=list)


class VisualAnalysisAudit(Model):
    sourceSha256: str
    version: str
    complete: bool
    reused: list[VisualSlideOutcome] = Field(default_factory=list)
    batches: list[VisualBatchAudit] = Field(default_factory=list)


class VerificationResult(Model):
    verdict: Literal['confirmed', 'rejected', 'uncertain']
    reasons: list[str]
    imageSlideNumbers: list[int]
    imageCoverageComplete: bool = True
    imageNotes: list[VisualObservation] = Field(default_factory=list)
    numericAudits: list[NumericAudit] = Field(default_factory=list)
    sourceObservationsReused: bool = False
    visualAnalysis: VisualAnalysisAudit | None = None


class ReviewDecision(Model):
    assessment: Candidate
    verification: VerificationResult
    correction: Candidate | None = None
    action: str
    validationErrors: list[str] = Field(default_factory=list)
    finalStatus: Literal['pass', 'violation', 'uncertain', 'not_applicable', 'not_checked']
    modelVerdict: Literal['confirmed', 'rejected', 'uncertain'] | None = None


class ReviewStageUsage(Model):
    calls: int
    requests: int
    estimatedInputTokens: int
    requestDurationMs: int
    promptTokens: int | None = None
    completionTokens: int | None = None
    tokenMeasurements: int = 0
    costUsd: float | None = None
    costMeasurements: int = 0
    cachedPromptTokens: int | None = None
    cacheMeasurements: int = 0


class ReviewAudit(Model):
    mode: Literal['full', 'selective']
    reason: str
    initialStatus: Literal['pass', 'violation', 'uncertain', 'not_applicable', 'not_checked']
    statusBeforeReview: Literal['pass', 'violation', 'uncertain', 'not_applicable', 'not_checked']
    finalStatus: Literal['pass', 'violation', 'uncertain', 'not_applicable', 'not_checked']
    called: bool
    usage: dict[str, ReviewStageUsage]


class AdditionalFinding(Model):
    id: str
    explanation: str
    evidence: list[Evidence]
    status: Literal['violation', 'recommendation', 'uncertain'] | None = None


class CheckResult(Model):
    id: str
    ruleId: str
    scope: Literal['slide', 'deck']
    slideNumbers: list[int]
    status: Literal['pass', 'violation', 'uncertain', 'not_applicable', 'not_checked']
    kind: Literal['requirement', 'recommendation']
    severity: Literal['major', 'minor']
    weight: float
    explanation: str
    evidence: list[Evidence]
    evidenceStatus: Literal['source_linked', 'unverified', 'confirmed', 'rejected', 'uncertain']
    validationErrors: list[str]
    rootCause: str
    basis: Literal['observed', 'absence']
    coverage: CheckCoverage
    verification: VerificationResult | None = None
    initialAssessment: Candidate | None = None
    reviewHistory: list[VerificationResult] = Field(default_factory=list)
    reviewDecisions: list[ReviewDecision] = Field(default_factory=list)
    technicalStatus: Literal['complete', 'incomplete'] | None = None
    technicalReasons: list[str] = Field(default_factory=list)
    uncertaintyReasons: list[Literal['technical_error', 'invalid_evidence', 'insufficient_evidence',
                                     'semantic_disagreement', 'model_uncertainty']] = Field(default_factory=list)
    conflictIds: list[str] = Field(default_factory=list)
    reviewAudit: ReviewAudit | None = None
    additionalFindings: list[AdditionalFinding] | None = None
    primaryFindingId: str | None = None


class LayoutMetrics(Model):
    characters: int
    textBlocks: int
    minFontSizePt: float | None = None
    medianFontSizePt: float | None = None


class SlideResult(Model):
    number: int
    analysis: SlideAnalysis | None
    layout: LayoutMetrics
    checkIds: list[str]


class SharedFact(Fact):
    id: str
    validation: Literal['source_linked']


class FactStore(Model):
    schemaVersion: Literal[1] = 1
    facts: list[SharedFact]


class PlannedCheck(Model):
    ruleId: str
    scope: Literal['slide', 'deck']
    slideNumbers: list[int]


class IssueGroup(Model):
    ruleId: str
    kind: Literal['requirement', 'recommendation']
    severity: Literal['major', 'minor']
    title: str
    findingIds: list[str]
    slideNumbers: list[int]


class ScoreRange(Model):
    lower: int = Field(ge=0, le=100)
    upper: int = Field(ge=0, le=100)
    assumption: Literal['resolved_checks_unchanged'] = 'resolved_checks_unchanged'


class Completion(Model):
    technicalComplete: bool
    technicalCoverage: float = Field(ge=0, le=1)
    contentDeterminate: bool
    contentCoverage: float = Field(ge=0, le=1)
    technicalCheckIds: list[str]
    uncertainCheckIds: list[str]
    conflictCheckIds: list[str]
    incompleteStages: list[str]


class ConsistencyConflict(Model):
    id: str
    code: Literal['absence_vs_source'] = 'absence_vs_source'
    status: Literal['needs_review'] = 'needs_review'
    checkIds: list[str]
    slideNumbers: list[int]
    factIds: list[str]
    message: str


class Score(Model):
    value: int | None = Field(ge=0, le=100)
    scale: Literal[100]
    coverage: float = Field(ge=0, le=1)
    requirementCoverage: float = Field(default=0, ge=0, le=1)
    complete: bool
    counts: dict[str, int]
    plannedChecks: int
    policy: str
    range: ScoreRange | None = None
    blockedReasons: list[str] = Field(default_factory=list)


class Diagnostic(Model):
    stage: str
    type: str
    httpStatus: int | None = None
    code: str | None = None
    message: str | None = None
    fields: list[str] = Field(default_factory=list)
    slideNumbers: list[int] = Field(default_factory=list)
    category: Literal['provider_api', 'transport', 'timeout', 'invalid_response', 'parse_error',
                      'schema_validation', 'internal_error', 'missing_data'] | None = None
    checkId: str | None = None
    ruleIds: list[str] = Field(default_factory=list)
    recovered: bool | None = None


class Engine(Model):
    name: str
    version: str


class PresentationRun(Model):
    jobId: str | None = None
    attempt: int | None = None
    wallTimeMs: int = Field(ge=0)
    pipelineRevision: str
    promptHashes: dict[str, str]
    imageSize: int
    concurrency: int
    timeoutSeconds: int


class PresentationResult(Model):
    revisionPlan: dict | None = None
    schemaVersion: Literal[1] = 1
    engine: Engine
    createdAt: str
    outcome: Literal['completed', 'partial']
    provider: str
    model: str
    language: Literal['ru', 'en']
    criteria: CriteriaProfile
    snapshot: PresentationSnapshot
    slides: list[SlideResult]
    structure: list[Section]
    factStore: FactStore
    plan: list[PlannedCheck]
    checks: list[CheckResult]
    issueGroups: list[IssueGroup]
    score: Score
    summary: str
    summaryStatus: Literal['generated', 'fallback']
    diagnostics: list[Diagnostic]
    usage: dict[str, int | float]
    completion: Completion | None = None
    conflicts: list[ConsistencyConflict] = Field(default_factory=list)
    reviewerMode: Literal['full', 'selective'] | None = None
    run: PresentationRun | None = None
