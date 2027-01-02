from __future__ import annotations

import asyncio
import hashlib
import time
from pathlib import Path
from typing import Any

from .config import APP_VERSION, AUTO_DELETE_SOURCE
from .defaults import DEFAULT_MAP_PROMPT, DEFAULT_MAP_VERIFIER_PROMPT
from .document.map_builder import build_document_map, map_can_be_reused
from .document.map_verifier import verify_document_map
from .extraction import extract_document, read_extracted, save_extracted
from .orchestration.checker import check_document
from .reporting import make_report
from .store import get_job, list_jobs, update_job
from .util import empty_usage, map_is_confirmed, merge_usage, now_iso, unique

_queue_task: asyncio.Task[None] | None = None
_queue_lock = asyncio.Lock()


def start_queue() -> None:
    global _queue_task
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    if _queue_task is None or _queue_task.done():
        _queue_task = loop.create_task(_run_queue(), name="osa-edu-job-queue")


async def _run_queue() -> None:
    async with _queue_lock:
        while True:
            jobs = await list_jobs()
            job = next((x for x in jobs if x.get("status") in {"queued", "queued_check"}), None)
            if not job:
                return
            if job.get("status") == "queued":
                await _prepare_structure(job)
            else:
                await _perform_check(job)


async def _is_cancelled(job_id: str) -> bool:
    current = await get_job(job_id)
    return bool(current and current.get("status") == "cancelled")


async def _prepare_structure(job: dict[str, Any]) -> None:
    try:
        await update_job(job["id"], {
            "status": "extracting", "progress": 3, "progressMessage": "Извлекаем текст и структуру страниц из файла.", "startedAt": now_iso(), "error": None,
            "diagnostics": [], "attempts": 0, "report": None,
        })
        phase_started = time.perf_counter()
        document, extracted_path = await _obtain_document(job)
        performance = document.setdefault("performance", {})
        performance.setdefault("extractionMs", round((time.perf_counter() - phase_started) * 1000))
        if len(document.get("text", "")) < 100:
            raise RuntimeError("Из файла удалось извлечь слишком мало текста. Попробуйте DOCX или PDF с текстовым слоем.")
        await update_job(job["id"], {"extractedPath": extracted_path, "progress": 10, "progressMessage": "Текст извлечён. Готовим транскрипт." if job.get("profile") == "video" else "Текст извлечён. Готовим карту основных разделов."})

        if job.get("profile") == "video":
            # A transcript is one ordered source, not a thesis with chapters.
            # Keep the original extracted blocks so evidence retains PDF pages and timestamps.
            blocks = document.get("blocks") or []
            if not blocks:
                raise RuntimeError("Транскрипт не содержит извлечённых текстовых блоков.")
            document_map = {
                "version": 4, "createdAt": now_iso(),
                "provider": job.get("provider", "openrouter"), "model": job["model"],
                "promptHash": "transcript-deterministic-v1", "status": "ready",
                "elements": [{
                    "id": "transcript", "type": "other", "label": "Полный транскрипт",
                    "startBlockId": blocks[0]["id"], "endBlockId": blocks[-1]["id"],
                    "blockIds": [blocks[0]["id"], blocks[-1]["id"]],
                    "state": "confirmed", "source": "deterministic", "confidence": 1.0,
                }],
                "relations": [], "issues": [],
                "warnings": ["Оценивается только транскрипт: слайды, изображение и звук недоступны."],
                "usage": empty_usage(),
                "extraction": {"totalBlocks": len(blocks), "processedBlocks": len(blocks), "totalBatches": 1, "processedBatches": 1},
                "verification": {"status": "confirmed"},
                "review": {"required": False, "confirmedByUser": False, "autoConfirmed": True,
                           "confirmationMode": "transcript_auto", "confirmedAt": now_iso()},
            }
            document["map"] = document_map
            save_extracted(job["id"], document)
            if AUTO_DELETE_SOURCE:
                try:
                    Path(job["filePath"]).unlink(missing_ok=True)
                except OSError:
                    pass
            await update_job(job["id"], {
                "status": "queued_check", "progress": 32,
                "progressMessage": "Транскрипт подготовлен. Проверяем видео-критерии по тексту.",
                "documentMap": document_map, "error": None, "finishedAt": None,
            })
            return

        map_prompt = job.get("mapPrompt") or DEFAULT_MAP_PROMPT
        if not map_can_be_reused(document.get("map"), job.get("provider", "openrouter"), job["model"], map_prompt):
            await update_job(job["id"], {"status": "mapping", "progress": 12, "progressMessage": "Определяем введение, цель, задачи, положения и главы."})
            if await _is_cancelled(job["id"]):
                return
            map_started = time.perf_counter()
            document["map"] = await build_document_map(
                document,
                provider=job.get("provider", "openrouter"), model=job["model"], prompt=map_prompt,
            )
            await update_job(job["id"], {"status": "mapping", "progress": 22, "progressMessage": "Проверяем границы найденных разделов вторым проходом."})
            verifier_started = time.perf_counter()
            document["map"] = await verify_document_map(
                document,
                document["map"],
                provider=job.get("provider", "openrouter"),
                model=job["model"],
                prompt=DEFAULT_MAP_VERIFIER_PROMPT,
            )
            performance["structureVerifierMs"] = round((time.perf_counter() - verifier_started) * 1000)
            performance["structureMs"] = round((time.perf_counter() - map_started) * 1000)
            await update_job(job["id"], {"status": "mapping", "progress": 30, "progressMessage": "Структура документа построена."})
            save_extracted(job["id"], document)

        if AUTO_DELETE_SOURCE:
            try:
                Path(job["filePath"]).unlink(missing_ok=True)
            except OSError:
                pass
        if await _is_cancelled(job["id"]):
            return
        document_map = document.get("map") or {}
        if job.get("developerMode"):
            invalid_codes = {"invalid_boundaries", "invalid_boundary", "empty_structure"}
            invalid = [item for item in document_map.get("issues", []) if item.get("code") in invalid_codes]
            if invalid or not document_map.get("elements"):
                await update_job(job["id"], {
                    "status": "awaiting_review", "progress": 30, "progressMessage": "Нужно вручную проверить границы структуры перед запуском правил.", "documentMap": document_map,
                    "diagnostics": (document_map.get("usage") or {}).get("diagnostics", []),
                    "error": "Режим разработчика не смог безопасно принять карту: обнаружены недействительные границы. Проверьте структуру вручную.",
                    "finishedAt": None,
                })
                return
            review = document_map.setdefault("review", {})
            review["required"] = True
            # Ambiguous elements remain ambiguous and will still downgrade
            # semantic PASS to uncertain where appropriate.
            review["confirmedByUser"] = False
            review["autoConfirmed"] = True
            review["confirmationMode"] = "developer_auto"
            review["confirmedAt"] = now_iso()
            save_extracted(job["id"], document)
            await update_job(job["id"], {
                "status": "queued_check", "progress": 32, "progressMessage": "Структура подтверждена. Проверка правил начнётся следующим шагом.", "documentMap": document_map,
                "diagnostics": (document_map.get("usage") or {}).get("diagnostics", []),
                "error": None, "finishedAt": None,
            })
            return

        await update_job(job["id"], {
            "status": "awaiting_review", "progress": 30, "progressMessage": "Проверьте структуру документа и подтвердите её для запуска правил.", "documentMap": document_map,
            "diagnostics": (document_map.get("usage") or {}).get("diagnostics", []),
            "error": None, "finishedAt": None,
        })
    except Exception as exc:
        if await _is_cancelled(job["id"]):
            return
        diagnostics = _diagnostics_from_error(exc)
        suffix = " Подробности сохранены в диагностике LLM ниже." if diagnostics else ""
        await update_job(job["id"], {
            "status": "failed", "progress": 100, "progressMessage": "Проверка остановлена из-за технической ошибки.", "finishedAt": now_iso(),
            "diagnostics": diagnostics, "error": f"{exc}{suffix}",
        })


