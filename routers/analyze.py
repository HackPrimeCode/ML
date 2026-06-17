from fastapi import APIRouter

from routers.github_client import fetch_commits
from schemas import AnalyzeRequest, AnalyzeResponse

router = APIRouter(prefix="/api", tags=["analyze"])


@router.post("/analyze", response_model=AnalyzeResponse)
async def analyze_repo(payload: AnalyzeRequest) -> AnalyzeResponse:
    """
    Принимает ссылку на GitHub-репозиторий и возвращает
    отформатированный список коммитов (автор, дата, размер изменений).
    """
    commits = await fetch_commits(payload.github_url)

    return AnalyzeResponse(
        repo=payload.github_url,
        commits_count=len(commits),
        commits=commits,
    )
