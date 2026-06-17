import re

import httpx
from fastapi import HTTPException

from config import settings
from schemas import CommitInfo

GITHUB_URL_PATTERN = re.compile(
    r"github\.com/(?P<owner>[^/]+)/(?P<repo>[^/]+?)(?:\.git)?/?$"
)


def parse_github_url(github_url: str) -> tuple[str, str]:
    """Извлекает owner и repo из ссылки на GitHub."""
    match = GITHUB_URL_PATTERN.search(github_url.strip())
    if not match:
        raise HTTPException(
            status_code=400,
            detail=f"Невозможно распарсить GitHub URL: {github_url}",
        )
    return match.group("owner"), match.group("repo")


def _auth_headers() -> dict[str, str]:
    headers = {"Accept": "application/vnd.github+json"}
    if settings.github_token:
        headers["Authorization"] = f"Bearer {settings.github_token}"
    return headers


async def fetch_commits(
    github_url: str,
    per_page: int = 100,
    max_pages: int = 1,
) -> list[CommitInfo]:
    """
    Забирает коммиты репозитория по ссылке.

    Для каждого коммита дополнительно запрашивает детальную информацию,
    чтобы получить размер изменений (additions/deletions), так как
    список коммитов /commits эти данные не отдаёт.
    """
    owner, repo = parse_github_url(github_url)
    headers = _auth_headers()

    async with httpx.AsyncClient(base_url=settings.github_api_url, timeout=30.0) as client:
        commits_list: list[dict] = []

        for page in range(1, max_pages + 1):
            resp = await client.get(
                f"/repos/{owner}/{repo}/commits",
                headers=headers,
                params={"per_page": per_page, "page": page},
            )
            _raise_for_github_error(resp)

            page_data = resp.json()
            if not page_data:
                break
            commits_list.extend(page_data)

            if len(page_data) < per_page:
                break

        result: list[CommitInfo] = []
        for commit in commits_list:
            detail_resp = await client.get(
                f"/repos/{owner}/{repo}/commits/{commit['sha']}",
                headers=headers,
            )
            _raise_for_github_error(detail_resp)
            detail = detail_resp.json()

            stats = detail.get("stats", {})
            commit_author = commit.get("commit", {}).get("author", {})
            result.append(
                CommitInfo(
                    sha=commit["sha"],
                    author=(commit.get("author") or {}).get("login") or
                           commit_author.get("name", ""),
                    author_email=commit_author.get("email"),
                    date=commit_author.get("date"),
                    message=commit.get("commit", {}).get("message", "").split("\n")[0],
                    full_message=commit.get("commit", {}).get("message", ""),
                    additions=stats.get("additions", 0),
                    deletions=stats.get("deletions", 0),
                    total_changes=stats.get("total", 0),
                )
            )
        return result


def _raise_for_github_error(resp: httpx.Response) -> None:
    if resp.status_code == 404:
        raise HTTPException(status_code=404, detail="Репозиторий не найден")
    if resp.status_code == 403:
        raise HTTPException(
            status_code=429,
            detail="Превышен rate limit GitHub API (попробуйте добавить GITHUB_TOKEN)",
        )
    if resp.status_code >= 400:
        raise HTTPException(
            status_code=resp.status_code,
            detail=f"Ошибка GitHub API: {resp.text}",
        )
