from datetime import datetime
from enum import Enum

from pydantic import BaseModel, Field


class AnalyzeRequest(BaseModel):
    github_url: str = Field(
        ...,
        description="Ссылка на репозиторий GitHub",
        examples=["https://github.com/octocat/Hello-World"],
    )
    deadline: datetime = Field(
        ...,
        description="Дедлайн хакатона (ISO 8601). Нужен для античит-детектора, "
                    "который смотрит на коммиты в окне перед дедлайном.",
        examples=["2026-06-20T18:00:00Z"],
    )
    suspicious_window_hours: float = Field(
        default=1.0,
        gt=0,
        description="Размер окна перед deadline (в часах), в котором коммиты "
        "проверяются на признаки шаблонной заливки кода.",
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


class PulseStatus(str, Enum):
    GREEN = "GREEN"
    YELLOW = "YELLOW"
    RED = "RED"


class AntiCheatResult(BaseModel):
    is_suspicious: bool
    message: str


class CodeQualityResult(BaseModel):
    grade: str
    details: str


class ScaVulnerability(BaseModel):
    package: str
    version: str
    cve: str
    severity: str
    description: str


class ScaResult(BaseModel):
    total_vulnerabilities: int
    critical: int
    high: int
    medium: int
    low: int
    vulnerabilities: list[ScaVulnerability]
    details: str


class SastFinding(BaseModel):
    rule_id: str
    severity: str
    file: str
    line: int
    message: str


class SastResult(BaseModel):
    total_findings: int
    error: int
    warning: int
    info: int
    findings: list[SastFinding]
    details: str


class AnalyzeResponse(BaseModel):
    pulse_status: PulseStatus
    anti_cheat: AntiCheatResult
    code_quality: CodeQualityResult
    ai_summary: str
    sca: ScaResult
    sast: SastResult
