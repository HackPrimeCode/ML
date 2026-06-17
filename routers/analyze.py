import asyncio

from fastapi import APIRouter

from routers.ai_summary import generate_ai_summary
from routers.code_quality import analyze_code_quality
from routers.github_client import fetch_commits
from routers.rules import calculate_pulse, detect_template_dump
from schemas import AnalyzeRequest, AnalyzeResponse

router = APIRouter(prefix="/api", tags=["analyze"])


@router.post("/analyze", response_model=AnalyzeResponse)
async def analyze_repo(payload: AnalyzeRequest) -> AnalyzeResponse:
    """
    Принимает ссылку на GitHub-репозиторий и дедлайн хакатона, асинхронно
    прогоняет все проверки (активность, античит, качество кода, AI-резюме)
    и возвращает итоговый отчёт по контракту с бэкендом.
    """
    commits_task = fetch_commits(payload.github_url)
    code_quality_task = analyze_code_quality(payload.github_url)
    ai_summary_task = generate_ai_summary(payload.github_url)

    commits, code_quality, ai_summary = await asyncio.gather(
        commits_task, code_quality_task, ai_summary_task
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
    )
