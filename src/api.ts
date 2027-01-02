import type {
  CheckProfile,
  Health,
  Job,
  LiteratureJob,
  LanguageJob,
  LanguageResult,
  NormControlJob,
  NormControlServerStatus,
  ReproducibilityJob,
  ReproducibilityLog,
  ReproducibilityPreflight,
  ReproducibilityStatus,
  RepositoryQualityJob,
  RepositoryQualityLog,
  RepositoryQualityPreflight,
  RepositoryQualityStatus,
  Rule,
  StructureDetails,
  VideoAnalysisJob,
  VideoAnalysisResult,
  VideoAnalysisRuntime,
} from "./types";
import type { PresentationJob, PresentationResult, PresentationRuntime } from "./presentations/types";

const API = (
  import.meta.env.VITE_API_BASE_URL?.trim() || "http://127.0.0.1:8787"
).replace(/\/+$/, "");
async function request<T>(url: string, options?: RequestInit): Promise<T> {
  const response = await fetch(`${API}${url}`, options);
  const body =
    response.status === 204 ? null : await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = body as { error?: string; detail?: unknown };
    throw new Error(error?.error || (typeof error?.detail === "string" ? error.detail : "Ошибка API."));
  }
  return body as T;
}

export const api = {
  presentationStatus: (signal?: AbortSignal) => request<PresentationRuntime>("/api/presentations/status", { signal }),
  presentationJobs: (offset = 0, signal?: AbortSignal) => request<PresentationJob[]>(`/api/presentations/jobs?limit=50&offset=${offset}`, { signal }),
  presentationJob: (id: string, signal?: AbortSignal) => request<PresentationJob>(`/api/presentations/jobs/${encodeURIComponent(id)}`, { signal }),
  createPresentationJob: (body: FormData) => request<PresentationJob>("/api/presentations/jobs", { method: "POST", body }),
  presentationResult: (id: string, signal?: AbortSignal) => request<PresentationResult>(`/api/presentations/jobs/${encodeURIComponent(id)}/result?with_plan=true`, { signal }),
  retryPresentation: (id: string) => request<PresentationJob>(`/api/presentations/jobs/${encodeURIComponent(id)}/retry`, { method: "POST" }),
  presentationDownloadUrl: (id: string, artifact: "report.json" | "report.pdf" | "report.pdf?view=plan" | "snapshot") => `${API}/api/presentations/jobs/${encodeURIComponent(id)}/${artifact}`,
  presentationImageUrl: (id: string, number: number) => `${API}/api/presentations/jobs/${encodeURIComponent(id)}/slides/${number}/image`,
  health: () => request<Health>("/api/health"),
  jobs: () => request<Job[]>("/api/jobs"),
  normControlJobs: () => request<NormControlJob[]>("/api/normcontrol/jobs"),
  normControlStatus: () =>
    request<NormControlServerStatus>("/api/normcontrol/status"),
  reproducibilityStatus: () =>
    request<ReproducibilityStatus>("/api/reproducibility/status"),
  reproducibilityJobs: () =>
    request<ReproducibilityJob[]>("/api/reproducibility/jobs"),
  reproducibilityPreflight: (repository: string) =>
    request<ReproducibilityPreflight>(`/api/reproducibility/preflight?repository=${encodeURIComponent(repository)}`),
  createReproducibilityJob: (body: FormData) =>
    request<ReproducibilityJob>("/api/reproducibility/jobs", { method: "POST", body }),
  reproducibilityJob: (id: string) =>
    request<ReproducibilityJob>(`/api/reproducibility/jobs/${id}`),
  reproducibilityResult: (id: string) =>
    request<unknown>(`/api/reproducibility/jobs/${id}/result`),
  reproducibilityLog: (id: string) =>
    request<ReproducibilityLog>(`/api/reproducibility/jobs/${id}/log`),
  reproducibilityLogDownloadUrl: (id: string) =>
    `${API}/api/reproducibility/jobs/${id}/log.txt`,
  repositoryQualityStatus: () =>
    request<RepositoryQualityStatus>("/api/repository-quality/status"),
  repositoryQualityJobs: () =>
    request<RepositoryQualityJob[]>("/api/repository-quality/jobs"),
  repositoryQualityPreflight: (repository: string) =>
    request<RepositoryQualityPreflight>(`/api/repository-quality/preflight?repository=${encodeURIComponent(repository)}`),
  createRepositoryQualityJob: (body: FormData) =>
    request<RepositoryQualityJob>("/api/repository-quality/jobs", { method: "POST", body }),
  repositoryQualityJob: (id: string) =>
    request<RepositoryQualityJob>(`/api/repository-quality/jobs/${id}`),
  repositoryQualityResult: (id: string) =>
    request<unknown>(`/api/repository-quality/jobs/${id}/result`),
  repositoryQualityResultJsonUrl: (id: string) =>
    `${API}/api/repository-quality/jobs/${id}/result.json`,
  repositoryQualityLog: (id: string) =>
    request<RepositoryQualityLog>(`/api/repository-quality/jobs/${id}/log`),
  repositoryQualityLogDownloadUrl: (id: string) =>
    `${API}/api/repository-quality/jobs/${id}/log.txt`,
  cancelRepositoryQualityJob: (id: string) =>
    request<RepositoryQualityJob>(`/api/repository-quality/jobs/${id}/cancel`, { method: "POST" }),
  retryRepositoryQualityJob: (id: string) =>
    request<RepositoryQualityJob>(`/api/repository-quality/jobs/${id}/retry`, { method: "POST" }),
  deleteRepositoryQualityJob: (id: string) =>
    request<void>(`/api/repository-quality/jobs/${id}`, { method: "DELETE" }),
  cancelReproducibilityJob: (id: string) =>
    request<ReproducibilityJob>(`/api/reproducibility/jobs/${id}/cancel`, { method: "POST" }),
  retryReproducibilityJob: (id: string) =>
    request<ReproducibilityJob>(`/api/reproducibility/jobs/${id}/retry`, { method: "POST" }),
  resumeReproducibilityJob: (id: string) =>
    request<ReproducibilityJob>(`/api/reproducibility/jobs/${id}/resume`, { method: "POST" }),
  rules: (profile: CheckProfile) =>
    request<Rule[]>(`/api/rules?profile=${profile}`),
  createJobs: (body: FormData) =>
    request<Job[]>("/api/jobs", { method: "POST", body }),
  createNormControlJob: (body: FormData) =>
    request<NormControlJob>("/api/normcontrol/jobs", { method: "POST", body }),
  retryNormControlJob: (id: string) =>
    request<NormControlJob>(`/api/normcontrol/jobs/${id}/retry`, {
      method: "POST",
    }),
  structure: (id: string) =>
    request<StructureDetails>(`/api/jobs/${id}/structure`),
  updateMapElement: (
    jobId: string,
    elementId: string,
    patch: Record<string, unknown>,
  ) =>
    request<Job>(`/api/jobs/${jobId}/map/elements/${elementId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    }),
  addMapElement: (jobId: string, body: Record<string, unknown>) =>
    request<Job>(`/api/jobs/${jobId}/map/elements`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),
  deleteMapElement: (jobId: string, elementId: string) =>
    request<void>(`/api/jobs/${jobId}/map/elements/${elementId}`, {
      method: "DELETE",
    }),
  confirmStructure: (id: string) =>
    request<Job>(`/api/jobs/${id}/confirm-structure`, { method: "POST" }),
  cancel: (id: string) =>
    request<Job>(`/api/jobs/${id}/cancel`, { method: "POST" }),
  retry: (id: string) =>
    request<Job>(`/api/jobs/${id}/retry`, { method: "POST" }),
  restart: (id: string) =>
    request<Job>(`/api/jobs/${id}/restart`, { method: "POST" }),
  retryFailed: (id: string) =>
    request<Job>(`/api/jobs/${id}/retry-failed`, { method: "POST" }),
  delete: (id: string) =>
    request<void>(`/api/jobs/${id}`, { method: "DELETE" }),
  deleteNormControlJob: (id: string) =>
    request<void>(`/api/normcontrol/jobs/${id}`, { method: "DELETE" }),
  reportPdfUrl: (id: string) => `${API}/api/jobs/${id}/report.pdf`,
  developerReportPdfUrl: (id: string) =>
    `${API}/api/jobs/${id}/developer-report.pdf`,
  reportMarkdownUrl: (id: string) => `${API}/api/jobs/${id}/report.md`,
  reportJsonUrl: (id: string) => `${API}/api/jobs/${id}/report.json`,
  normControlReportPdfUrl: (id: string) =>
    `${API}/api/normcontrol/jobs/${id}/report.pdf`,
  languageJobs: () => request<LanguageJob[]>("/api/language/jobs"),
  createLanguageJob: (body: FormData) => request<LanguageJob>("/api/language/jobs", { method: "POST", body }),
  cancelLanguageJob: (id: string) => request<LanguageJob>(`/api/language/jobs/${id}/cancel`, { method: "POST" }),
  retryLanguageJob: (id: string) => request<LanguageJob>(`/api/language/jobs/${id}/retry`, { method: "POST" }),
  deleteLanguageJob: (id: string) => request<void>(`/api/language/jobs/${id}`, { method: "DELETE" }),
  languageReportPdfUrl: (id: string) => `${API}/api/language/jobs/${id}/report.pdf`,
  languageReportJsonUrl: (id: string) => `${API}/api/language/jobs/${id}/report.json`,
  languageReport: (id: string) => request<LanguageResult>(`/api/language/jobs/${id}/report.json`),
  literatureJobs: () => request<LiteratureJob[]>("/api/literature/jobs"),
  createLiteratureJobs: (body: FormData) =>
    request<LiteratureJob[]>("/api/literature/jobs", { method: "POST", body }),
  cancelLiteratureJob: (id: string) =>
    request<LiteratureJob>(`/api/literature/jobs/${id}/cancel`, {
      method: "POST",
    }),
  retryLiteratureJob: (id: string) =>
    request<LiteratureJob>(`/api/literature/jobs/${id}/retry`, {
      method: "POST",
    }),
  deleteLiteratureJob: (id: string) =>
    request<void>(`/api/literature/jobs/${id}`, { method: "DELETE" }),
  videoAnalysisStatus: () =>
    request<VideoAnalysisRuntime>("/api/video-analysis/status"),
  videoAnalysisJobs: () =>
    request<VideoAnalysisJob[]>("/api/video-analysis/jobs"),
  videoAnalysisJob: (id: string) =>
    request<VideoAnalysisJob>(`/api/video-analysis/jobs/${id}`),
  createVideoAnalysisJob: (body: FormData) =>
    request<VideoAnalysisJob>("/api/video-analysis/jobs", { method: "POST", body }),
  cancelVideoAnalysisJob: (id: string) =>
    request<VideoAnalysisJob>(`/api/video-analysis/jobs/${id}/cancel`, { method: "POST" }),
  retryVideoAnalysisJob: (id: string) =>
    request<VideoAnalysisJob>(`/api/video-analysis/jobs/${id}/retry`, { method: "POST" }),
  deleteVideoAnalysisJob: (id: string) =>
    request<void>(`/api/video-analysis/jobs/${id}`, { method: "DELETE" }),
  videoAnalysisResult: (id: string) =>
    request<VideoAnalysisResult>(`/api/video-analysis/jobs/${id}/result`),
  videoAnalysisReportJsonUrl: (id: string) =>
    `${API}/api/video-analysis/jobs/${id}/report.json`,
  videoAnalysisReportMdUrl: (id: string) =>
    `${API}/api/video-analysis/jobs/${id}/report.md`,
  videoAnalysisReportsZipUrl: (id: string) =>
    `${API}/api/video-analysis/jobs/${id}/reports.zip`,
  videoAnalysisDefenseMdUrl: (id: string, index: number) =>
    `${API}/api/video-analysis/jobs/${id}/defenses/${index}/report.md`,
  videoAnalysisDefenseJsonUrl: (id: string, index: number) =>
    `${API}/api/video-analysis/jobs/${id}/defenses/${index}/report.json`,
  videoAnalysisDefenseClipUrl: (id: string, index: number) =>
    `${API}/api/video-analysis/jobs/${id}/defenses/${index}/clip`,
};
