import { useRef, useState } from "react";
import { api } from "../api";
import { useLanguage } from "../i18n";
import type { CheckProfile, Health, Job } from "../types";

interface Props {
  health: Health;
  prompt: string;
  mapPrompt: string;
  profile: CheckProfile;
  model: string;
  criteria: string;
  onProfileChange: (value: CheckProfile) => void;
  onModelChange: (value: string) => void;
  onCriteriaChange: (value: string) => void;
  onOpenPrompt: () => void;
  onOpenRules?: () => void;
  onCreated: (jobs: Job[]) => void;
  onError: (message: string) => void;
}

export function CheckPage(props: Props) {
  const { language } = useLanguage();
  const t = language === "ru" ? {
    onlyPdfDocx: "Поддерживаются только PDF и DOCX.", title: "Проверка", developerDesc: "Режим разработчика: карта будет принята автоматически, затем все работы последовательно пройдут полную проверку без вашего участия.", normalDesc: "Сначала выбранная модель выделит крупные смысловые фрагменты. Проверка правил начнётся только после вашего подтверждения структуры.", openrouter: "OpenRouter не настроен: добавьте OPENROUTER_API_KEY в файл .env и перезапустите сервер.", host: "Host LLM не готов", hostFallback: "провайдер не авторизован.", profile: "Набор правил", core: "Ядро", full: "Полный", coreHint: "Основные строгие правила.", fullHint: "Ядро и расширенные рекомендации.", model: "Модель", free: "Бесплатные модели", production: "Для production", prompts: "Два прозрачных промпта", map: "Карта", rules: "правила", chars: "символов", openPrompts: "Открыть промпты", developer: "Режим разработчика · автопроверка", developerHint: "Для массовых регрессионных прогонов. Структура каждого файла принимается автоматически и проверка запускается сразу. Неоднозначные элементы карты не скрываются: связанные правила останутся uncertain. Если границы карты недействительны, конкретная работа остановится на ручной проверке.", drop: "Перетащите PDF или DOCX", choose: "или нажмите, чтобы выбрать файлы", files: "Файлы", clear: "Очистить", remove: "Удалить", extra: "Дополнительные требования", onePerLine: "Одно правило на строку", extraHint: "Оставьте поле пустым, если дополнительных правил нет.", adding: "Добавление…", auto: "Запустить автопроверку", prepare: "Подготовить структуру", extract: "Выделить структуру"
  } : {
    onlyPdfDocx: "Only PDF and DOCX files are supported.", title: "Thesis check", developerDesc: "Developer mode: the document map is accepted automatically and all files are checked sequentially without manual confirmation.", normalDesc: "The selected model first extracts major semantic sections. Rule checking starts after you confirm the document structure.", openrouter: "OpenRouter is not configured: add OPENROUTER_API_KEY to .env and restart the server.", host: "Host LLM is not ready", hostFallback: "provider is not authenticated.", profile: "Rule set", core: "Core", full: "Full set", coreHint: "Primary strict rules.", fullHint: "Core rules plus extended recommendations.", model: "Model", free: "Free models", production: "Production", prompts: "Two transparent prompts", map: "Map", rules: "rules", chars: "characters", openPrompts: "Open prompts", developer: "Developer mode · automatic check", developerHint: "For regression runs. Each document structure is accepted automatically and checking starts immediately. Ambiguous map elements remain visible and related rules stay uncertain. Invalid boundaries stop that file for manual review.", drop: "Drop PDF or DOCX files here", choose: "or click to choose files", files: "Files", clear: "Clear", remove: "Remove", extra: "Additional requirements", onePerLine: "One rule per line", extraHint: "Leave empty if there are no additional requirements.", adding: "Adding…", auto: "Run automatic check", prepare: "Prepare structure", extract: "Extract structure"
  };
  const vkrcheck = props.profile === "vkrcheck";
  const video = props.profile === "video";
  const vkrcheckLabel = language === "ru" ? "VkrCheck (6 критериев)" : "VkrCheck (6 criteria)";
  const profileHint = video
    ? (language === "ru" ? "MVP: 15 критериев по транскрипту. Слайды и изображение недоступны; метки времени сохраняются в PDF." : "MVP: 15 transcript criteria. Slides and video are unavailable; timestamps remain in the PDF.")
    : vkrcheck
    ? (language === "ru" ? "Шесть критериев структуры и содержания магистерской ВКР." : "Six criteria for the structure and content of a master's thesis.")
    : props.profile === "itmo_master"
      ? (language === "ru" ? "Требования ИТМО, версия 4.0 (2022). Непроверенные требования показаны отдельно." : "ITMO requirements v4.0 (2022). Unchecked requirements are listed separately.")
    : props.profile === "core" ? t.coreHint : t.fullHint;
  const [files, setFiles] = useState<File[]>([]);
  const [sending, setSending] = useState(false);
  const [developerMode, setDeveloperMode] = useState(() => localStorage.getItem("osaDeveloperMode") === "1");
  const inputRef = useRef<HTMLInputElement>(null);
  const selectedModel = props.health.models.find((item) => item.id === props.model);
  const selectedProviderConfigured = selectedModel ? props.health.configured[selectedModel.provider] : false;
  const freeModels = props.health.models.filter((item) => item.tier === "free");
  const productionModels = props.health.models.filter((item) => item.tier === "production");

  function addFiles(input: FileList | File[]) {
    const incoming = Array.from(input);
    const accepted = incoming.filter((file) => video ? /\.pdf$/i.test(file.name) : /\.(pdf|docx)$/i.test(file.name));
    setFiles((current) => {
      const next = [...current];
      for (const file of accepted) if (!next.some((item) => item.name === file.name && item.size === file.size)) next.push(file);
      return next.slice(0, 30);
    });
    if (accepted.length !== incoming.length) props.onError(video ? (language === "ru" ? "Для видеодоклада нужен PDF с текстовым слоем." : "The video check needs a PDF with a text layer.") : t.onlyPdfDocx);
  }

  async function submit() {
    if (!files.length || sending) return;
    setSending(true);
    try {
      const body = new FormData();
      files.forEach((file) => body.append("files", file));
      body.append("model", props.model);
      body.append("profile", props.profile);
      body.append("prompt", props.prompt);
      body.append("mapPrompt", props.mapPrompt);
      body.append("additionalCriteria", vkrcheck ? "" : props.criteria);
      body.append("developerMode", !video && developerMode ? "true" : "false");
      const created = await api.createJobs(body);
      setFiles([]);
      props.onCreated(created);
    } catch (error) { props.onError((error as Error).message); }
    finally { setSending(false); }
  }

  const providerError = selectedModel?.provider === "host"
    ? `${t.host}: ${props.health.host?.detail || t.hostFallback}`
    : t.openrouter;

  return <section className="page narrow">
    <div className="page-title"><div><h1>{video ? (language === "ru" ? "Проверка видеодоклада" : "Video presentation check") : t.title}</h1><p>{video ? (language === "ru" ? "Загрузите PDF с транскриптом. Проверка начнётся сразу: карта диссертации для записи речи не нужна." : "Upload a transcript PDF. The check starts directly without a thesis document map.") : vkrcheck ? (developerMode ? (language === "ru" ? "Критерии магистерской ВКР из VkrCheck. В режиме разработчика карта документа принимается автоматически." : "Master's thesis criteria from VkrCheck. Developer mode accepts the document map automatically.") : language === "ru" ? "Критерии магистерской ВКР из VkrCheck. После загрузки подтвердите карту документа, затем начнётся проверка." : "Master's thesis criteria from VkrCheck. Confirm the document map after upload to start the review.") : developerMode ? t.developerDesc : t.normalDesc}</p></div></div>
    {vkrcheck && <div className="panel vkr-criteria">
      <div className="vkr-criteria-heading">
        <div><h2>{language === "ru" ? "Что проверяем" : "Review criteria"}</h2><p>{language === "ru" ? "Шесть критериев по структуре и содержанию магистерской ВКР." : "Six criteria for the structure and content of a master's thesis."}</p></div>
        {props.onOpenRules && <button className="button secondary" type="button" onClick={props.onOpenRules}>{language === "ru" ? "Все правила" : "All rules"}</button>}
      </div>
      <div className="vkr-criteria-grid">
        <div><span>01</span><strong>{language === "ru" ? "Разделы" : "Sections"}</strong><p>{language === "ru" ? "Введение, заключение, список источников и от 2 до 8 основных глав." : "Introduction, conclusion, references, and 2 to 8 main chapters."}</p></div>
        <div><span>02</span><strong>{language === "ru" ? "Объём" : "Minimums"}</strong><p>{language === "ru" ? "Не менее 500 символов во введении и пяти источников в списке." : "At least 500 characters in the introduction and five references."}</p></div>
        <div><span>03</span><strong>{language === "ru" ? "Содержание" : "Content"}</strong><p>{language === "ru" ? "Полнота введения и соответствие содержания каждой главы её названию." : "A complete introduction and chapter content that matches each chapter title."}</p></div>
      </div>
    </div>}
    {!selectedProviderConfigured && <div className="inline-error">{providerError}</div>}

    <div className="panel form-grid">
      <label><span>{t.profile}</span><select value={props.profile} onChange={(event) => {
        const next = event.target.value as CheckProfile;
        if (next === "video") setFiles((current) => current.filter((file) => /\.pdf$/i.test(file.name)));
        props.onProfileChange(next);
      }}>
        <option value="core">{t.core} · {props.health.knowledge.coreCount}</option><option value="full">{t.full} · {props.health.knowledge.fullCount}</option>
        <option value="vkrcheck">{vkrcheckLabel}</option>
        <option value="itmo_master">ВКР ИТМО (магистратура) · {props.health.knowledge.itmoMasterCount}</option>
        <option value="video">{language === "ru" ? "Видеодоклад (транскрипт, MVP)" : "Video presentation (transcript, MVP)"} · {props.health.knowledge.videoCount}</option>
      </select><small>{profileHint}</small></label>
      <label><span>{t.model}</span><select value={props.model} onChange={(event) => props.onModelChange(event.target.value)}>
        <optgroup label={t.free}>{freeModels.map((item) => <option key={item.id} value={item.id}>{item.label}</option>)}</optgroup>
        <optgroup label={t.production}>{productionModels.map((item) => <option key={item.id} value={item.id}>{item.label}</option>)}</optgroup>
      </select><small>{selectedModel?.note}</small>{selectedModel?.tier === "free"}</label>
    </div>

    <div className="panel prompt-summary">
      <div><strong>{t.prompts}</strong><p>{t.map}: {props.mapPrompt.length.toLocaleString(language === "ru" ? "ru" : "en")} {t.chars}; {t.rules}: {props.prompt.length.toLocaleString(language === "ru" ? "ru" : "en")} {t.chars}.</p></div>
      <button className="button secondary" onClick={props.onOpenPrompt}>{t.openPrompts}</button>
    </div>

    {!video && <label className="panel developer-toggle">
      <input type="checkbox" checked={developerMode} onChange={(event) => { const checked = event.target.checked; setDeveloperMode(checked); localStorage.setItem("osaDeveloperMode", checked ? "1" : "0"); }} />
      <span><strong>{t.developer}</strong><small>{t.developerHint}</small></span>
    </label>}

    <div className="dropzone" onClick={() => inputRef.current?.click()} onDragOver={(event) => event.preventDefault()} onDrop={(event) => { event.preventDefault(); addFiles(event.dataTransfer.files); }}>
      <input ref={inputRef} type="file" accept={video ? ".pdf" : ".pdf,.docx"} multiple onChange={(event) => event.target.files && addFiles(event.target.files)} />
      <strong>{video ? (language === "ru" ? "Перетащите PDF с транскриптом" : "Drop transcript PDFs here") : t.drop}</strong><span>{t.choose}</span>
    </div>

    {files.length > 0 && <div className="panel file-list">
      <div className="row between"><strong>{t.files}: {files.length}</strong><button className="text-button" onClick={() => setFiles([])}>{t.clear}</button></div>
      {files.map((file, index) => <div className="file-item" key={`${file.name}-${file.size}`}><span>{file.name}</span><small>{formatBytes(file.size, language)}</small><button aria-label={t.remove} onClick={() => setFiles((items) => items.filter((_, itemIndex) => itemIndex !== index))}>×</button></div>)}
    </div>}

    {!vkrcheck && <label className="panel block-label"><span>{t.extra}</span><textarea value={props.criteria} onChange={(event) => props.onCriteriaChange(event.target.value)} rows={5} placeholder={t.onePerLine} /><small>{t.extraHint}</small></label>}
    <div className="actions end"><button className="button primary" disabled={!files.length || sending} onClick={submit}>{sending ? t.adding : video || developerMode ? (files.length > 1 ? `${t.auto} (${files.length})` : t.auto) : files.length > 1 ? `${t.prepare} (${files.length})` : t.extract}</button></div>
  </section>;
}

function formatBytes(bytes: number, language: "ru" | "en") { return new Intl.NumberFormat(language === "ru" ? "ru" : "en", { maximumFractionDigits: 1, style: "unit", unit: "megabyte" }).format(bytes / 1024 / 1024); }
