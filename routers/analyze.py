import asyncio
import logging

from fastapi import APIRouter, HTTPException

from routers.ai_summary import FALLBACK_SUMMARY, generate_ai_summary
from routers.code_quality import analyze_extracted_repo
from routers.github_client import fetch_commits
from routers.repo_files import fetch_repo_root
from routers.rules import calculate_pulse, detect_template_dump
from schemas import AnalyzeRequest, AnalyzeResponse, CodeQualityResult

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["analyze"])


async def _safe_code_quality(repo_root) -> CodeQualityResult:
    """Не даёт сбою анализа качества кода обрушить весь /api/analyze."""
    try:
        return await asyncio.to_thread(analyze_extracted_repo, repo_root)
    except Exception:
        logger.exception("Сбой анализа качества кода")
        return CodeQualityResult(
            grade="N/A",
            details="Не удалось проанализировать качество кода из-за внутренней ошибки.",
        )


async def _safe_ai_summary(repo_root) -> str:
    """Не даёт сбою агентного резюме (например, недоступности OpenRouter) обрушить весь ответ."""
    try:
        return await generate_ai_summary(repo_root)
    except Exception:
        logger.exception("Сбой генерации AI-резюме")
        return FALLBACK_SUMMARY


async def _run_repo_based_checks(github_url: str) -> tuple[CodeQualityResult, str]:
    """
    Скачивает и распаковывает репозиторий ОДИН раз, затем параллельно
    прогоняет качество кода и агентное AI-резюме на
    одном и том же коде исходников.
    """
    try:
        async with fetch_repo_root(github_url) as repo_root:
            return await asyncio.gather(
                _safe_code_quality(repo_root),
                _safe_ai_summary(repo_root),
            )
    except HTTPException as exc:
        # Сам репозиторий не скачался (404/rate limit/слишком большой) —
        # оба блока деградируют с одной и той же причиной.
        message = f"Не удалось загрузить исходники репозитория: {exc.detail}"
        return CodeQualityResult(grade="N/A", details=message), message


@router.post("/analyze", response_model=AnalyzeResponse)
async def analyze_repo(payload: AnalyzeRequest) -> AnalyzeResponse:
    """
    Принимает ссылку на GitHub-репозиторий и дедлайн хакатона, асинхронно
    прогоняет все проверки (активность, античит, качество кода, AI-резюме)
    и возвращает итоговый отчёт по контракту с бэкендом.
    """
    commits_task = fetch_commits(payload.github_url)
    repo_checks_task = _run_repo_based_checks(payload.github_url)

    commits, (code_quality, ai_summary) = await asyncio.gather(commits_task, repo_checks_task)

    pulse_status = calculate_pulse(commits)
    anti_cheat = detect_template_dump(
        commits,
        deadline=payload.deadline,
        suspicious_window_hours=payload.suspicious_window_hours,
    )

    return AnalyzeResponse(
        pulse_status=pulse_status,
        anti_cheat=anti_cheat,
        code_quality=code_quality,
        ai_summary=ai_summary,
    )
