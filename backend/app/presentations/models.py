from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator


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
    # PDF points, top-left origin, in the displayed (rotation-normalized) slide.
    bbox: list[float] | None = Field(default=None, min_length=4, max_length=4)
    observation: str = ''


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


class VerificationResult(Model):
    verdict: Literal['confirmed', 'rejected', 'uncertain']
    reasons: list[str]
    imageSlideNumbers: list[int]
    imageCoverageComplete: bool = True
    imageNotes: list[VisualObservation] = Field(default_factory=list)
    numericAudits: list[NumericAudit] = Field(default_factory=list)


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


class LayoutMetrics(Model):
    characters: int
    textBlocks: int
    minFontSizePt: float | None
    medianFontSizePt: float | None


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


class Score(Model):
    value: int | None = Field(ge=0, le=100)
    scale: Literal[100]
    coverage: float = Field(ge=0, le=1)
    requirementCoverage: float = Field(default=0, ge=0, le=1)
    complete: bool
    counts: dict[str, int]
    plannedChecks: int
    policy: str


class Diagnostic(Model):
    stage: str
    type: str
    httpStatus: int | None = None
    code: str | None = None
    message: str | None = None
    fields: list[str] = Field(default_factory=list)
    slideNumbers: list[int] = Field(default_factory=list)


class Engine(Model):
    name: str
    version: str


class PresentationResult(Model):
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
