import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import { useLanguage, type UiLanguage } from "../i18n";
import type {
  VideoAnalysisJob,
  VideoAnalysisJobStatus,
  VideoAnalysisReport,
  VideoAnalysisResult,
  VideoAnalysisRuntime,
  VideoAnalysisSummary,
  VideoAnalysisTrack,
  VideoDefenseItem,
  VideoSegmentationMode,
} from "../types";
import "./video-analysis.css";

const TRACKS: VideoAnalysisTrack[] = ["Research", "Industry", "Startup", "Education"];
const CHUNK_MINUTES = [5, 10, 15];
const ACCEPTED_FILES = ".mp4,.mkv,.mov,.webm,.avi,.m4a,.wav,.mp3";

const ASR_MODELS: Array<{ value: string; ru: string; en: string }> = [
  { value: "large-v3-turbo", ru: "large-v3-turbo (GPU)", en: "large-v3-turbo (GPU)" },
  { value: "tinyasr", ru: "tinyasr (CPU, 34 МБ)", en: "tinyasr (CPU, 34 MB)" },
  { value: "medium", ru: "medium", en: "medium" },
  { value: "small", ru: "small", en: "small" },
];

function getCopy(lang: UiLanguage) {
  if (lang === "ru") {
    return {
      title: "Анализ видео",
      subtitle: "Оценка речи, слайдов и Q&A по записи защиты. Записи длиннее 30 мин делятся по спикерам.",
      missingTitle: "На сервере не установлены зависимости для анализа видео",
      missingHint: "Не хватает:",
      missingInstall: "Установите пакеты из requirements-video.txt и убедитесь, что доступен ffmpeg.",
      dropTitle: "Перетащите видео или аудио защиты",
      dropHint: (maxMb: number) => `MP4, MKV, MOV, WEBM, M4A, WAV (до ${maxMb} МБ)`,
      sizeLimit: (maxMb: number) => `Файл превышает лимит ${maxMb} МБ.`,
      track: "Трек",
      asrModel: "Распознавание речи",
      segmentation: "Разбиение по спикерам",
      segAuto: "Авто (> 30 мин)",
      segMulti: "Всегда делить",
      segSingle: "Один доклад",
      moreOptions: "Дополнительные настройки",
      reportMode: "Режим отчёта",
      reportAuto: "Авто (LLM / офлайн)",
      reportOffline: "Офлайн",
      chunkLen: "Чанк ASR",
      chunkMin: (m: number) => `${m} мин`,
      analyzeSlides: "Слайды и OCR",
      keepClips: "Сохранять нарезку клипов",
      checkingEnv: "Проверка окружения…",
      ocrReady: "готов",
      ocrOff: "нет",
      llmReady: "подключён",
      llmOff: "офлайн",
      clear: "Очистить",
      uploading: "Загрузка…",
      submit: "Запустить",
      runs: "Запуски",
      noRuns: "Запусков пока нет.",
      speakersCount: (n: number) => `${n} спик.`,
      emptyTitle: "Выберите запуск или загрузите запись",
      emptyHint: "После обработки здесь появятся метрики и отчёт.",
      trackLabel: "Трек",
      modelLabel: "Модель",
      finishedLabel: "Готово",
      stop: "Стоп",
      retry: "Повторить",
      del: "Удалить",
      dlZip: "Все отчёты (.zip)",
      dlSessionMd: "Сводка (.md)",
      dlReportMd: "Отчёт (.md)",
      dlSessionJson: "Сессия (.json)",
      dlJson: "Данные (.json)",
      dlClip: "Клип",
      avgReadiness: "Средняя готовность",
      speakersAnalyzed: "Обработано спикеров",
      sessionDur: "Длительность",
      detectedSpeakers: (n: number) => `Спикеры (${n})`,
      colSpeaker: "Спикер",
      colTime: "Таймкод",
      colDur: "Длит.",
      colReadiness: "Готовность",
      colStatus: "Статус",
      segFailed: "Не удалось обработать этот фрагмент.",
      readiness: "Готовность",
      speechRate: "Темп речи",
      pausesPerMin: "Паузы / мин",
      pitchStd: "Интонация (std)",
      qaRate: "Темп в Q&A",
      slidesRouge: "Слайды / ROUGE-L",
      audioOnly: "Только аудио",
      verdict: "Вывод",
      profile: "Подача",
      mode: "Режим",
      criteria: "Критерии (0–3)",
      colCriterion: "Критерий",
      colScore: "Балл",
      colEvidence: "Обоснование",
      recommendations: "Рекомендации",
      softTips: "Советы по подаче",
      questions: "Возможные вопросы комиссии",
      wpmUnit: "сл/мин",
      stUnit: "пт",
      status: {
        queued: "В очереди",
        running: "В работе",
        cancelling: "Остановка",
        completed: "Готово",
        failed: "Ошибка",
        cancelled: "Отменено",
      } as Record<VideoAnalysisJobStatus, string>,
    };
  }
  return {
    title: "Video analysis",
    subtitle: "Speech, slides, and Q&A review for defense recordings. Recordings over 30 min are split by speaker.",
    missingTitle: "Video analysis dependencies are missing on the backend",
    missingHint: "Missing:",
    missingInstall: "Install requirements-video.txt and make sure ffmpeg is on PATH.",
    dropTitle: "Drop a video or audio file",
    dropHint: (maxMb: number) => `MP4, MKV, MOV, WEBM, M4A, WAV (up to ${maxMb} MB)`,
    sizeLimit: (maxMb: number) => `File exceeds the ${maxMb} MB limit.`,
    track: "Track",
    asrModel: "ASR model",
    segmentation: "Speaker split",
    segAuto: "Auto (> 30 min)",
    segMulti: "Always split",
    segSingle: "Single defense",
    moreOptions: "More options",
    reportMode: "Report mode",
    reportAuto: "Auto (LLM / offline)",
    reportOffline: "Offline",
    chunkLen: "ASR chunk",
    chunkMin: (m: number) => `${m} min`,
    analyzeSlides: "Slides & OCR",
    keepClips: "Save speaker clips",
    checkingEnv: "Checking environment…",
    ocrReady: "ready",
    ocrOff: "off",
    llmReady: "configured",
    llmOff: "offline",
    clear: "Clear",
    uploading: "Uploading…",
    submit: "Run",
    runs: "Runs",
    noRuns: "No runs yet.",
    speakersCount: (n: number) => `${n} speakers`,
    emptyTitle: "Select a run or upload a recording",
    emptyHint: "Metrics and reports will appear here after processing.",
    trackLabel: "Track",
    modelLabel: "Model",
    finishedLabel: "Finished",
    stop: "Stop",
    retry: "Retry",
    del: "Delete",
    dlZip: "All reports (.zip)",
    dlSessionMd: "Summary (.md)",
    dlReportMd: "Report (.md)",
    dlSessionJson: "Session (.json)",
    dlJson: "Data (.json)",
    dlClip: "Clip",
    avgReadiness: "Avg readiness",
    speakersAnalyzed: "Speakers processed",
    sessionDur: "Duration",
    detectedSpeakers: (n: number) => `Speakers (${n})`,
    colSpeaker: "Speaker",
    colTime: "Timecode",
    colDur: "Duration",
    colReadiness: "Readiness",
    colStatus: "Status",
    segFailed: "Failed to process this segment.",
    readiness: "Readiness",
    speechRate: "Speech rate",
    pausesPerMin: "Pauses / min",
    pitchStd: "Pitch std",
    qaRate: "Q&A rate",
    slidesRouge: "Slides / ROUGE-L",
    audioOnly: "Audio only",
    verdict: "Summary",
    profile: "Delivery",
    mode: "Mode",
    criteria: "Criteria (0–3)",
    colCriterion: "Criterion",
    colScore: "Score",
    colEvidence: "Evidence",
    recommendations: "Recommendations",
    softTips: "Delivery tips",
    questions: "Possible committee questions",
    wpmUnit: "WPM",
    stUnit: "st",
    status: {
      queued: "Queued",
      running: "Running",
      cancelling: "Stopping",
      completed: "Done",
      failed: "Failed",
      cancelled: "Cancelled",
    } as Record<VideoAnalysisJobStatus, string>,
  };
}

