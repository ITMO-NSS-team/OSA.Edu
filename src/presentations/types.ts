export interface PresentationRule {
  id: string;
  group: string;
  requirement: string;
  correct: string;
  incorrect: string;
  scope: "slide" | "deck";
  kind: "requirement" | "recommendation";
  severity: "major" | "minor";
  weight: number;
}
export interface PresentationProfile {
  id: string;
  label: string;
  source: string;
  revision: string;
  rules: PresentationRule[];
}
export interface PresentationRuntime {
  candidateModel?: string | null;
  candidateOcr?: boolean;
  ok: boolean;
  error: string | null;
  provider: string;
  model: string;
  models: { id: string; label: string }[];
  reviewerMode: "full" | "selective";
  legacyReviewerMode?: "full" | "selective";
  pipelineRevision: string;
  maxFileSizeMb: number;
  maxPages: number;
  timeoutSeconds: number;
  profiles: PresentationProfile[];
}
export interface PresentationJob {
  candidate?: boolean;
  id: string;
  originalName: string;
  size: number;
  pageCount: number;
  status: "queued" | "running" | "completed" | "partial" | "failed";
  createdAt: string;
  updatedAt: string;
  startedAt: string | null;
  finishedAt: string | null;
  attempts: number;
  progress: number;
  progressMessage: string;
  error: string | null;
  provider: string;
  model: string;
  reviewerMode?: "full" | "selective" | null;
  language: "ru" | "en";
  profile: Pick<PresentationProfile, "id" | "label" | "revision">;
  resultAvailable: boolean;
  snapshotAvailable: boolean;
}
export interface PresentationEvidence {
  slideNumber: number;
  source: "text" | "image";
  blockId?: string;
  blockIds?: string[];
  recovery?: "normalized_text" | "adjacent_text_blocks";
  quote: string;
  bbox?: number[];
  observation: string;
}
export interface PresentationVisualSlideOutcome {
  slideNumber: number;
  imageId?: string;
  received: number;
  outcome: "supports" | "contradicts" | "neutral" | "unclear" | "missing" | "invalid";
  reason?: string;
}
export interface PresentationCheck {
  id: string;
  ruleId: string;
  scope: "slide" | "deck";
  slideNumbers: number[];
  status: "pass" | "violation" | "uncertain" | "not_applicable" | "not_checked";
  kind: "requirement" | "recommendation";
  severity: "major" | "minor";
  explanation: string;
  evidence: PresentationEvidence[];
  evidenceStatus: string;
  validationErrors: string[];
  verification?: {
    verdict: string;
    reasons: string[];
    visualAnalysis?: {
      sourceSha256: string;
      version: string;
      complete: boolean;
      reused: PresentationVisualSlideOutcome[];
      batches: { id: string; retryOf?: string; slides: PresentationVisualSlideOutcome[];
        unexpectedSlideNumbers: number[] }[];
    };
  };
  initialAssessment?: { status: string; explanation: string };
  reviewDecisions?: { assessment: { status: string; explanation: string }; correction?: { status: string; explanation: string };
    action: string; finalStatus: string; validationErrors: string[] }[];
  technicalStatus?: "complete" | "incomplete";
  technicalReasons?: string[];
  uncertaintyReasons?: ("technical_error" | "invalid_evidence" | "insufficient_evidence" | "semantic_disagreement" | "model_uncertainty")[];
  conflictIds?: string[];
}
export interface RevisionCard {
  section: "fix" | "advice" | "review" | "missing";
  title: string;
  rules: string[];
  targets: number[];
  sources: number[];
  notes: string[];
  items: RevisionItem[];
  repeats: PresentationEvidence[];
  details?: RevisionItem[];
}
export interface RevisionItem {
  supplements?: RevisionItem[];
  id: string;
  rule: string;
  status: string;
  text: string;
  targets: number[];
  evidence: PresentationEvidence[];
}
export interface PresentationResult {
  revisionPlan?: { version?: string; warnings?: string[]; incomplete: boolean; cards: RevisionCard[] };
  schemaVersion: 1;
  outcome: "completed" | "partial";
  criteria: PresentationProfile;
  snapshot: { slides: { number: number; width: number; height: number; text: string; textExtraction: string }[] };
  slides: { number: number; analysis: { title: string; description: string; types: string[] } | null }[];
  structure: { title: string; slideNumbers: number[] }[];
  checks: PresentationCheck[];
  completion?: { technicalComplete: boolean; technicalCoverage: number; contentDeterminate: boolean;
    contentCoverage: number; technicalCheckIds: string[]; uncertainCheckIds: string[]; conflictCheckIds: string[]; incompleteStages: string[] };
  conflicts?: { id: string; code: string; status: "needs_review"; checkIds: string[]; slideNumbers: number[]; factIds: string[]; message: string }[];
  score: { complete?: boolean; range?: { lower: number; upper: number; assumption: string }; blockedReasons?: string[]; value: number | null; coverage: number; requirementCoverage?: number; plannedChecks: number; counts: Record<string, number> };
  summary: string;
  summaryStatus: "generated" | "fallback";
  diagnostics: { stage: string; type: string; httpStatus?: number; code?: string; message?: string;
    category?: "provider_api" | "transport" | "timeout" | "invalid_response" | "parse_error" | "schema_validation" | "internal_error" | "missing_data";
    checkId?: string; ruleIds?: string[]; slideNumbers?: number[]; fields?: string[]; recovered?: boolean }[];
}
