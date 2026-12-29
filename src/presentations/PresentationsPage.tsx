import { useEffect, useRef, useState, type FormEvent } from "react";
import { api } from "../api";
import { useLanguage } from "../i18n";
import type { PresentationCheck, PresentationEvidence, PresentationJob, PresentationResult, PresentationRuntime } from "./types";
import { RevisionPlan } from "./RevisionPlan";
import "./presentations.css";
import { checkExplanation, scoreReason, scoreView } from "./reportState";

export function PresentationsPage() {
  const { language } = useLanguage();
  const t = (ru: string, en: string) => language === "ru" ? ru : en;
  const [runtime, setRuntime] = useState<PresentationRuntime | null>(null);
  const [jobs, setJobs] = useState<PresentationJob[]>([]);
  const [offset, setOffset] = useState(0);
  const [selected, setSelected] = useState<PresentationJob | null>(null);
  const selectedId = useRef<string | null>(null);
  const [result, setResult] = useState<PresentationResult | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [profile, setProfile] = useState("");
  const [model, setModel] = useState("");
  const useRC3 = model === runtime?.candidateModel;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [pollError, setPollError] = useState("");
  const [resultError, setResultError] = useState("");
  const fileInput = useRef<HTMLInputElement>(null);
  const mutation = useRef(false);

  async function connection(signal?: AbortSignal) {
    try {
      const data = await api.presentationStatus(signal);
      if (signal?.aborted) return;
      setRuntime(data);
      setProfile(old => old || data.profiles[0]?.id || "");
      setModel(old => data.models.some(item => item.id === old) ? old : data.model);
      setError("");
    } catch (e) { if (!signal?.aborted) setError((e as Error).message); }
  }
  useEffect(() => {
    const abort = new AbortController();
    void connection(abort.signal);
    return () => abort.abort();
  }, []);

  useEffect(() => {
    const abort = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function tick() {
      try {
        const id = selectedId.current;
        const [items, current] = await Promise.all([
          api.presentationJobs(offset, abort.signal),
          id ? api.presentationJob(id, abort.signal) : Promise.resolve(null),
        ]);
        if (abort.signal.aborted) return;
        setJobs(items);
        if (current && selectedId.current === current.id) setSelected(current);
        setPollError("");
      } catch (e) { if (!abort.signal.aborted) setPollError((e as Error).message); }
      if (!abort.signal.aborted) timer = setTimeout(tick, 2000);
    }
    void tick();
    return () => { abort.abort(); clearTimeout(timer); };
  }, [offset]);

  useEffect(() => {
    const abort = new AbortController();
    setResult(null); setResultError("");
    if (selected?.resultAvailable) {
      void api.presentationResult(selected.id, abort.signal).then(value => {
        if (!abort.signal.aborted) setResult(value);
      }).catch(e => { if (!abort.signal.aborted) setResultError((e as Error).message); });
    }
    return () => abort.abort();
  }, [selected?.id, selected?.attempts, selected?.resultAvailable]);

  function open(job: PresentationJob) { selectedId.current = job.id; setSelected(job); }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!file || !model || mutation.current || !runtime?.ok) return;
    setError("");
    if (!file.name.toLowerCase().endsWith(".pdf") || !file.size || file.size > runtime.maxFileSizeMb * 1024 * 1024) {
      setError(t(`Нужен непустой PDF размером до ${runtime.maxFileSizeMb} МБ.`, `Use a non-empty PDF up to ${runtime.maxFileSizeMb} MB.`));
      return;
    }
    mutation.current = true; setBusy(true);
    try {
      const body = new FormData();
      body.append("file", file); body.append("profile", profile); body.append("language", "ru");
      body.append("model", model);
      if (useRC3) body.append("candidate", "true");
      const created = await api.createPresentationJob(body);
      setOffset(0);
      setJobs(old => [created, ...old.filter(job => job.id !== created.id)].slice(0, 50));
      open(created); setFile(null);
      if (fileInput.current) fileInput.current.value = "";
    } catch (e) { setError((e as Error).message); }
    finally { mutation.current = false; setBusy(false); }
  }

  async function retry(job: PresentationJob) {
    if (mutation.current) return;
    mutation.current = true; setBusy(true); setError("");
    try {
      const updated = await api.retryPresentation(job.id);
      setJobs(old => old.map(item => item.id === updated.id ? updated : item)); open(updated);
    } catch (e) { setError((e as Error).message); }
    finally { mutation.current = false; setBusy(false); }
  }

  const labels = {
    queued: t("В очереди", "Queued"), running: t("Проверяется", "Running"), completed: t("Завершена", "Completed"),
    partial: t("Частичный результат", "Partial result"), failed: t("Ошибка", "Failed"),
  };
  const activeProfile = runtime?.profiles.find(item => item.id === profile);
  return <section className="page pr-page">
    <div className="page-title"><div><h1>{t("Проверка презентаций", "Presentation check")}</h1>
      <p>{t("Структура, содержание и визуальная подача — с подтверждением замечаний по слайдам.", "Structure, content, and visual presentation, with findings checked against the slides.")}</p>
    </div></div>
    {error && <p role="alert" className="pr-error">{error}</p>}
    {!runtime && !error && <p role="status">{t("Загружаем критерии проверки…", "Loading review criteria…")}</p>}
    {runtime && !runtime.ok && <div role="status" className="panel pr-notice"><strong>{t("Проверка пока недоступна", "Review is unavailable")}</strong><p>{runtime.error}</p></div>}
    <form className="panel pr-upload" onSubmit={submit}>
      <h2>{t("Новая проверка", "New review")}</h2>
      <label><span>{t("Презентация PDF", "PDF presentation")}</span><input ref={fileInput} type="file" accept=".pdf,application/pdf" disabled={busy}
        onChange={event => setFile(event.target.files?.[0] || null)} /></label>
      <div className="form-grid"><label><span>{t("Профиль проверки", "Review profile")}</span>
        <select value={profile} disabled={busy} onChange={event => setProfile(event.target.value)}>
          {runtime?.profiles.map(item => <option value={item.id} key={item.id}>{language === "en" && item.id === "project-presentation" ? "Project presentation" : item.label}</option>)}
        </select></label>
        <label><span>{t("Модель", "Model")}</span>
          <select value={model} disabled={busy || !runtime?.ok} onChange={event => setModel(event.target.value)}>
            {runtime?.models.map(item => <option value={item.id} key={item.id}>{item.label}</option>)}
          </select>
        </label></div>
      {runtime && useRC3 && !runtime.candidateOcr && <p role="status" className="pr-notice">{t("Tesseract недоступен. Читаемость растровых вставок будет проверена частично.", "Tesseract unavailable. Raster checks will be limited.")}</p>}
      {activeProfile && <details className="pr-criteria"><summary>{t("Критерии проверки", "Review criteria")} · {activeProfile.rules.length}</summary>
        <p className="hint">{t("Замечания по перегруженности текста — рекомендации и не влияют на итоговый балл.", "Text density findings are recommendations and do not affect the overall score.")}</p>
        {activeProfile.rules.map(rule => <details key={rule.id}><summary><strong>{rule.id}</strong> · {rule.requirement}</summary>
          <p><strong>{t("Корректно", "Correct")}: </strong>{rule.correct}</p><p><strong>{t("Некорректно", "Incorrect")}: </strong>{rule.incorrect}</p></details>)}
      </details>}
      {runtime && <p className="hint">PDF ≤ {runtime.maxFileSizeMb} {t("МБ", "MB")} · ≤ {runtime.maxPages} {t("слайдов", "slides")} · Reviewer {useRC3 ? "full" : runtime.legacyReviewerMode ?? runtime.reviewerMode}<br />
        {t("Слайды отправляются настроенному провайдеру модели. Проверка может быть платной.", "Slides are sent to the configured model provider. Review may incur charges.")}</p>}
      <button className="button primary" type="submit" disabled={busy || !file || !runtime?.ok || !profile || !model}>{busy ? t("Отправляем…", "Submitting…") : t("Проверить презентацию", "Check presentation")}</button>
    </form>
    <div className="pr-workspace"><aside className="panel pr-history"><h2>{t("История проверок", "Review history")}</h2>
      {pollError && <p role="alert" className="pr-error">{pollError}</p>}
      {!jobs.length && <p className="hint">{t("Здесь появятся загруженные презентации.", "Uploaded presentations will appear here.")}</p>}
      {jobs.map(job => <button type="button" key={job.id} className={`pr-job ${selected?.id === job.id ? "selected" : ""}`} onClick={() => open(job)}>
        <strong>{job.originalName}</strong><span className={`pr-status ${job.status}`}>{labels[job.status]}</span>
        <small>{new Date(job.createdAt).toLocaleString(language)} · {job.pageCount} {t("слайдов", "slides")}</small></button>)}
      <div className="actions"><button className="button secondary" disabled={!offset} onClick={() => setOffset(old => Math.max(0, old - 50))}>{t("Назад", "Previous")}</button>
        <button className="button secondary" disabled={jobs.length < 50} onClick={() => setOffset(old => old + 50)}>{t("Далее", "Next")}</button></div>
    </aside><div className="pr-detail">{selected ? <>
      <section className="panel"><div className="row between"><h2>{selected.candidate && result?.revisionPlan?.version && result.revisionPlan.version + " · "}{selected.originalName}</h2><span className={`pr-status ${selected.status}`}>{labels[selected.status]}</span></div>
        <p>{t("Попытка", "Attempt")} {selected.attempts} · {selected.model}{selected.reviewerMode && ` · Reviewer ${selected.reviewerMode}`}</p>
        {["queued", "running"].includes(selected.status) && <><progress max={100} value={selected.progress} aria-label={t("Ход проверки", "Review progress")} /><p role="status">{selected.progressMessage}</p></>}
        {selected.error && <p className="pr-error">{selected.error}</p>}
        <div className="actions">
          {["failed", "partial"].includes(selected.status) && <button className="button secondary" disabled={busy} onClick={() => void retry(selected)}>{t("Повторить проверку", "Retry review")}</button>}
          {selected.resultAvailable && result?.revisionPlan && <a className="button primary" href={api.presentationDownloadUrl(selected.id, "report.pdf?view=plan")}>{t("План правок · PDF", "Revision plan · PDF")}</a>}
          {selected.resultAvailable && <a className="button secondary" href={api.presentationDownloadUrl(selected.id, "report.pdf")}>{t("Полный отчёт · PDF", "Full report · PDF")}</a>}
          {selected.resultAvailable && <a className="button secondary" href={api.presentationDownloadUrl(selected.id, "report.json")}>{t("Скачать JSON", "Download JSON")}</a>}
          {selected.snapshotAvailable && <a className="button secondary" href={api.presentationDownloadUrl(selected.id, "snapshot")} target="_blank" rel="noreferrer">{t("Извлечённые данные", "Extracted data")}</a>}
        </div></section>
      {resultError && <p role="alert" className="pr-error">{resultError}</p>}
      {result && <PresentationReport key={`${selected.id}:${selected.attempts}`} job={selected} value={result} />}
    </> : <div className="panel"><p>{t("Загрузите презентацию или выберите проверку из истории.", "Upload a presentation or select a saved review.")}</p></div>}</div></div>
  </section>;
}

