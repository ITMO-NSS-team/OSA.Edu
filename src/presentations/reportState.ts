import type { PresentationCheck, PresentationResult } from "./types";

export function scoreView(result: PresentationResult) {
  const conflict = result.checks?.some(check => check.kind === "requirement" && check.conflictIds?.length);
  const blocked = result.outcome !== "completed" || result.score.complete === false || conflict;
  const reasons = [...(result.score.blockedReasons || [])];
  if (conflict && !reasons.includes("cross_criterion_conflict")) reasons.push("cross_criterion_conflict");
  return { value: blocked ? null : result.score.value, range: result.score.range,
    reasons };
}

export function scoreReason(code: string, english: boolean) {
  const reasons: Record<string, [string, string]> = {
    technical_incomplete: ["Часть требований технически не проверена.", "Some requirements are technically incomplete."],
    uncertain_requirements: ["По обязательным требованиям осталась неопределённость.", "Some required decisions remain uncertain."],
    cross_criterion_conflict: ["Между результатами критериев есть неразрешённый конфликт.", "There is an unresolved conflict between criterion results."],
    no_applicable_requirements: ["Нет применимых требований для расчёта балла.", "There are no applicable requirements to score."],
    missing_checks: ["Не получены все обязательные проверки.", "Some required checks are missing."],
    analysis_incomplete: ["Исходный анализ или один из этапов не завершён.", "Source analysis or another stage is incomplete."],
    summary_unavailable: ["Резюме не сформировано; итоговый результат неполон.", "The summary is unavailable; the result is incomplete."],
  };
  return (reasons[code] || ["Результат требует ручной проверки.", "The result requires manual review."])[english ? 1 : 0];
}

export function checkExplanation(check: PresentationCheck, english: boolean) {
  if (check.evidenceStatus === "rejected" && !check.reviewDecisions?.length) {
    return (english ? "The previous decision was rejected. " : "Предыдущее решение отклонено. ") +
      (check.verification?.reasons.join(" ") || (english ? "Manual review is needed." : "Требуется ручная проверка."));
  }
  return check.explanation;
}