type Copy = ReturnType<typeof getCopy>;

export function VideoAnalysisPage() {
  const { language } = useLanguage();
  const t = getCopy(language);

  const [runtime, setRuntime] = useState<VideoAnalysisRuntime | null>(null);
  const [jobs, setJobs] = useState<VideoAnalysisJob[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [result, setResult] = useState<VideoAnalysisResult | null>(null);
  const [selectedDefenseIdx, setSelectedDefenseIdx] = useState<number | null>(null);

  const [file, setFile] = useState<File | null>(null);
  const [track, setTrack] = useState<VideoAnalysisTrack>("Research");
  const [asrModel, setAsrModel] = useState("large-v3-turbo");
  const [analyzeSlides, setAnalyzeSlides] = useState(true);
  const [llmProvider, setLlmProvider] = useState("auto");
  const [segmentationMode, setSegmentationMode] = useState<VideoSegmentationMode>("auto");
  const [chunkDurationMin, setChunkDurationMin] = useState(10);
  const [keepClips, setKeepClips] = useState(true);

  const [uploading, setUploading] = useState(false);
  const [actionBusy, setActionBusy] = useState<string | null>(null);
  const [error, setError] = useState("");
  const inputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    let active = true;
    void api.videoAnalysisStatus()
      .then((info) => {
        if (!active) return;
        setRuntime(info);
        if (info.defaultChunkDurationMin && CHUNK_MINUTES.includes(info.defaultChunkDurationMin)) {
          setChunkDurationMin(info.defaultChunkDurationMin);
        }
        if (info.tinyasrReady && (!info.fasterWhisperReady || info.device === "cpu")) {
          setAsrModel("tinyasr");
        }
      })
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
    setSelectedDefenseIdx(null);
    if (selected?.status === "completed" && selected.resultAvailable) {
      void api.videoAnalysisResult(selected.id)
        .then((data) => {
          if (!active) return;
          setResult(data);
          if (data.mode === "multi_defense" && data.defenses && data.defenses.length > 0) {
            setSelectedDefenseIdx(data.defenses[0].index);
          }
        })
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
      setError(t.sizeLimit(runtime.maxFileSizeMb));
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
      form.append("segmentationMode", segmentationMode);
      form.append("chunkDurationMin", String(chunkDurationMin));
      form.append("keepClips", String(keepClips));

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

  const isMultiDefense = Boolean(
    result?.mode === "multi_defense" || selected?.summary?.isMultiDefense
  );
  const defenses: VideoDefenseItem[] = result?.defenses || [];
  const activeDefense = defenses.find((d) => d.index === selectedDefenseIdx) ?? defenses[0] ?? null;
  const singleReport = !isMultiDefense ? result?.report : undefined;
  const isJobActive = selected ? ["queued", "running", "cancelling"].includes(selected.status) : false;

  return (
    <section className="page video-analysis-page">
      <div className="page-title">
        <div>
          <h1>{t.title}</h1>
          <p>{t.subtitle}</p>
        </div>
      </div>

      {runtime && !runtime.audioReady && (
        <div className="video-env-warning panel">
          <strong>{t.missingTitle}</strong>
          <span>
            {t.missingHint} {runtime.missingAudioDeps.join(", ")}. {t.missingInstall}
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
          <strong>{file ? file.name : t.dropTitle}</strong>
          <span>{file ? formatSize(file.size) : t.dropHint(runtime?.maxFileSizeMb ?? 4096)}</span>
        </div>

        <div className="video-options-grid">
          <label className="video-field">
            <span>{t.track}</span>
            <select value={track} onChange={(e) => setTrack(e.target.value as VideoAnalysisTrack)}>
              {TRACKS.map((item) => (
                <option key={item} value={item}>{item}</option>
              ))}
            </select>
          </label>

          <label className="video-field">
            <span>{t.asrModel}</span>
            <select value={asrModel} onChange={(e) => setAsrModel(e.target.value)}>
              {ASR_MODELS.map((m) => (
                <option key={m.value} value={m.value}>{language === "ru" ? m.ru : m.en}</option>
              ))}
            </select>
          </label>

          <label className="video-field">
            <span>{t.segmentation}</span>
            <select
              value={segmentationMode}
              onChange={(e) => setSegmentationMode(e.target.value as VideoSegmentationMode)}
            >
              <option value="auto">{t.segAuto}</option>
              <option value="multi">{t.segMulti}</option>
              <option value="single">{t.segSingle}</option>
            </select>
          </label>
        </div>

        <details className="video-advanced">
          <summary>{t.moreOptions}</summary>
          <div className="video-options-grid video-advanced-grid">
            <label className="video-field">
              <span>{t.reportMode}</span>
              <select value={llmProvider} onChange={(e) => setLlmProvider(e.target.value)}>
                <option value="auto">{t.reportAuto}</option>
                <option value="offline">{t.reportOffline}</option>
                <option value="openrouter">OpenRouter</option>
                <option value="gemini">Gemini</option>
                <option value="openai">OpenAI</option>
              </select>
            </label>

            <label className="video-field">
              <span>{t.chunkLen}</span>
              <select
                value={chunkDurationMin}
                disabled={segmentationMode === "single"}
                onChange={(e) => setChunkDurationMin(Number(e.target.value))}
              >
                {CHUNK_MINUTES.map((m) => (
                  <option key={m} value={m}>{t.chunkMin(m)}</option>
                ))}
              </select>
            </label>

            <div className="video-checkbox-group">
              <label className="video-checkbox">
                <input
                  type="checkbox"
                  checked={analyzeSlides}
                  onChange={(e) => setAnalyzeSlides(e.target.checked)}
                />
                <span>{t.analyzeSlides}</span>
              </label>
              {segmentationMode !== "single" && (
                <label className="video-checkbox">
                  <input
                    type="checkbox"
                    checked={keepClips}
                    onChange={(e) => setKeepClips(e.target.checked)}
                  />
                  <span>{t.keepClips}</span>
                </label>
              )}
            </div>
          </div>
        </details>

        <div className="video-upload-footer">
          <span className="video-runtime-meta">
            {runtime
              ? `${runtime.device.toUpperCase()} · OCR: ${runtime.ocrReady ? t.ocrReady : t.ocrOff} · LLM: ${runtime.llmConfigured ? t.llmReady : t.llmOff}`
              : t.checkingEnv}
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
              {t.clear}
            </button>
            <button
              type="button"
              className="button primary"
              disabled={!file || uploading}
              onClick={() => void submit()}
            >
              {uploading ? t.uploading : t.submit}
            </button>
          </div>
        </div>
      </div>

      {error && <div className="inline-error">{error}</div>}

      <div className="video-layout">
        <aside className="panel video-history">
          <div className="video-history-head">
            <h2>{t.runs}</h2>
            <span>{jobs.length}</span>
          </div>
          {jobs.length === 0 && <p className="video-empty-hint">{t.noRuns}</p>}
          {jobs.map((job) => (
            <button
              key={job.id}
              type="button"
              className={`video-history-item ${selectedId === job.id ? "active" : ""}`}
              onClick={() => setSelectedId(job.id)}
            >
              <strong title={job.originalName}>{job.originalName}</strong>
              <span>
                <span className={`video-pill ${job.status}`}>{t.status[job.status]}</span>
                {" · "}
                {job.track}
                {job.summary?.isMultiDefense && job.summary?.defensesCount != null
                  ? ` · ${t.speakersCount(job.summary.defensesCount)}`
                  : ""}
                {["queued", "running"].includes(job.status) ? ` · ${job.progress}%` : ""}
              </span>
            </button>
          ))}
        </aside>

        <article className="panel video-detail">
          {!selected && (
            <div className="video-empty-state">
              <strong>{t.emptyTitle}</strong>
              <span>{t.emptyHint}</span>
            </div>
          )}

          {selected && (
            <>
              <div className="video-detail-head">
                <div>
                  <h2>{selected.originalName}</h2>
                  <p>{selected.progressMessage}</p>
                  <small>
                    {formatSize(selected.size)} · {t.trackLabel}: {selected.track} · {t.modelLabel}: {selected.asrModel}
                    {selected.finishedAt ? ` · ${t.finishedLabel}: ${formatDate(selected.finishedAt, language)}` : ""}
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
                      {t.stop}
                    </button>
                  )}
                  {!isJobActive && (
                    <button
                      type="button"
                      className="button secondary"
                      disabled={actionBusy === selected.id}
                      onClick={() => void runAction(selected, "retry")}
                    >
                      {t.retry}
                    </button>
                  )}
                  {!isJobActive && (
                    <button
                      type="button"
                      className="button danger"
                      disabled={actionBusy === selected.id}
                      onClick={() => void runAction(selected, "delete")}
                    >
                      {t.del}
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
                  {isMultiDefense && selected.resultAvailable && (
                    <a
                      className="button primary"
                      href={api.videoAnalysisReportsZipUrl(selected.id)}
                      download
                    >
                      {t.dlZip}
                    </a>
                  )}
                  {selected.markdownAvailable && (
                    <a
                      className={isMultiDefense ? "button secondary" : "button primary"}
                      href={api.videoAnalysisReportMdUrl(selected.id)}
                      download
                    >
                      {isMultiDefense ? t.dlSessionMd : t.dlReportMd}
                    </a>
                  )}
                  {selected.resultAvailable && (
                    <a
                      className="button secondary"
                      href={api.videoAnalysisReportJsonUrl(selected.id)}
                      download
                    >
                      {isMultiDefense ? t.dlSessionJson : t.dlJson}
                    </a>
                  )}
                </div>
              )}

              {isMultiDefense && selected.summary && (
                <div className="video-stats-grid">
                  <div className={`video-stat ${selected.summary.criticality || ""}`}>
                    <span>{t.avgReadiness}</span>
                    <strong>
                      {selected.summary.readinessScore != null
                        ? `${selected.summary.readinessScore}/10`
                        : "—"}
                    </strong>
                  </div>
                  <div className="video-stat">
                    <span>{t.speakersAnalyzed}</span>
                    <strong>
                      {selected.summary.defensesSucceeded ?? 0}/{selected.summary.defensesCount ?? 0}
                    </strong>
                  </div>
                  <div className="video-stat">
                    <span>{t.sessionDur}</span>
                    <strong>
                      {selected.summary.durationSec != null
                        ? formatHms(selected.summary.durationSec)
                        : "—"}
                    </strong>
                  </div>
                </div>
              )}

              {isMultiDefense && defenses.length > 0 && (
                <section className="video-section">
                  <h3>{t.detectedSpeakers(defenses.length)}</h3>
                  <div className="video-table-wrap">
                    <table className="video-table video-speakers-table">
                      <thead>
                        <tr>
                          <th>#</th>
                          <th>{t.colSpeaker}</th>
                          <th>{t.colTime}</th>
                          <th>{t.colDur}</th>
                          <th>{t.colReadiness}</th>
                          <th>WPM</th>
                          <th>ROUGE-L</th>
                          <th>{t.colStatus}</th>
                        </tr>
                      </thead>
                      <tbody>
                        {defenses.map((d) => {
                          const isSelectedRow = activeDefense?.index === d.index;
                          return (
                            <tr
                              key={d.index}
                              className={isSelectedRow ? "active-row" : ""}
                              onClick={() => setSelectedDefenseIdx(d.index)}
                            >
                              <td>{d.index}</td>
                              <td>
                                <strong>{d.speaker_name || d.defense_id}</strong>
                                {d.topic ? <div className="video-topic-sub">{d.topic}</div> : null}
                              </td>
                              <td>{d.start_hms}–{d.end_hms}</td>
                              <td>{formatHms(d.duration_sec)}</td>
                              <td>
                                <strong>
                                  {d.summary?.readinessScore != null ? `${d.summary.readinessScore}/10` : "—"}
                                </strong>
                              </td>
                              <td>{d.summary?.speechWpm != null ? d.summary.speechWpm : "—"}</td>
                              <td>{d.summary?.avgRougeL != null ? d.summary.avgRougeL : "—"}</td>
                              <td>
                                <span className={`video-pill ${d.status === "completed" ? (d.summary?.criticality || "completed") : "failed"}`}>
                                  {d.status === "completed" ? (d.summary?.criticality || "ok") : "failed"}
                                </span>
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                </section>
              )}

              {isMultiDefense && activeDefense && (
                <div className="video-speaker-card">
                  <div className="video-speaker-head">
                    <div>
                      <h3>
                        #{activeDefense.index} · {activeDefense.speaker_name || activeDefense.defense_id}
                      </h3>
                      <small>
                        {activeDefense.start_hms}–{activeDefense.end_hms} ({formatHms(activeDefense.duration_sec)})
                        {activeDefense.topic ? ` · ${activeDefense.topic}` : ""}
                      </small>
                    </div>
                    {activeDefense.status === "completed" && (
                      <div className="video-downloads">
                        <a
                          className="button primary"
                          href={api.videoAnalysisDefenseMdUrl(selected.id, activeDefense.index)}
                          download
                        >
                          {t.dlReportMd}
                        </a>
                        <a
                          className="button secondary"
                          href={api.videoAnalysisDefenseJsonUrl(selected.id, activeDefense.index)}
                          download
                        >
                          {t.dlJson}
                        </a>
                        {activeDefense.clip_filename && (
                          <a
                            className="button secondary"
                            href={api.videoAnalysisDefenseClipUrl(selected.id, activeDefense.index)}
                            download
                          >
                            {t.dlClip}
                          </a>
                        )}
                      </div>
                    )}
                  </div>

                  {activeDefense.status !== "completed" && (
                    <div className="inline-error">{activeDefense.error || t.segFailed}</div>
                  )}

                  {activeDefense.status === "completed" && activeDefense.summary && (
                    <SingleDefenseStats summary={activeDefense.summary} t={t} />
                  )}

                  {activeDefense.status === "completed" && activeDefense.result?.report && (
                    <DefenseReportView report={activeDefense.result.report} t={t} />
                  )}
                </div>
              )}

              {!isMultiDefense && selected.summary && (
                <SingleDefenseStats summary={selected.summary} t={t} />
              )}

              {!isMultiDefense && singleReport && (
                <DefenseReportView report={singleReport} t={t} />
              )}
            </>
          )}
        </article>
      </div>
    </section>
  );
}

function SingleDefenseStats({ summary, t }: { summary: VideoAnalysisSummary; t: Copy }) {
  return (
    <div className="video-stats-grid">
      <div className={`video-stat ${summary.criticality || ""}`}>
        <span>{t.readiness}</span>
        <strong>
          {summary.readinessScore != null ? `${summary.readinessScore}/10` : "—"}
        </strong>
      </div>
      <div className="video-stat">
        <span>{t.speechRate}</span>
        <strong>
          {summary.speechWpm != null ? `${summary.speechWpm} ${t.wpmUnit}` : "—"}
        </strong>
      </div>
      <div className="video-stat">
        <span>{t.pausesPerMin}</span>
        <strong>{summary.pausesPerMin ?? "—"}</strong>
      </div>
      <div className="video-stat">
        <span>{t.pitchStd}</span>
        <strong>
          {summary.pitchStdSt != null ? `${summary.pitchStdSt} ${t.stUnit}` : "—"}
        </strong>
      </div>
      <div className="video-stat">
        <span>{t.qaRate}</span>
        <strong>
          {summary.qaWpm != null ? `${summary.qaWpm} ${t.wpmUnit}` : "—"}
        </strong>
      </div>
      <div className="video-stat">
        <span>{t.slidesRouge}</span>
        <strong>
          {summary.uniqueSlides != null
            ? `${summary.uniqueSlides} · ${summary.avgRougeL ?? 0}`
            : t.audioOnly}
        </strong>
      </div>
    </div>
  );
}

function DefenseReportView({ report, t }: { report: VideoAnalysisReport; t: Copy }) {
  return (
    <div className="video-report-body">
      <div className="video-verdict">
        <strong>{t.verdict}</strong>
        <p>{report.overall_verdict}</p>
        <small>
          {t.profile}: {report.delivery_and_qa_summary?.reading_profile || "—"} · {t.mode}: {report.meta?.mode || "offline"}
        </small>
      </div>

      {report.criteria_assessment && report.criteria_assessment.length > 0 && (
        <section className="video-section">
          <h3>{t.criteria}</h3>
          <div className="video-table-wrap">
            <table className="video-table">
              <thead>
                <tr>
                  <th>{t.colCriterion}</th>
                  <th>{t.colScore}</th>
                  <th>{t.colEvidence}</th>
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
          <h3>{t.recommendations}</h3>
          <ul className="video-list">
            {report.recommendations.map((rec, idx) => (
              <li key={idx}>
                <strong>[{rec.area}]</strong> {rec.issue} — {rec.action}
              </li>
            ))}
          </ul>
        </section>
      )}

      {report.soft_tips && report.soft_tips.length > 0 && (
        <section className="video-section">
          <h3>{t.softTips}</h3>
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
          <h3>{t.questions}</h3>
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
  );
}

function formatSize(bytes: number): string {
  const mb = bytes / (1024 * 1024);
  if (mb >= 1024) return `${(mb / 1024).toFixed(2)} GB`;
  if (mb >= 1) return `${mb.toFixed(1)} MB`;
  return `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

function formatHms(seconds: number): string {
  const sec = Math.max(0, Math.round(seconds));
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  const s = sec % 60;
  const pad = (v: number) => String(v).padStart(2, "0");
  return h > 0 ? `${pad(h)}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`;
}

function formatDate(value: string, lang: UiLanguage): string {
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return value;
  return d.toLocaleString(lang === "ru" ? "ru-RU" : "en-GB", {
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}