function PresentationReport({ job, value }: { job: PresentationJob; value: PresentationResult }) {
  const { language } = useLanguage();
  const t = (ru: string, en: string) => language === "ru" ? ru : en;
  const [filter, setFilter] = useState("all");
  const [slideNumber, setSlideNumber] = useState(value.snapshot.slides[0]?.number || 1);
  const [highlight, setHighlight] = useState<PresentationEvidence | null>(null);
  const sourcePanel = useRef<HTMLElement>(null);
  const slide = value.snapshot.slides.find(item => item.number === slideNumber);
  const analysis = value.slides.find(item => item.number === slideNumber)?.analysis;
  const labels: Record<PresentationCheck["status"], string> = {
    pass: t("Выполнено", "Passed"), violation: t("Замечание", "Finding"), uncertain: t("Неопределённо", "Uncertain"),
    not_applicable: t("Не применяется", "Not applicable"), not_checked: t("Не проверено", "Not checked"),
  };
  const published = value.revisionPlan?.version === "RC3" ? value.revisionPlan : undefined;
  const checks = value.checks.filter(check => filter === "all" || check.status === filter);
  const bbox = highlight?.bbox;
  const score = scoreView(value);
  const unresolvedDiagnostics = value.diagnostics.filter(item => !item.recovered);
  function showEvidence(evidence: PresentationEvidence) {
    setSlideNumber(evidence.slideNumber); setHighlight(evidence);
    sourcePanel.current?.scrollIntoView({ behavior: "smooth", block: "start" });
  }
  return <div className="pr-report">
    {value.revisionPlan && <RevisionPlan plan={value.revisionPlan} showEvidence={showEvidence} />}
    <section className="panel"><h2>{t("Результаты проверки", "Review results")}</h2>
      <p className="pr-score">{score.value === null ? "—" : score.value}<span> / 100</span></p>
      <p>{t("Покрытие проверок", "Review coverage")}: {Math.round(value.score.coverage * 100)}%</p>
      {value.score.requirementCoverage !== undefined && <p className="hint">{t("Покрытие требований, влияющих на балл", "Coverage of requirements included in the score")}: {Math.round(value.score.requirementCoverage * 100)}%</p>}
      {value.outcome !== "completed" && <p className="pr-notice">{t("Проверка неполная. Итоговый балл не выставлен; неопределённые результаты требуют внимания.", "The review is incomplete. The overall score is withheld; uncertain results need attention.")}</p>}
      {value.completion && <div>
        <p>{t("Техническая полнота проверок", "Technical check completeness")}: {Math.round(value.completion.technicalCoverage * 100)}%
          {!value.completion.technicalComplete && ` · ${t("Есть незавершённые проверки или этапы", "Some checks or stages are incomplete")}`}</p>
        <p>{t("Содержательная определённость", "Content determinacy")}: {Math.round(value.completion.contentCoverage * 100)}%</p>
      </div>}
      {score.value === null && <>
        {score.reasons.map(code => <p className="pr-notice" key={code}>{scoreReason(code, language === "en")}</p>)}
        {score.range && <p>{t("Потенциальный диапазон", "Potential range")}: {score.range.lower}–{score.range.upper} / 100.
          {" "}{t("Не итоговая оценка. При условии, что уже определённые решения не изменятся.", "Not a final score. Assumes already resolved decisions remain unchanged.")}</p>}
      </>}
      {!!value.conflicts?.length && <div className="pr-notice"><h3>{t("Конфликты результатов — проверить вручную", "Result conflicts — manual review")}</h3>
        {value.conflicts.map(conflict => <p key={conflict.id}>{language === "ru" ? conflict.message : "A claim of missing comparison may conflict with source-linked results from another check. Manual review is needed."}
          {" "}{conflict.checkIds.join(", ")} · {t("слайды", "slides")} {conflict.slideNumbers.join(", ")}</p>)}
      </div>}
      <p className="pr-prewrap">{value.summary}</p>
      {unresolvedDiagnostics.length > 0 && <p className="hint">{t("Не все этапы завершились успешно. Подробности сохранены в JSON.", "Some stages did not finish successfully. Details are saved in the JSON report.")}</p>}
      {value.diagnostics.length > 0 && !unresolvedDiagnostics.length && <p className="hint">{t("Пропущенные наблюдения восстановлены. История сохранена в JSON.", "Missing observations were recovered. The history is saved in the JSON report.")}</p>}
      {[...new Set(unresolvedDiagnostics.map(item => item.message).filter(Boolean))].map(message => <p className="pr-error" key={message}>{message}</p>)}
      <details><summary>{t("Структура презентации", "Presentation structure")}</summary><ol>{value.structure.map((section, index) => <li key={index}>{section.title} · {section.slideNumbers.join(", ")}</li>)}</ol></details>
    </section>
    <section ref={sourcePanel} className="panel pr-source"><h3>{t("Исходные слайды", "Source slides")}</h3>
      <label><span>{t("Слайд", "Slide")}</span><select value={slideNumber} onChange={event => { setSlideNumber(Number(event.target.value)); setHighlight(null); }}>
        {value.snapshot.slides.map(item => <option key={item.number} value={item.number}>{item.number} · {value.slides.find(row => row.number === item.number)?.analysis?.title || t("Без заголовка", "Untitled")}</option>)}</select></label>
      {slide && <div className="pr-image"><img src={api.presentationImageUrl(job.id, slideNumber)} alt={`${t("Слайд", "Slide")} ${slideNumber}`} />
        {bbox && <div className="pr-highlight" style={{ left: `${100*bbox[0]/slide.width}%`, top: `${100*bbox[1]/slide.height}%`, width: `${100*(bbox[2]-bbox[0])/slide.width}%`, height: `${100*(bbox[3]-bbox[1])/slide.height}%` }} />}</div>}
      {highlight && <blockquote className="pr-prewrap">{highlight.quote || highlight.observation}</blockquote>}
      {analysis && <p className="pr-prewrap">{analysis.description}</p>}
      <details><summary>{t("Извлечённый текст", "Extracted text")}</summary><p className="pr-prewrap">{slide?.text || t("Текст доступен только на изображении слайда.", "Text is available only in the slide image.")}</p></details>
    </section>
    <section className="panel"><div className="row between"><h3>{t("Проверки по критериям", "Criterion results")}</h3>
      <select value={filter} aria-label={t("Фильтр результатов", "Result filter")} onChange={event => setFilter(event.target.value)}><option value="all">{t("Все", "All")} · {value.checks.length}</option>
        {Object.entries(labels).map(([status, label]) => <option key={status} value={status}>{label} · {value.score.counts[status] || 0}</option>)}</select></div>
      {!checks.length && <p className="hint">{t("Нет результатов с таким статусом.", "No results with this status.")}</p>}
      {checks.map(check => <details className="pr-check" key={check.id}><summary><span><strong>{check.ruleId}</strong> · {check.scope === "deck" ? t("Вся презентация", "Whole presentation") : `${t("Слайд", "Slide")} ${check.slideNumbers[0]}`}</span>
        <span className={`pr-status ${check.status}`}>{check.conflictIds?.length ? t("Конфликт — проверить", "Conflict — review") : check.kind === "recommendation" && check.status === "violation" ? t("Рекомендация", "Recommendation") : labels[check.status]}</span></summary>
        <p><strong>{value.criteria.rules.find(rule => rule.id === check.ruleId)?.requirement}</strong></p>
        {published && !["pass","not_applicable"].includes(check.status)
          ? <p className="hint">{t("Формулировки и связанные слайды приведены в плане правок.", "See the revision plan for edits and linked slides.")}</p>
          : <p className="pr-prewrap">{checkExplanation(check, language === "en")}</p>}
        {check.technicalStatus === "incomplete" && <p className="pr-notice">{t("Проверка технически неполна: проверьте источники и ошибки ниже.", "This check is technically incomplete: review the sources and errors below.")}</p>}
        {!!check.conflictIds?.length && <p className="pr-notice">{t("Решение конфликтует с другими результатами и требует ручного рассмотрения.", "This decision conflicts with other results and needs manual review.")}</p>}
        {(check.initialAssessment || (check.evidenceStatus === "rejected" && !check.reviewDecisions?.length)) && <details className="hint"><summary>{t("История проверки решения", "Decision review history")}</summary><p>{check.initialAssessment?.explanation || check.explanation}</p>
          {check.reviewDecisions?.map((revision, index) => <p key={index}>{revision.assessment.status} → {revision.finalStatus}
            {revision.correction && <> · {t("Коррекция", "Correction")}: {revision.correction.status} · {revision.correction.explanation}</>}</p>)}
        </details>}
        {check.evidence.map((evidence, index) => <blockquote key={index}><p className="pr-prewrap">{evidence.quote || evidence.observation}</p><button className="button secondary" onClick={() => showEvidence(evidence)}>{t("Показать слайд", "Show slide")} {evidence.slideNumber}</button></blockquote>)}
        {check.verification && <div className="hint"><strong>{t("Проверка доказательств", "Evidence review")}: </strong>{check.evidenceStatus === "confirmed" ? t("Подтверждено", "Confirmed") : check.evidenceStatus === "rejected" ? t("Замечание отклонено", "Finding rejected") : t("Недостаточно данных", "Insufficient evidence")}<p>{check.verification.reasons.join(" ")}</p></div>}
        {check.validationErrors.map((message, index) => <p className="hint" key={index}>{message}</p>)}
      </details>)}
    </section>
  </div>;
}
