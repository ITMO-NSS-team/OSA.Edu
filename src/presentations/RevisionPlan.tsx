import { useState } from "react";
import { useLanguage } from "../i18n";
import type { PresentationEvidence, PresentationResult, RevisionCard } from "./types";

export function RevisionPlan({ plan, showEvidence }: {
  plan: NonNullable<PresentationResult["revisionPlan"]>;
  showEvidence: (e: PresentationEvidence) => void;
}) {
  const { language } = useLanguage();
  const t = (ru: string, en: string) => language === "ru" ? ru : en;
  const [done, setDone] = useState<Set<string>>(new Set());
  const [page, setPage] = useState(0);
  const [hideDone, setHideDone] = useState(false);
  const pages = Array.from(new Set(plan.cards.flatMap(c => [
    ...c.targets, ...c.sources, ...c.repeats.map(ref => ref.slideNumber),
  ]))).sort((a, b) => a - b);
  const visible = plan.cards.filter(c => (!hideDone || !done.has(c.items[0].id)) &&
    (!page || c.targets.includes(page) || c.sources.includes(page) || c.repeats.some(ref => ref.slideNumber === page)));
  const current = plan.version === "RC3";
  const sections: Partial<Record<RevisionCard["section"], string>> = current ? {
    fix: t("Необходимо исправить", "Required edits"),
    review: t("Необходимо уточнить", "Questions to resolve"),
    advice: t("Рекомендуется улучшить", "Suggestions"),
  } : {
    fix: t("Что исправить", "Edits"),
    advice: t("Что можно улучшить", "Suggestions"),
    review: t("Что стоит перепроверить", "Questions to check"),
    missing: t("Не удалось проверить", "Unchecked items"),
  };
  function details(item: RevisionCard["items"][number]) {
    return <div key={item.id}>
      <p className="pr-prewrap">{item.text}</p>
      {item.supplements?.map(part => <div className="pr-related" key={part.id}>
        <strong>{part.rule}{part.targets.map(n => " · " + t("Слайд ", "Slide ") + n)}</strong>
        <p className="pr-prewrap">{part.text}</p>
      </div>)}
      {!!item.evidence.length && <details>
        <summary>{t("Доказательства", "Evidence")} · {item.evidence.length}</summary>
        {item.evidence.map((ref, i) => <blockquote key={i}>
          <p className="pr-prewrap">{ref.quote || ref.observation}</p>
          <button type="button" className="button secondary" onClick={() => showEvidence(ref)}>
            {t("Показать слайд", "Show slide")} {ref.slideNumber}
          </button>
        </blockquote>)}
      </details>}
    </div>;
  }
  return <section className="panel pr-plan">
    <h2>{t("План правок", "Revision plan")}</h2>
    {plan.warnings?.map(w => <p className="pr-notice" key={w}>{w}</p>)}
    {plan.incomplete && !plan.warnings?.length && <p className="pr-notice">{t("Проверка неполная. Сверьте спорные пункты с презентацией.", "Incomplete review. Check unresolved items against your slides.")}</p>}
    {!plan.cards.length ? (!plan.warnings?.length && <p>{t("В результатах проверки нет замечаний.", "No edits recorded.")}</p>) :
      <p className="hint">{t("Просмотрено за этот сеанс", "Reviewed this session")} · {done.size} / {plan.cards.length}</p>}
    {!!plan.cards.length && <div className="pr-plan-controls">
      {!!pages.length && <label>{t("Связь со слайдом", "Linked slide")}
        <select value={page} onChange={event => setPage(Number(event.target.value))}>
          <option value={0}>{t("Все слайды", "All slides")}</option>
          {pages.map(n => <option key={n} value={n}>{n}</option>)}
        </select>
      </label>}
      <label><input type="checkbox" checked={hideDone} onChange={e => setHideDone(e.target.checked)} />
        {t("Скрыть просмотренные", "Hide reviewed")}
      </label>
    </div>}
    {!visible.length && !!plan.cards.length && <p>{t("По текущему фильтру пунктов нет.", "No items match this filter.")}</p>}
    {Object.entries(sections).map(([section, title]) => {
      const cards = visible.filter(c => c.section === section);
      if (!cards.length) return null;
      return <details key={section} className={current ? "pr-action-" + section : ""} open={!!page || section === "fix" || section === (current ? "review" : "advice") || !visible.some(c => c.section !== "advice")}>
        <summary>{title} · {cards.length}</summary>
        {cards.map(card => {
          const [lead, ...others] = card.items;
          return <article className="pr-check" key={lead.id}>
            <label><input type="checkbox" checked={done.has(lead.id)} onChange={event => {
              const next = new Set(done);
              if (event.target.checked) next.add(lead.id); else next.delete(lead.id);
              setDone(next);
            }}/><strong>{card.title}</strong></label>
            <p className="hint">{card.rules.join(", ")}
              {!!card.targets.length && <> · <strong>{t("Место правки", "Edit on slide")} {card.targets[0]}</strong>
              {card.targets.length > 1 && <> · {t("Связанные слайды", "Related slides")} {card.targets.slice(1).join(", ")}</>}</>}
              {!!card.sources.length && <> · {t("Источники", "Sources")} {card.sources.join(", ")}</>}
            </p>
            {card.notes.map(note => <p className="pr-notice" key={note}>{note}</p>)}
            {details(lead)}
            {!!lead.evidence.length && <div className="actions">
              {Array.from(new Set(lead.evidence.map(e => e.slideNumber))).map(n =>
                <button key={n} type="button" className="button secondary"
                  onClick={() => showEvidence(lead.evidence.find(e => e.slideNumber === n)!)}>
                  {t("Слайд", "Slide")} {n}
                </button>
              )}
            </div>}
            {card.repeats.map(ref => <blockquote key={ref.slideNumber}>
              <p>{ref.observation}</p>
              <button type="button" className="button secondary" onClick={() => showEvidence(ref)}>
                {t("Сверьте также слайд", "Also check slide")} {ref.slideNumber}
              </button>
            </blockquote>)}
            {!!card.details?.length && <details>
              <summary>{t("Уточнения до объединения", "Details before merging")} · {card.details.length}</summary>
              {card.details.map(item => <div key={item.id} className="pr-related">
                <strong>{item.rule} · {item.status === "recommendation" ? t("Совет", "Advice") :
                  item.status === "uncertain" ? t("Вопрос", "Question") : t("Замечание", "Finding")}</strong>
                {details(item)}
              </div>)}
            </details>}
            {!!others.length && <details>
              <summary>{t("Связанные замечания", "Related comments")} · {others.length}</summary>
              {others.map(item => <div key={item.id} className="pr-related">
                <strong>{item.rule}{item.targets.map(n => " · " + t("Слайд ", "Slide ") + n)}</strong>
                {details(item)}
              </div>)}
            </details>}
          </article>;
        })}
      </details>;
    })}
  </section>;
}
