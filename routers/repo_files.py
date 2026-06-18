import asyncio
import io
import re
import tempfile
import zipfile
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import HTTPException

from config import settings
from routers.github_client import auth_headers, parse_github_url

MAX_ZIP_SIZE_BYTES = 100 * 1024 * 1024  # 100 МБ — защита от случайных гигантских репо

# Папки, которые не несут полезной информации о коде команды: зависимости,
# виртуальные окружения, сборочный мусор, сгенерированный код. Используется
# и при подсчёте Maintainability Index, и при построении дерева/grep для
# агента, чтобы он не тратил шаги на изучение чужого кода в node_modules.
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

TEST_FILE_PATTERN = re.compile(r"(^test_.*\.py$|.*_test\.py$|^conftest\.py$)")


def is_excluded_path(relative_path: Path) -> bool:
    """Проверяет, относится ли путь к "мусорным" для анализа (зависимости, тесты и т.п.)."""
    if any(part in EXCLUDED_DIR_NAMES for part in relative_path.parts):
        return True
    if TEST_FILE_PATTERN.match(relative_path.name):
        return True
    return False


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
                        detail="Репозиторий слишком большой для анализа",
                    )
                chunks.append(chunk)

            return b"".join(chunks)


def _extract_zip(zip_bytes: bytes, dest: Path) -> Path:
    """
    Распаковывает zip-архив в dest и возвращает путь к корню исходников.

    Архивы GitHub codeload всегда содержат ровно одну корневую папку вида
    {repo}-{branch}/ — разворачиваем её, чтобы пути, которые видит агент
    (tree/grep/read_file), выглядели как настоящие относительные пути
    внутри репозитория, а не {repo}-{branch}/src/main.py.
    """
    try:
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as archive:
            archive.extractall(dest)
    except zipfile.BadZipFile:
        raise HTTPException(
            status_code=502,
            detail="Получен повреждённый архив репозитория от GitHub",
        )

    children = [p for p in dest.iterdir() if p.is_dir()]
    return children[0] if len(children) == 1 else dest


@asynccontextmanager
async def fetch_repo_root(github_url: str):
    """
    Скачивает репозиторий zip-архивом через GitHub codeload и распаковывает
    во временную директорию. Отдаёт путь к корню исходников; директория
    удаляется автоматически при выходе из `async with`.
    """
    owner, repo = parse_github_url(github_url)
    branch = await _get_default_branch(owner, repo)
    zip_bytes = await _download_repo_zip(owner, repo, branch)

    with tempfile.TemporaryDirectory(prefix="ml-repo-") as tmp_dir:
        tmp_path = Path(tmp_dir)
        repo_root = await asyncio.to_thread(_extract_zip, zip_bytes, tmp_path)
        yield repo_root
