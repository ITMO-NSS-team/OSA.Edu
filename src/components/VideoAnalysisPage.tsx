import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import type {
  VideoAnalysisJob,
  VideoAnalysisJobStatus,
  VideoAnalysisResult,
  VideoAnalysisRuntime,
  VideoAnalysisTrack,
} from "../types";
import "./video-analysis.css";

const TRACKS: VideoAnalysisTrack[] = ["Research", "Industry", "Startup", "Education"];
const ASR_MODELS = ["large-v3-turbo", "medium", "small"];
const ACCEPTED_FILES = ".mp4,.mkv,.mov,.webm,.avi,.m4a,.wav,.mp3";

const STATUS_LABELS: Record<VideoAnalysisJobStatus, string> = {
  queued: "Queued",
  running: "Processing",
  cancelling: "Stopping",
  completed: "Completed",
  failed: "Failed",
  cancelled: "Cancelled",
};

export function VideoAnalysisPage() {
  const [runtime, setRuntime] = useState<VideoAnalysisRuntime | null>(null);
  const [jobs, setJobs] = useState<VideoAnalysisJob[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [result, setResult] = useState<VideoAnalysisResult | null>(null);

  const [file, setFile] = useState<File | null>(null);
  const [track, setTrack] = useState<VideoAnalysisTrack>("Research");
  const [asrModel, setAsrModel] = useState("large-v3-turbo");
  const [analyzeSlides, setAnalyzeSlides] = useState(true);
  const [llmProvider, setLlmProvider] = useState("auto");

  const [uploading, setUploading] = useState(false);
  const [actionBusy, setActionBusy] = useState<string | null>(null);
  const [error, setError] = useState("");
  const inputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    let active = true;
    void api.videoAnalysisStatus()
      .then((info) => { if (active) setRuntime(info); })
      .catch((err) => { if (active) setError((err as Error).message); });
    return () => { active = false; };
  }, []);

  useEffect(() => {
    let active = true;
    const refresh = async () => {
      try {
        const list = await api.videoAnalysisJobs();
        if (!active) return;
        setJobs(list);
        setSelectedId((prev) => (prev && list.some((j) => j.id === prev) ? prev : (list[0]?.id || null)));
      } catch (err) {
        if (active) setError((err as Error).message);
      }
    };
    void refresh();
    const timer = window.setInterval(() => void refresh(), 2000);
    return () => { active = false; window.clearInterval(timer); };
  }, []);

  const selected = jobs.find((j) => j.id === selectedId) ?? null;

  useEffect(() => {
    let active = true;
    setResult(null);
    if (selected?.status === "completed" && selected.resultAvailable) {
      void api.videoAnalysisResult(selected.id)
        .then((data) => { if (active) setResult(data); })
        .catch((err) => { if (active) setError((err as Error).message); });
    }
    return () => { active = false; };
  }, [selected?.id, selected?.status, selected?.resultAvailable]);

  function pickFiles(list: FileList | File[]) {
    const first = Array.from(list)[0];
    if (!first) return;
    setError("");
    setFile(first);
  }

  async function submit() {
    if (!file || uploading) return;
    if (runtime && file.size > runtime.maxFileSizeMb * 1024 * 1024) {
      setError(`File exceeds the ${runtime.maxFileSizeMb} MB limit.`);
      return;
    }
    setUploading(true);
    setError("");
    try {
      const form = new FormData();
      form.append("file", file);
      form.append("track", track);
      form.append("asrModel", asrModel);
      form.append("analyzeSlides", String(analyzeSlides));
      form.append("llmProvider", llmProvider);

      const created = await api.createVideoAnalysisJob(form);
      setJobs((prev) => [created, ...prev.filter((j) => j.id !== created.id)]);
      setSelectedId(created.id);
      setFile(null);
      if (inputRef.current) inputRef.current.value = "";
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setUploading(false);
    }
  }

  async function runAction(job: VideoAnalysisJob, op: "cancel" | "retry" | "delete") {
    if (actionBusy) return;
    setActionBusy(job.id);
    setError("");
    try {
      if (op === "cancel") await api.cancelVideoAnalysisJob(job.id);
      if (op === "retry") await api.retryVideoAnalysisJob(job.id);
      if (op === "delete") await api.deleteVideoAnalysisJob(job.id);
      const next = await api.videoAnalysisJobs();
      setJobs(next);
      if (op === "delete" && selectedId === job.id) {
        setSelectedId(next[0]?.id ?? null);
      }
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setActionBusy(null);
    }
  }

  const report = result?.report;
  const isJobActive = selected ? ["queued", "running", "cancelling"].includes(selected.status) : false;

  return (
    <section className="page video-analysis-page">
      <div className="page-title">
        <div>
          <h1>Video analysis</h1>
          <p>
            Upload a student defense recording to extract speech metrics, Q&amp;A diarization,
            slide alignment (SSIM + OCR + ROUGE), and a downloadable feedback report.
          </p>
        </div>
      </div>

      {runtime && !runtime.audioReady && (
        <div className="video-env-warning panel">
          <strong>Video pipeline dependencies are not fully installed on the backend</strong>
          <span>
            Missing: {runtime.missingAudioDeps.join(", ")}. Install packages from{" "}
            <code>requirements-video.txt</code> and ensure <code>ffmpeg</code> is on PATH.
          </span>
        </div>
      )}

      <div className="panel video-upload-card">
        <div
          className="dropzone compact"
          onClick={() => inputRef.current?.click()}
          onDragOver={(e) => e.preventDefault()}
          onDrop={(e) => {
            e.preventDefault();
            pickFiles(e.dataTransfer.files);
          }}
        >
          <input
            ref={inputRef}
            type="file"
            accept={ACCEPTED_FILES}
            onChange={(e) => e.target.files && pickFiles(e.target.files)}
          />
          <strong>{file ? file.name : "Drop a defense video here"}</strong>
          <span>
            {file
              ? formatSize(file.size)
              : `or click to choose MP4, MKV, MOV, WEBM, M4A, WAV (up to ${runtime?.maxFileSizeMb ?? 1500} MB)`}
          </span>
        </div>

        <div className="video-options-grid">
          <label className="video-field">
            <span>Track</span>
            <select value={track} onChange={(e) => setTrack(e.target.value as VideoAnalysisTrack)}>
              {TRACKS.map((item) => (
                <option key={item} value={item}>{item}</option>
              ))}
            </select>
          </label>

          <label className="video-field">
            <span>ASR model</span>
            <select value={asrModel} onChange={(e) => setAsrModel(e.target.value)}>
              {ASR_MODELS.map((m) => (
                <option key={m} value={m}>{m}</option>
              ))}
            </select>
          </label>

          <label className="video-field">
            <span>Report mode</span>
            <select value={llmProvider} onChange={(e) => setLlmProvider(e.target.value)}>
              <option value="auto">Auto (LLM if configured, else offline)</option>
              <option value="offline">Offline calibrated</option>
              <option value="openrouter">OpenRouter</option>
              <option value="gemini">Gemini</option>
              <option value="openai">OpenAI</option>
            </select>
          </label>

          <label className="video-checkbox">
            <input
              type="checkbox"
              checked={analyzeSlides}
              onChange={(e) => setAnalyzeSlides(e.target.checked)}
            />
            <span>Extract slides &amp; ROUGE (SSIM + OCR)</span>
          </label>
        </div>

        <div className="video-upload-footer">
          <span className="video-runtime-meta">
            {runtime
              ? `Device: ${runtime.device.toUpperCase()} · Slides OCR: ${runtime.ocrReady ? "ready" : "unavailable"} · Processing usually takes 2-5 min`
              : "Checking backend environment..."}
          </span>
          <div className="video-upload-actions">
            <button
              type="button"
              className="button secondary"
              disabled={!file || uploading}
              onClick={() => {
                setFile(null);
                if (inputRef.current) inputRef.current.value = "";
              }}
            >
              Clear
            </button>
            <button
              type="button"
              className="button primary"
              disabled={!file || uploading}
              onClick={() => void submit()}
            >
              {uploading ? "Uploading..." : "Process video"}
            </button>
          </div>
        </div>
      </div>

      {error && <div className="inline-error">{error}</div>}

      <div className="video-layout">
        <aside className="panel video-history">
          <div className="video-history-head">
            <h2>Runs</h2>
            <span>{jobs.length}</span>
          </div>
          {jobs.length === 0 && <p className="video-empty-hint">No video runs yet.</p>}
          {jobs.map((job) => (
            <button
              key={job.id}
              type="button"
              className={`video-history-item ${selectedId === job.id ? "active" : ""}`}
              onClick={() => setSelectedId(job.id)}
            >
              <strong title={job.originalName}>{job.originalName}</strong>
              <span>
                <span className={`video-pill ${job.status}`}>{STATUS_LABELS[job.status]}</span>
                {" · "}
                {job.track}
                {["queued", "running"].includes(job.status) ? ` · ${job.progress}%` : ""}
              </span>
            </button>
          ))}
        </aside>

        <article className="panel video-detail">
          {!selected && (
            <div className="video-empty-state">
              <strong>Select a run or upload a defense video</strong>
              <span>Once processing finishes, you can review metrics and download the report file.</span>
            </div>
          )}

          {selected && (
            <>
              <div className="video-detail-head">
                <div>
                  <h2>{selected.originalName}</h2>
                  <p>{selected.progressMessage}</p>
                  <small>
                    {formatSize(selected.size)} · Track: {selected.track} · Model: {selected.asrModel}
                    {selected.finishedAt ? ` · Finished: ${formatDate(selected.finishedAt)}` : ""}
                  </small>
                </div>
                <div className="video-detail-actions">
                  {isJobActive && (
                    <button
                      type="button"
                      className="button secondary"
                      disabled={actionBusy === selected.id}
                      onClick={() => void runAction(selected, "cancel")}
                    >
                      Stop
                    </button>
                  )}
                  {!isJobActive && (
                    <button
                      type="button"
                      className="button secondary"
                      disabled={actionBusy === selected.id}
                      onClick={() => void runAction(selected, "retry")}
                    >
                      Retry
                    </button>
                  )}
                  {!isJobActive && (
                    <button
                      type="button"
                      className="button danger"
                      disabled={actionBusy === selected.id}
                      onClick={() => void runAction(selected, "delete")}
                    >
                      Delete
                    </button>
                  )}
                </div>
              </div>

              {isJobActive && (
                <div className="video-progress-wrap">
                  <div className="video-progress-track">
                    <span style={{ width: `${selected.progress}%` }} />
                  </div>
                  <small>{selected.progress}%</small>
                </div>
              )}

              {selected.error && <div className="inline-error">{selected.error}</div>}

              {selected.warnings && selected.warnings.length > 0 && (
                <div className="video-warnings">
                  {selected.warnings.map((w, idx) => (
                    <p key={idx}>{w}</p>
                  ))}
                </div>
              )}

              {selected.status === "completed" && (
                <div className="video-downloads">
                  {selected.markdownAvailable && (
                    <a
                      className="button primary"
                      href={api.videoAnalysisReportMdUrl(selected.id)}
                      download
                    >
                      Download report (.md)
                    </a>
                  )}
                  {selected.resultAvailable && (
                    <a
                      className="button secondary"
                      href={api.videoAnalysisReportJsonUrl(selected.id)}
                      download
                    >
                      Download full data (.json)
                    </a>
                  )}
                </div>
              )}

              {selected.summary && (
                <div className="video-stats-grid">
                  <div className={`video-stat ${selected.summary.criticality || ""}`}>
                    <span>Readiness</span>
                    <strong>
                      {selected.summary.readinessScore !== null && selected.summary.readinessScore !== undefined
                        ? `${selected.summary.readinessScore}/10`
                        : "n/a"}
                    </strong>
                  </div>
                  <div className="video-stat">
                    <span>Speech rate</span>
                    <strong>
                      {selected.summary.speechWpm != null ? `${selected.summary.speechWpm} WPM` : "n/a"}
                    </strong>
                  </div>
                  <div className="video-stat">
                    <span>Pauses / min</span>
                    <strong>{selected.summary.pausesPerMin ?? "n/a"}</strong>
                  </div>
                  <div className="video-stat">
                    <span>Pitch std</span>
                    <strong>
                      {selected.summary.pitchStdSt != null ? `${selected.summary.pitchStdSt} st` : "n/a"}
                    </strong>
                  </div>
                  <div className="video-stat">
                    <span>Q&amp;A rate</span>
                    <strong>
                      {selected.summary.qaWpm != null ? `${selected.summary.qaWpm} WPM` : "n/a"}
                    </strong>
                  </div>
                  <div className="video-stat">
                    <span>Slides / ROUGE-L</span>
                    <strong>
                      {selected.summary.uniqueSlides != null
                        ? `${selected.summary.uniqueSlides} · ${selected.summary.avgRougeL ?? 0}`
                        : "Audio only"}
                    </strong>
                  </div>
                </div>
              )}

              {report && (
                <div className="video-report-body">
                  <div className="video-verdict">
                    <strong>Verdict</strong>
                    <p>{report.overall_verdict}</p>
                    <small>
                      Delivery profile: {report.delivery_and_qa_summary?.reading_profile || "n/a"} ·
                      Report mode: {report.meta?.mode || "offline"}
                    </small>
                  </div>

                  {report.criteria_assessment && report.criteria_assessment.length > 0 && (
                    <section className="video-section">
                      <h3>Criteria assessment (0-3)</h3>
                      <div className="video-table-wrap">
                        <table className="video-table">
                          <thead>
                            <tr>
                              <th>Criterion</th>
                              <th>Score</th>
                              <th>Evidence</th>
                            </tr>
                          </thead>
                          <tbody>
                            {report.criteria_assessment.map((row, idx) => (
                              <tr key={idx}>
                                <td>{row.criterion}</td>
                                <td><strong>{row.score_0_3}/3</strong></td>
                                <td>{row.evidence}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </section>
                  )}

                  {report.recommendations && report.recommendations.length > 0 && (
                    <section className="video-section">
                      <h3>Recommendations</h3>
                      <ul className="video-list">
                        {report.recommendations.map((rec, idx) => (
                          <li key={idx}>
                            <strong>[{rec.area}]</strong> {rec.issue} &mdash; {rec.action}
                          </li>
                        ))}
                      </ul>
                    </section>
                  )}

                  {report.soft_tips && report.soft_tips.length > 0 && (
                    <section className="video-section">
                      <h3>Soft delivery tips (no grade penalty)</h3>
                      <ul className="video-list">
                        {report.soft_tips.map((tip, idx) => (
                          <li key={idx}>
                            <strong>{tip.area}:</strong> {tip.tip}
                          </li>
                        ))}
                      </ul>
                    </section>
                  )}

                  {report.likely_committee_questions && report.likely_committee_questions.length > 0 && (
                    <section className="video-section">
                      <h3>Likely committee questions</h3>
                      <ol className="video-list">
                        {report.likely_committee_questions.map((q, idx) => (
                          <li key={idx}>
                            {q.question} <small>({q.target_area})</small>
                          </li>
                        ))}
                      </ol>
                    </section>
                  )}
                </div>
              )}
            </>
          )}
        </article>
      </div>
    </section>
  );
}

function formatSize(bytes: number): string {
  const mb = bytes / (1024 * 1024);
  if (mb >= 1) return `${mb.toFixed(1)} MB`;
  return `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

function formatDate(value: string): string {
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return value;
  return d.toLocaleString("en-GB", {
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}
