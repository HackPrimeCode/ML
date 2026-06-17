from datetime import datetime

from pydantic import BaseModel, Field


class AnalyzeRequest(BaseModel):
    github_url: str = Field(
        ...,
        description="Ссылка на репозиторий GitHub",
        examples=["https://github.com/octocat/Hello-World"],
    )


class CommitInfo(BaseModel):
    sha: str
    author: str | None
    author_email: str | None
    date: datetime
    message: str
    full_message: str
    additions: int
    deletions: int
    total_changes: int


class AnalyzeResponse(BaseModel):
    repo: str
    commits_count: int
    commits: list[CommitInfo]
