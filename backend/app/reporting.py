from __future__ import annotations

from collections import defaultdict
import re
from typing import Any

from .config import APP_VERSION
from .util import normalized_quote
from .user_facing import enrich_rule_for_user
from .rules.registry import profile_label
from .itmo_coverage import coverage_metrics, coverage_lines, reason_for

SCORE_FAMILIES = [
    ["CORE-5-4", "CORE-7-2", "CORE-19"],
    ["CORE-4-1", "CORE-4-3", "CORE-12"],
]
STATUS_ORDER = ["violation", "pass", "uncertain", "not_checked", "not_applicable"]


def _link_related_violations(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    # Shared evidence alone does not establish a semantic relation between
    # rules. Only an explicit shared dedupKey creates a related-rule group.
    dedup_groups: dict[str, set[str]] = defaultdict(set)
    for result in results:
        if result.get("status") != "violation":
            continue
        dedup_key = str(result.get("dedupKey") or "").strip()
        if dedup_key:
            dedup_groups[dedup_key].add(str(result.get("ruleId", "")))

    related: dict[str, set[str]] = defaultdict(set)
    for ids in dedup_groups.values():
        if len(ids) <= 1:
            continue
        for rule_id in ids:
            related[rule_id].update(other for other in ids if other != rule_id)

    prepared: list[dict[str, Any]] = []
    for result in results:
        item = dict(result)
        ids = related.get(str(result.get("ruleId", "")))
        if ids:
            item["relatedRuleIds"] = sorted(ids)
        prepared.append(item)
    return prepared


def _score_group_key(rule: dict[str, Any]) -> str:
    if rule.get("dedupKey"):
        return "dedup:" + str(rule.get("dedupKey"))
    for family in SCORE_FAMILIES:
        if rule.get("id") in family:
            return "family:" + "|".join(family)
    if rule.get("layer") == "user":
        return f"rule:{rule.get('id')}"
    if rule.get("detectorId"):
        return f"detector:{rule.get('detectorId')}"
    return f"rule:{rule.get('id')}"


def _merge_status(left: str, right: str) -> str:
    rank = {"violation": 5, "pass": 4, "uncertain": 3, "not_checked": 2, "not_applicable": 1}
    return right if rank.get(right, 0) > rank.get(left, 0) else left


def _build_score_groups(rules: list[dict[str, Any]], results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result_map = {x.get("ruleId"): x for x in results}
    groups: dict[str, dict[str, Any]] = {}
    for rule in rules:
        key = _score_group_key(rule)
        status = (result_map.get(rule.get("id")) or {}).get("status", "not_checked")
        if key not in groups:
            groups[key] = {"status": status, "weight": float(rule.get("weight", 1) or 1)}
        else:
            groups[key]["weight"] = max(groups[key]["weight"], float(rule.get("weight", 1) or 1))
            groups[key]["status"] = _merge_status(groups[key]["status"], status)
    return list(groups.values())




def _report_health(results: list[dict[str, Any]], document_map: dict[str, Any] | None, warnings: list[str]) -> dict[str, Any]:
    technical_ids = sorted({
        str(item.get("ruleId")) for item in results
        if item.get("technicalIncomplete")
        or (item.get("status") == "not_checked" and str(item.get("checkedBy") or "").startswith("llm"))
        or (
            item.get("status") == "uncertain"
            and str(item.get("checkedBy") or "").startswith("llm")
            and isinstance(item.get("coverage"), dict)
            and not bool(item.get("coverage", {}).get("exhaustive", True))
        )
    })
    technical_warning = any(re.search(r"без итогового ответа|техническ\w* неполн|verifier evidence не заверш", str(value), re.I) for value in warnings)
    manual_ids = sorted({
        str(item.get("ruleId")) for item in results
        if item.get("status") in {"uncertain", "not_checked"} and str(item.get("ruleId") or "") not in technical_ids
    })
    map_issues = [
        item for item in (document_map or {}).get("issues", [])
        if item.get("severity") == "warning" or item.get("code") in {"unsupported_defense_statements", "missing_introduction", "missing_chapters", "missing_conclusion"}
    ]
    ambiguous = sum(1 for item in (document_map or {}).get("elements", []) if item.get("state") == "ambiguous")
    reasons: list[str] = []
    if technical_ids or technical_warning:
        if technical_ids:
            reasons.append("Технически не завершены правила: " + ", ".join(technical_ids) + ".")
        if technical_warning and not technical_ids:
            reasons.append("Во время проверки зафиксирован технически неполный LLM-этап.")
        status = "technical_incomplete"
        label = "Технически неполный"
    else:
        if map_issues:
            reasons.append("Структурная карта содержит элементы, требующие внимания.")
        if ambiguous:
            reasons.append(f"Неоднозначных элементов карты: {ambiguous}.")
        if manual_ids:
            reasons.append(f"Ручной проверки требуют правила: {len(manual_ids)}.")
        status = "review_required" if map_issues or ambiguous or manual_ids else "ready"
        label = "Готов с ручной проверкой" if status == "review_required" else "Готов"
    return {
        "status": status,
        "label": label,
        "reasons": reasons[:8],
        "technicalIncompleteRuleIds": technical_ids,
        "manualReviewRuleIds": manual_ids,
    }


def make_report(
    rules: list[dict[str, Any]],
    results: list[dict[str, Any]],
    warnings: list[str],
    llm_usage: dict[str, Any],
    document_map: dict[str, Any] | None,
    routing: dict[str, Any],
    technical_input: dict[str, Any] | None = None,
) -> dict[str, Any]:
    profile = (technical_input or {}).get("profile")
    if not profile and rules and all(r.get("layer") == "itmo_master" for r in rules):
        profile = "itmo_master"
    dedup_by_rule = {str(rule.get("id")): rule.get("dedupKey") for rule in rules}
    prepared = _link_related_violations([
        {**result, **({"dedupKey": dedup_by_rule.get(str(result.get("ruleId")))} if dedup_by_rule.get(str(result.get("ruleId"))) else {})}
        for result in results
    ])
    if profile == 'itmo_master':
        by_id = {r['id']: r for r in rules}
        prepared = [{**r, 'assessmentReason': reason_for(by_id.get(r['ruleId'], {}), r)} for r in prepared]
    count = lambda status: sum(1 for x in prepared if x.get("status") == status)
    violations = [x for x in prepared if x.get("status") == "violation"]
    applicable = [x for x in prepared if x.get("status") != "not_applicable"]
    checked = [x for x in applicable if x.get("status") in {"pass", "violation"}]
    coverage = len(checked) / len(applicable) if applicable else 0.0

    candidate_rows = [x["coverage"] for x in prepared if isinstance(x.get("coverage"), dict)]
    total_candidates = sum(int(x.get("candidateCount", 0) or 0) for x in candidate_rows)
    checked_candidates = sum(int(x.get("checkedCandidateCount", 0) or 0) for x in candidate_rows)
    candidate_coverage = min(1.0, checked_candidates / total_candidates) if total_candidates else 1.0

    # Two distinct abbreviation metrics: the shared fact-map row coverage and
    # the most conservative per-rule terminal coverage. A complete entity map
    # does not imply that every rule fact is decisive.
    ab_candidate_count = int(routing.get("abbreviationCandidateCount", 0) or 0)
    ab_resolved_count = int(routing.get("abbreviationResolvedCandidates", 0) or 0)
    abbreviation_coverage = (
        min(1.0, ab_resolved_count / ab_candidate_count) if ab_candidate_count else 1.0
    )
    abbreviation_rule_rows = [
        x.get("coverage") for x in prepared
        if str(x.get("ruleId")) in {"CORE-4-1", "CORE-4-2", "CORE-4-3", "CORE-12"}
        and isinstance(x.get("coverage"), dict)
    ]
    abbreviation_rule_ratios = []
    for row in abbreviation_rule_rows:
        total = int(row.get("candidateCount", 0) or 0)
        checked_row = int(row.get("checkedCandidateCount", 0) or 0)
        abbreviation_rule_ratios.append(min(1.0, checked_row / total) if total else 1.0)
    abbreviation_rule_coverage = min(abbreviation_rule_ratios) if abbreviation_rule_ratios else 1.0

    health = _report_health(prepared, document_map, warnings)

    groups = _build_score_groups(rules, prepared)
    pass_weight = sum(x["weight"] for x in groups if x["status"] == "pass")
    violation_weight = sum(x["weight"] for x in groups if x["status"] == "violation")
    # Suppress the score until all technical stages required by the profile
    # complete; an incomplete run cannot support a meaningful numeric score.
    score = None if (health.get("status") == "technical_incomplete" or coverage < 0.6 or pass_weight + violation_weight == 0) else round(100 * pass_weight / (pass_weight + violation_weight))
    if profile == 'video':
        score = None  # Transcript-only criteria are experimental, not a calibrated grade.

    counts = {
        "critical": sum(1 for x in violations if x.get("severity") == "critical"),
        "major": sum(1 for x in violations if x.get("severity") == "major"),
        "minor": sum(1 for x in violations if x.get("severity") == "minor"),
        "info": sum(1 for x in violations if x.get("severity") == "info"),
        "pass": count("pass"),
        "violation": count("violation"),
        "uncertain": count("uncertain"),
        "notApplicable": count("not_applicable"),
        "notChecked": count("not_checked"),
    }
    if profile == 'video':
        summary = (f"По транскрипту проверено {len(checked)} из {len(applicable)} применимых критериев. "
                   f"Нарушено: {counts['violation']}; неопределённо: {counts['uncertain']}; "
                   f"не обработано: {counts['notChecked']}. Слайды и видео не анализировались.")
    elif score is None:
        if health.get("status") == "technical_incomplete":
            summary = f"Проверено {len(checked)} из {len(applicable)} применимых правил. Оценка не рассчитана: отчёт технически неполный."
        else:
            summary = f"Проверено {len(checked)} из {len(applicable)} применимых правил. Покрытие недостаточно для итоговой оценки."
    else:
        summary = (
            f"Проверено {len(checked)} из {len(applicable)} применимых правил. "
            f"Нарушено: {counts['violation']}; неопределённо: {counts['uncertain']}; "
            f"не обработано: {counts['notChecked']}."
        )

    technical_input = technical_input or {}
    technical = {
        "appVersion": technical_input.get("appVersion") or APP_VERSION,
        "provider": technical_input.get("provider") or (document_map or {}).get("provider") or "openrouter",
        "model": technical_input.get("model") or (document_map or {}).get("model") or "unknown",
        "promptHash": technical_input.get("promptHash") or "unknown",
        "mapPromptHash": technical_input.get("mapPromptHash") or (document_map or {}).get("promptHash"),
        "performance": technical_input.get("performance") or {},
    }
    catalog_keys = ["id", "category", "title", "requirement", "sourceLabel", "sourceLine", "mode", "scope", "severity", "dedupKey", "candidateFamily", "correctExample", "incorrectExample"]
    catalog_keys += ["layer", "normativeReference", "sourceUrl", "obligation", "condition", "limitations", "verificationMethod", "automation"]
    issue_groups: dict[str, dict[str, Any]] = {}
    for result in violations:
        key = str(result.get("dedupKey") or result.get("ruleId"))
        group = issue_groups.setdefault(key, {"dedupKey": key, "ruleIds": [], "evidence": []})
        group["ruleIds"] = sorted(set([*group["ruleIds"], str(result.get("ruleId"))]))
        for evidence in result.get("evidence", []) or []:
            ev_key = (evidence.get("blockId"), evidence.get("start"), evidence.get("end"), normalized_quote(str(evidence.get("quote", ""))))
            if not any((x.get("blockId"), x.get("start"), x.get("end"), normalized_quote(str(x.get("quote", "")))) == ev_key for x in group["evidence"]):
                group["evidence"].append(evidence)

    return {
        "ruleResults": prepared,
        "documentMap": document_map,
        "ruleCatalog": [enrich_rule_for_user({k: rule.get(k) for k in catalog_keys if rule.get(k) is not None}) for rule in rules],
        "issueGroups": list(issue_groups.values()),
        "summary": summary,
        "profile": profile,
        "profileLabel": profile_label(profile),
        "score": score,
        "scoreIsProvisional": score is not None and (coverage < 0.9 or health.get("status") != "ready"),
        "reportHealth": health,
        "coverage": coverage,
        **({'coverageMetrics': coverage_metrics(rules, prepared)} if profile == 'itmo_master' else {}),
        "candidateCoverage": candidate_coverage,
        "automaticCandidateCoverage": candidate_coverage,
        "abbreviationCoverage": abbreviation_coverage,
        "abbreviationRuleCoverage": abbreviation_rule_coverage,
        "counts": counts,
        "checkedRules": len(checked),
        "totalRules": len(rules),
        "warnings": warnings,
        "llmUsage": llm_usage,
        "technical": technical,
        "ruleStats": [{"status": status, "count": count(status)} for status in STATUS_ORDER],
        "routing": routing,
    }


def _status_heading(value: str) -> str:
    return {
        "violation": "Нарушено",
        "pass": "Выполнено",
        "uncertain": "Неопределённо",
        "not_checked": "Не обработано",
        "not_applicable": "Неприменимо",
    }.get(value, value)


def _evidence_status(value: str | None) -> str:
    return {
        "verified": "цитаты подтверждены по исходным блокам",
        "coverage_verified": "отсутствие подтверждено полным просмотром назначенной области",
        "rejected": "заявленное нарушение не подтверждено допустимой цитатой или полной матрицей",
        "not_required": "доказательство не требовалось",
    }.get(value or "not_required", "доказательство не требовалось")


def _matrix_status(value: str) -> str:
    return {"found": "найдено", "not_found": "не найдено", "ambiguous": "неоднозначно"}.get(value, value)


def _escape_table(value: str) -> str:
    return " ".join(str(value).replace("|", "\\|").split())


def _meaningful_diagnostic(item: dict) -> bool:
    if not isinstance(item, dict):
        return False
    return any(
        item.get(key) not in (None, "", 0, False)
        for key in ("httpStatus", "providerCode", "message", "requestId", "networkCode", "quotaMetric")
    )


def report_to_markdown(name: str, report: dict[str, Any]) -> str:
    score = "не рассчитана" if report.get("score") is None else f"{report['score']}/100" + (" (предварительно)" if report.get("scoreIsProvisional") else "")
    catalog = {x.get("id"): x for x in report.get("ruleCatalog", [])}
    video = report.get('profile') == 'video'
    lines = [
        f"# {'Проверка видеодоклада по транскрипту' if video else 'Протокол нормоконтроля'} — {name}", "",
        f"**Набор правил:** {report.get('profileLabel', '—')}",
        f"**Статус отчёта:** {(report.get('reportHealth') or {}).get('label', '—')}",
        *([f"**Почему:** {' '.join((report.get('reportHealth') or {}).get('reasons', []))}"] if (report.get('reportHealth') or {}).get('reasons') else []),
        f"**Оценка по проверенным правилам:** {score}",
        f"**Покрытие правил:** {round(float(report.get('coverage',0))*100)} % ({report.get('checkedRules',0)} проверенных из {report.get('totalRules',0)} правил профиля)",
        *([] if video else [
            f"**Покрытие автоматических кандидатов:** {round(float(report.get('automaticCandidateCoverage', report.get('candidateCoverage',0)))*100)} %",
            f"**Классификация найденных обозначений:** {round(float(report.get('abbreviationCoverage',1))*100)} %",
            f"**Полнота применения правил к обозначениям:** {round(float(report.get('abbreviationRuleCoverage',1))*100)} %",
        ]), "",
        f"Нарушено: {report['counts']['violation']}; выполнено: {report['counts']['pass']}; неопределённо: {report['counts']['uncertain']}; не обработано: {report['counts']['notChecked']}; неприменимо: {report['counts']['notApplicable']}.", "",
        "> Результат основан только на транскрипте; слайды, изображение и звук не проверялись. Выводы модели нужно проверить вручную." if video else "> Оценка не является решением о допуске к защите. Смысловые замечания и исправления необходимо проверить вручную.", "",
        "## Краткий итог", str(report.get("summary", "")), "",
    ]
    if report.get('coverageMetrics'):
        # The legacy candidate/abbreviation metrics do not describe this profile.
        lines = [line for line in lines if not any(label in line for label in ('Покрытие автоматических кандидатов', 'Классификация найденных обозначений', 'Полнота применения правил к обозначениям'))]
        lines += [*coverage_lines(report), '']

    document_map = report.get("documentMap")
    if document_map:
        important = {"title", "introduction", "goal", "tasks", "defense_statements", "chapter", "chapter_conclusions", "conclusion", "bibliography"}
        displayed = [x for x in document_map.get("elements", []) if x.get("type") in important]
        elements = document_map.get("elements", [])
        extraction = document_map.get("extraction", {})
        review = document_map.get("review", {})
        lines += [
            "## Структурная карта", "",
            f"- Статус: {'готова' if document_map.get('status') == 'ready' else 'частичная'}",
            f"- Подтверждение карты: {'автоматически (режим разработчика)' if review.get('confirmationMode') == 'developer_auto' else 'пользователем' if review.get('confirmedByUser') else 'нет'}",
            f"- Обработано блоков одним запросом: {extraction.get('processedBlocks',0)} из {extraction.get('totalBlocks',0)}",
            f"- Всего смысловых диапазонов: {len(elements)}; показано основных: {len(displayed)}",
            f"- Неоднозначных элементов: {sum(1 for x in elements if x.get('state') == 'ambiguous')}", "",
        ]
        for element in displayed:
            pages = element.get("pages", []) or []
            page_text = f" (стр. {pages[0]}–{pages[-1]})" if pages else ""
            ambiguous = " — требует проверки" if element.get("state") == "ambiguous" else ""
            lines.append(f"- **{element.get('type')} · {element.get('label')}:** {element.get('startBlockId')}…{element.get('endBlockId')}{page_text}{ambiguous}")
        issues = document_map.get("issues", []) or []
        if issues:
            lines += ["", "### Замечания к карте", "", *[f"- {x.get('message','')}" for x in issues], ""]
        else:
            lines.append("")

    for status in STATUS_ORDER:
        items = [x for x in report.get("ruleResults", []) if x.get("status") == status]
        lines += [f"## {_status_heading(status)} ({len(items)})", ""]
        for result in items:
            rule = catalog.get(result.get("ruleId"))
            lines += [f"### {result.get('ruleId')}{' — ' + str(rule.get('title')) if rule else ''}", ""]
            if rule:
                lines.append(f"- **Требование:** {rule.get('requirement','')}")
                lines.append(f"- **Источник:** {rule.get('sourceLabel','')}" + ("" if rule.get("normativeReference") else f", строка {rule.get('sourceLine','')}"))
            lines.append(f"- **Результат:** {result.get('explanation','')}")
            lines.append(f"- **Проверено:** {result.get('checkedBy','')}")
            lines.append(f"- **Проверка доказательств:** {_evidence_status(result.get('evidenceStatus'))}")
            if result.get("relatedRuleIds"):
                lines.append(f"- **Связанные правила:** {', '.join(result['relatedRuleIds'])}")
            if result.get("consistencyNotes"):
                lines.append(f"- **Проверка согласованности:** {' '.join(result['consistencyNotes'])}")
            coverage = result.get("coverage")
            if coverage:
                if coverage.get('kind') == 'candidate':
                    total = coverage.get('candidateCount', 0)
                    responded = coverage.get('respondedCandidateCount', coverage.get('checkedCandidateCount', 0))
                    terminal = coverage.get('terminalCandidateCount', responded)
                    unclear = coverage.get('unclearCandidateCount', max(0, responded - terminal))
                    lines.append(
                        f"- **Кандидаты:** ответы {responded} из {total}; однозначные verdict: {terminal} из {total}; "
                        f"неоднозначных: {unclear}; полная проверка: {'да' if coverage.get('exhaustive') else 'нет'}"
                    )
                elif coverage.get('domain') == 'abbreviation_candidates':
                    lines.append(
                        f"- **Классификация обозначений:** {coverage.get('checkedCandidateCount',0)} из {coverage.get('candidateCount',0)}; "
                        f"ручная классификация: {coverage.get('ambiguousCandidateCount',0)}; полное покрытие: {'да' if coverage.get('exhaustive') else 'нет'}"
                    )
                else:
                    lines.append(f"- **Фрагменты:** {coverage.get('checkedCandidateCount',0)} из {coverage.get('candidateCount',0)}; полная область: {'да' if coverage.get('exhaustive') else 'нет'}")
            if result.get("termFindings"):
                lines.append("- **Разбор обозначений:**")
                for term in result["termFindings"]:
                    lines.append(f"  - {term.get('term')}: {term.get('kind')}; {term.get('status')}")
            if result.get("coverageMatrix"):
                lines += ["", "#### Матрица полного покрытия", "", "| Фрагмент | Проверено блоков | Полнота | Элементы |", "|---|---:|---|---|"]
                for row in result["coverageMatrix"]:
                    cell = "; ".join(f"{x.get('name')}: {_matrix_status(str(x.get('status')))}" for x in row.get("items", []))
                    lines.append(f"| {_escape_table(row.get('label',''))} | {row.get('checkedBlocks',0)}/{row.get('totalBlocks',0)} | {'полная' if row.get('complete') else 'неполная'} | {cell} |")
                lines.append("")
            if result.get("evidence"):
                lines.append("- **Доказательства:**")
                for evidence in result["evidence"]:
                    page = f", стр. {evidence.get('page')}" if evidence.get("page") else ""
                    offset = f", символы {evidence.get('start')}–{evidence.get('end')}" if evidence.get("start") is not None and evidence.get("end") is not None else ""
                    token = str(evidence.get("token") or "").strip()
                    entity_kind = str(evidence.get("entityKind") or "").strip()
                    if token:
                        lines.append(f"  - **Обозначение:** `{token}`" + (f" · тип: `{entity_kind}`" if entity_kind else ""))
                        lines.append(f"    - {evidence.get('location','')}{page}{offset}: «{evidence.get('quote','')}»")
                    else:
                        lines.append(f"  - {evidence.get('location','')}{page}{offset}: «{evidence.get('quote','')}»")
                    if evidence.get("context") and evidence.get("context") != evidence.get("quote"):
                        lines.append(f"    - Контекст: «{evidence.get('context')}»")
                    if evidence.get("reason"):
                        lines.append(f"    - Причина: {evidence.get('reason')}")
                    if evidence.get('bbox'):
                        lines.append(f"    - Координаты PDF, пт: {evidence['bbox']}")
                    if evidence.get('measurement'):
                        lines.append(f"    - Измерение: {evidence['measurement']}")
                    if evidence.get("fix"):
                        lines.append(f"    - Исправление: {evidence.get('fix')}")
            if result.get("fix"):
                lines.append(f"- **Исправление:** {result['fix']}")
            lines.append("")

    usage = report.get("llmUsage", {})
    technical = report.get("technical", {})
    routing = report.get("routing", {})
    lines += [
        "## Технические сведения", "",
        f"- Версия приложения: {technical.get('appVersion','')}",
        f"- Провайдер API: {technical.get('provider','')}",
        f"- Model ID: {technical.get('model','')}",
        f"- Хеш промпта проверки: {technical.get('promptHash','')}",
        f"- Хеш промпта структуры: {technical.get('mapPromptHash') or '—'}",
        f"- Активное wall-clock время: {round(sum(float((technical.get('performance') or {}).get(k, 0) or 0) for k in ('extractionMs','structureMs','checkingMs','reportMs')) / 1000)} с",
        "",
        "## Нагрузка LLM", "",
        f"- Физических запросов: {usage.get('requests',0)}",
        f"- Повторных попыток: {usage.get('retries',0)}",
        f"- Проверено пакетов: {usage.get('packets',0)}",
        f"- Передано правил/объектов: {usage.get('candidates',0)}",
        f"- Маршрутизация: {routing.get('strategy','')}; явно задано: {routing.get('explicitRules',0)}; fallback: {routing.get('fallbackRules',0)}; фрагментов: {routing.get('fragments',0)}; физических запросов проверки: {routing.get('physicalRequests', routing.get('checkRequests',0))}; план первого прохода: {routing.get('plannedCheckRequests', routing.get('checkRequests',0))}; evidence verifier: {routing.get('evidenceVerifierRequests',0)}; сокращения: {routing.get('abbreviationMode','deterministic')}",
        f"- Оценочно входных токенов: {usage.get('estimatedInputTokens',0)}",
        f"- Ожидание rate limiter: {round(float(usage.get('rateLimitWaitMs',0))/1000)} с",
        f"- Время запросов к модели: {round(float(usage.get('requestDurationMs',0))/1000)} с", "",
    ]
    traces = usage.get("traces", []) or []
    if traces:
        lines += ["### Успешные обращения к модели", ""]
        for trace in traces:
            lines.append(f"- {trace.get('operation')}: {trace.get('provider')}/{trace.get('model')}; upstream={trace.get('providerName') or '—'}; HTTP {trace.get('httpStatus')}; compatibility={'да' if trace.get('compatibilityMode') else 'нет'}; request={trace.get('requestId') or '—'}")
        lines.append("")
    diagnostics = [item for item in (usage.get("diagnostics", []) or []) if _meaningful_diagnostic(item)]
    if diagnostics:
        lines += ["## Диагностика API", ""]
        for item in diagnostics:
            quota = f"; quota={item.get('quotaMetric')}" if item.get("quotaMetric") else ""
            lines.append(f"- {item.get('operation')}, попытка {item.get('attempt')}, HTTP {item.get('httpStatus') or '—'}: {item.get('message')}; retry={str(bool(item.get('retryable'))).lower()}; ожидание={item.get('backoffMs',0)} мс{quota}")
        lines.append("")
    if report.get("warnings"):
        lines += ["## Ограничения проверки", "", *[f"- {x}" for x in report["warnings"]], ""]
    return "\n".join(lines)