async def _perform_check(job: dict[str, Any]) -> None:
    try:
        extracted_path = job.get("extractedPath")
        if not extracted_path:
            raise RuntimeError("Кэш документа не найден.")
        document = read_extracted(extracted_path)
        if not map_is_confirmed(document.get("map")):
            raise RuntimeError("Сначала подтвердите выделенную структуру документа.")

        check_wall_started = time.perf_counter()

        await update_job(job["id"], {
            "status": "checking", "progress": 35, "progressMessage": "Проверяем полный транскрипт." if job.get("profile") == "video" else "Запускаем проверки по подтверждённой структуре документа.", "error": None,
            "diagnostics": ((document.get("map") or {}).get("usage") or {}).get("diagnostics", []),
            "attempts": 0,
        })
        retry_ids = job.get("retryRuleIds") or []
        previous_report = job.get("report") if retry_ids else None

        async def progress(done: int, total: int, _message: str = "") -> None:
            if await _is_cancelled(job["id"]):
                return
            await update_job(job["id"], {
                "status": "checking",
                "progress": 35 + round(done / max(1, total) * 63),
                "progressMessage": _message or f"Проверено пакетов: {done} из {total}.",
                "attempts": done,
            })

        checked = await check_document(
            document=document,
            provider=job.get("provider", "openrouter"),
            model=job["model"],
            prompt=job.get("prompt", ""),
            profile=job.get("profile", "core"),
            additional_criteria=job.get("additionalCriteria", ""),
            only_rule_ids=retry_ids or None,
            on_progress=progress,
            is_cancelled=lambda: _is_cancelled(job["id"]),
        )
        if await _is_cancelled(job["id"]):
            return

        results = _merge_rule_results(previous_report.get("ruleResults", []), checked["results"]) if previous_report else checked["results"]
        warnings = unique([
            *(document.get("warnings") or []),
            *((document.get("map") or {}).get("warnings") or []),
            *(checked.get("warnings") or []),
        ])
        usage = _merge_usage_stats(previous_report.get("llmUsage"), checked["llmUsage"]) if previous_report else checked["llmUsage"]
        routing = (
            {**previous_report.get("routing", {}),
             "checkRequests": int((previous_report.get("routing") or {}).get("checkRequests", 0)) + int(checked["routing"].get("checkRequests", 0)),
             "physicalRequests": int((previous_report.get("routing") or {}).get("physicalRequests", (previous_report.get("routing") or {}).get("checkRequests", 0))) + int(checked["routing"].get("physicalRequests", checked["routing"].get("checkRequests", 0)))}
            if previous_report else checked["routing"]
        )
        performance = document.setdefault("performance", {})
        performance["checkingMs"] = round((time.perf_counter() - check_wall_started) * 1000)
        report_started = time.perf_counter()
        report = make_report(
            checked["rules"], results, warnings, usage, document.get("map"), routing,
            {
                "appVersion": APP_VERSION,
                "profile": job.get("profile", "core"),
                "provider": job.get("provider", "openrouter"),
                "model": job["model"],
                "promptHash": _hash_text(job.get("prompt", "")),
                "mapPromptHash": (document.get("map") or {}).get("promptHash") if job.get("profile") == "video" else _hash_text(job.get("mapPrompt", "")),
                "performance": performance,
            },
        )
        performance["reportMs"] = round((time.perf_counter() - report_started) * 1000)
        if job.get("startedAt"):
            try:
                from datetime import datetime
                start_dt = datetime.fromisoformat(str(job["startedAt"]).replace("Z", "+00:00"))
                performance["totalWallMs"] = max(0, round((datetime.now(start_dt.tzinfo) - start_dt).total_seconds() * 1000))
            except Exception:
                pass
        report.setdefault("technical", {})["performance"] = performance
        await update_job(job["id"], {
            "status": "completed", "progress": 100, "progressMessage": "Проверка завершена. Отчёты готовы.", "finishedAt": now_iso(),
            "documentMap": document.get("map"), "report": report, "retryRuleIds": [],
            "diagnostics": [
                *(((document.get("map") or {}).get("usage") or {}).get("diagnostics", [])),
                *(usage.get("diagnostics", [])),
            ],
            "error": None,
        })
    except Exception as exc:
        if await _is_cancelled(job["id"]):
            return
        await update_job(job["id"], {
            "status": "failed", "progress": 100, "progressMessage": "Проверка остановлена из-за технической ошибки.", "finishedAt": now_iso(),
            "diagnostics": _diagnostics_from_error(exc), "error": str(exc),
        })


