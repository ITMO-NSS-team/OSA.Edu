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
  ok: boolean;
  error: string | null;
  provider: string;
  model: string;
  maxFileSizeMb: number;
  maxPages: number;
  timeoutSeconds: number;
  profiles: PresentationProfile[];
}
export interface PresentationJob {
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
  language: "ru" | "en";
  profile: Pick<PresentationProfile, "id" | "label" | "revision">;
  resultAvailable: boolean;
  snapshotAvailable: boolean;
}
export interface PresentationEvidence {
  slideNumber: number;
  source: "text" | "image";
  blockId?: string;
  quote: string;
  bbox?: number[];
  observation: string;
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
  verification?: { verdict: string; reasons: string[] };
  initialAssessment?: { status: string; explanation: string };
}
export interface PresentationResult {
  schemaVersion: 1;
  outcome: "completed" | "partial";
  criteria: PresentationProfile;
  snapshot: { slides: { number: number; width: number; height: number; text: string; textExtraction: string }[] };
  slides: { number: number; analysis: { title: string; description: string; types: string[] } | null }[];
  structure: { title: string; slideNumbers: number[] }[];
  checks: PresentationCheck[];
  score: { value: number | null; coverage: number; requirementCoverage?: number; plannedChecks: number; counts: Record<string, number> };
  summary: string;
  summaryStatus: "generated" | "fallback";
  diagnostics: { stage: string; type: string; httpStatus?: number; code?: string; message?: string }[];
}
