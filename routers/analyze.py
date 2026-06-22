import asyncio
import logging

from fastapi import APIRouter, HTTPException

from routers.ai_summary import FALLBACK_SUMMARY, generate_ai_summary
from routers.code_quality import analyze_extracted_repo
from routers.github_client import fetch_commits
from routers.repo_files import fetch_repo_root
from routers.rules import calculate_pulse, detect_template_dump
from routers.security import run_sca, run_sast
from schemas import AnalyzeRequest, AnalyzeResponse, CodeQualityResult, ScaResult, SastResult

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


async def _safe_sca(repo_root) -> ScaResult:
    try:
        return await run_sca(repo_root)
    except Exception:
        logger.exception("Сбой SCA-анализа")
        return ScaResult(
            total_vulnerabilities=0, critical=0, high=0, medium=0, low=0,
            vulnerabilities=[],
            details="Не удалось выполнить SCA-анализ из-за внутренней ошибки.",
        )


async def _safe_sast(repo_root) -> SastResult:
    try:
        return await run_sast(repo_root)
    except Exception:
        logger.exception("Сбой SAST-анализа")
        return SastResult(
            total_findings=0, error=0, warning=0, info=0,
            findings=[],
            details="Не удалось выполнить SAST-анализ из-за внутренней ошибки.",
        )


async def _run_repo_based_checks(
    github_url: str,
) -> tuple[CodeQualityResult, str, ScaResult, SastResult]:
    """
    Скачивает и распаковывает репозиторий ОДИН раз, затем параллельно
    прогоняет качество кода, AI-резюме, SCA и SAST на одних исходниках.
    """
    try:
        async with fetch_repo_root(github_url) as repo_root:
            return await asyncio.gather(
                _safe_code_quality(repo_root),
                _safe_ai_summary(repo_root),
                _safe_sca(repo_root),
                _safe_sast(repo_root),
            )
    except HTTPException as exc:
        message = f"Не удалось загрузить исходники репозитория: {exc.detail}"
        sca_fail = ScaResult(
            total_vulnerabilities=0, critical=0, high=0, medium=0, low=0,
            vulnerabilities=[], details=message,
        )
        sast_fail = SastResult(
            total_findings=0, error=0, warning=0, info=0,
            findings=[], details=message,
        )
        return CodeQualityResult(grade="N/A", details=message), message, sca_fail, sast_fail


@router.post("/analyze", response_model=AnalyzeResponse)
async def analyze_repo(payload: AnalyzeRequest) -> AnalyzeResponse:
    """
    Принимает ссылку на GitHub-репозиторий и дедлайн хакатона, асинхронно
    прогоняет все проверки (активность, античит, качество кода, AI-резюме,
    SCA, SAST) и возвращает итоговый отчёт.
    """
    commits_task = fetch_commits(payload.github_url)
    repo_checks_task = _run_repo_based_checks(payload.github_url)

    commits, (code_quality, ai_summary, sca, sast) = await asyncio.gather(
        commits_task, repo_checks_task
    )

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
        sca=sca,
        sast=sast,
    )