async def _obtain_document(job: dict[str, Any]) -> tuple[dict[str, Any], str]:
    cached = job.get("extractedPath")
    if cached:
        try:
            return read_extracted(cached), cached
        except Exception:
            pass
    source = Path(job["filePath"])
    if not source.exists():
        raise RuntimeError("Исходный файл удалён, а кэш извлечённого документа отсутствует. Загрузите файл заново.")
    if job.get('profile') == 'itmo_master':
        document = await asyncio.to_thread(extract_document, source, layout_objects=True)
    else:
        document = await asyncio.to_thread(extract_document, source)
    path = save_extracted(job["id"], document)
    return document, path


def _diagnostics_from_error(exc: BaseException) -> list[dict[str, Any]]:
    usage = getattr(exc, "llm_usage", None) or getattr(exc, "llmUsage", None)
    return list((usage or {}).get("diagnostics", []))


def _merge_rule_results(previous: list[dict[str, Any]], current: list[dict[str, Any]]) -> list[dict[str, Any]]:
    replacements = {x.get("ruleId"): x for x in current}
    return [replacements.get(x.get("ruleId"), x) for x in previous]


def _merge_usage_stats(left: dict[str, Any] | None, right: dict[str, Any]) -> dict[str, Any]:
    if not left:
        return right
    result = {
        "requests": 0, "retries": 0, "packets": 0, "candidates": 0,
        "estimatedInputTokens": 0, "rateLimitWaitMs": 0, "requestDurationMs": 0,
        "diagnostics": [], "traces": [],
    }
    merge_usage(result, left)
    merge_usage(result, right)
    return result


def _hash_text(value: str) -> str:
    return hashlib.sha256((value or "").encode("utf-8")).hexdigest()[:16]
