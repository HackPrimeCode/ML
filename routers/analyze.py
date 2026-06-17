from fastapi import APIRouter

from routers.github_client import fetch_commits
from routers.rules import calculate_pulse, detect_template_dump
from schemas import AnalyzeRequest, AnalyzeResponse, CodeQualityResult

router = APIRouter(prefix="/api", tags=["analyze"])

# Заглушки: эти поля контракта реализуются в последующих тасках
_STUB_CODE_QUALITY = CodeQualityResult(
    grade="N/A",
    details="Оценка качества кода пока не реализована (будущая задача).",
)
_STUB_AI_SUMMARY = "Описание проекта пока не сгенерировано (будущая задача)."


@router.post("/analyze", response_model=AnalyzeResponse)
async def analyze_repo(payload: AnalyzeRequest) -> AnalyzeResponse:
    """
    Принимает ссылку на GitHub-репозиторий и дедлайн хакатона, возвращает
    статус активности команды и результат античит-проверки.
    """
    commits = await fetch_commits(payload.github_url)

    pulse_status = calculate_pulse(commits)
    anti_cheat = detect_template_dump(
        commits,
        deadline=payload.deadline,
        suspicious_window_hours=payload.suspicious_window_hours,
    )

    return AnalyzeResponse(
        pulse_status=pulse_status,
        anti_cheat=anti_cheat,
        code_quality=_STUB_CODE_QUALITY,
        ai_summary=_STUB_AI_SUMMARY,
    )
