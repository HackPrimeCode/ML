import asyncio
import io
import re
import tempfile
import zipfile
from pathlib import Path

import httpx
from fastapi import HTTPException
from radon.metrics import mi_visit

from config import settings
from routers.github_client import auth_headers, parse_github_url
from schemas import CodeQualityResult

# Папки, которые точно не несут полезной информации о качестве кода команды:
# зависимости, виртуальные окружения, сборочный мусор, сгенерированный код.
EXCLUDED_DIR_NAMES = {
    "node_modules",
    "venv",
    ".venv",
    "env",
    ".env",
    "__pycache__",
    ".git",
    "migrations",
    "dist",
    "build",
    "site-packages",
    ".tox",
    ".mypy_cache",
    ".pytest_cache",
    "vendor",
}

# Файлы тестов исключаем: они часто проще основного кода и искажают
# среднюю оценку архитектуры в плюс, либо специфично написаны под фреймворк
# тестирования и не отражают качество продуктового кода.
TEST_FILE_PATTERN = re.compile(r"(^test_.*\.py$|.*_test\.py$|^conftest\.py$)")

MAX_ZIP_SIZE_BYTES = 100 * 1024 * 1024  # 100 МБ — защита от случайных гигантских репо


def _grade_from_mi(mi: float) -> str:
    """
    Маппер MI -> буквенная оценка по шкале из задачи:
    > 70 = A+, 35-70 = B, < 35 = C ("спагетти-код").
    """
    if mi > 70:
        return "A+"
    if mi >= 35:
        return "B"
    return "C"


def _grade_details(mi: float, grade: str, files_analyzed: int) -> str:
    descriptions = {
        "A+": "Высокая поддерживаемость кода, архитектура читаемая и логичная.",
        "B": "Средняя поддерживаемость, есть участки кода, которые стоит отрефакторить.",
        "C": "Низкая поддерживаемость ('спагетти-код'), код сложно поддерживать и расширять.",
    }
    base = descriptions[grade]
    return (
        f"Индекс поддерживаемости кода (Maintainability Index): {mi:.0f}%. "
        f"{base} Проанализировано файлов: {files_analyzed}."
    )


async def _get_default_branch(owner: str, repo: str) -> str:
    async with httpx.AsyncClient(base_url=settings.github_api_url, timeout=30.0) as client:
        resp = await client.get(f"/repos/{owner}/{repo}", headers=auth_headers())
        if resp.status_code == 404:
            raise HTTPException(status_code=404, detail="Репозиторий не найден")
        if resp.status_code >= 400:
            raise HTTPException(
                status_code=resp.status_code,
                detail=f"Ошибка GitHub API: {resp.text}",
            )
        return resp.json()["default_branch"]


async def _download_repo_zip(owner: str, repo: str, branch: str) -> bytes:
    url = f"{settings.github_codeload_url}/{owner}/{repo}/zip/refs/heads/{branch}"
    headers = auth_headers()

    async with httpx.AsyncClient(timeout=60.0) as client:
        async with client.stream("GET", url, headers=headers) as resp:
            if resp.status_code == 404:
                raise HTTPException(
                    status_code=404,
                    detail="Не удалось скачать архив репозитория (ветка или репозиторий не найдены)",
                )
            if resp.status_code >= 400:
                raise HTTPException(
                    status_code=resp.status_code,
                    detail=f"Ошибка загрузки архива репозитория: HTTP {resp.status_code}",
                )

            chunks = []
            total_size = 0
            async for chunk in resp.aiter_bytes():
                total_size += len(chunk)
                if total_size > MAX_ZIP_SIZE_BYTES:
                    raise HTTPException(
                        status_code=413,
                        detail="Репозиторий слишком большой для анализа качества кода",
                    )
                chunks.append(chunk)

            return b"".join(chunks)


def _is_excluded_path(relative_path: Path) -> bool:
    if any(part in EXCLUDED_DIR_NAMES for part in relative_path.parts):
        return True
    if TEST_FILE_PATTERN.match(relative_path.name):
        return True
    return False


def _analyze_extracted_repo(extracted_dir: Path) -> CodeQualityResult:
    """Синхронная (CPU-bound) часть: ходит по файлам и считает MI. Выполняется в threadpool."""
    weighted_sum = 0.0
    total_lines = 0
    files_analyzed = 0

    for py_file in extracted_dir.rglob("*.py"):
        relative = py_file.relative_to(extracted_dir)
        if _is_excluded_path(relative):
            continue

        try:
            code = py_file.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue

        line_count = code.count("\n") + 1
        if not code.strip():
            continue

        try:
            mi = mi_visit(code, True)
        except Exception:
            # radon не парсит синтаксически некорректные/неполные файлы — пропускаем
            continue

        weighted_sum += mi * line_count
        total_lines += line_count
        files_analyzed += 1

    if files_analyzed == 0 or total_lines == 0:
        return CodeQualityResult(
            grade="N/A",
            details="В репозитории не найдено Python-файлов для анализа качества кода.",
        )

    overall_mi = weighted_sum / total_lines
    grade = _grade_from_mi(overall_mi)

    return CodeQualityResult(
        grade=grade,
        details=_grade_details(overall_mi, grade, files_analyzed),
    )


async def _analyze_code_quality_impl(github_url: str) -> CodeQualityResult:
    """
    Скачивает репозиторий целиком (zip через codeload), извлекает .py файлы
    (исключая venv/node_modules/migrations/тесты/прочий мусор) и считает
    взвешенный по размеру файла Maintainability Index по всему проекту.
    """
    owner, repo = parse_github_url(github_url)
    branch = await _get_default_branch(owner, repo)
    zip_bytes = await _download_repo_zip(owner, repo, branch)

    with tempfile.TemporaryDirectory(prefix="ml-codequality-") as tmp_dir:
        tmp_path = Path(tmp_dir)
        try:
            with zipfile.ZipFile(io.BytesIO(zip_bytes)) as archive:
                archive.extractall(tmp_path)
        except zipfile.BadZipFile:
            raise HTTPException(
                status_code=502,
                detail="Получен повреждённый архив репозитория от GitHub",
            )

        # Распаковка и обход файловой системы — блокирующая операция,
        # выносим в threadpool, чтобы не блокировать event loop.
        return await asyncio.to_thread(_analyze_extracted_repo, tmp_path)


async def analyze_code_quality(github_url: str) -> CodeQualityResult:
    """
    Публичная точка входа для /api/analyze.

    Оборачивает _analyze_code_quality_impl: если скачивание/распаковка/анализ
    не удались (404, rate limit, битый zip), возвращает grade="N/A" с текстом
    ошибки в details вместо падения всего ответа — это вспомогательный блок,
    а не критичная часть отчёта.
    """
    try:
        return await _analyze_code_quality_impl(github_url)
    except HTTPException as exc:
        return CodeQualityResult(
            grade="N/A",
            details=f"Не удалось проанализировать качество кода: {exc.detail}",
        )
