import base64

import httpx
from fastapi import HTTPException

from config import settings
from routers.github_client import auth_headers, parse_github_url

SUMMARY_PROMPT = (
    "Сделай выжимку проекта в 2 предложениях: суть продукта и основной стек. "
    "Без воды, без вступлений, без markdown-форматирования. "
    "Ответь только текстом выжимки, ничего больше.\n\n"
    "README проекта:\n{readme}"
)

MAX_README_CHARS = 8000

NO_README_SUMMARY = "В репозитории отсутствует README.md, AI-резюме не может быть сгенерировано."
FALLBACK_SUMMARY = "Не удалось сгенерировать AI-резюме проекта (сервис LLM временно недоступен)."

README_CANDIDATES = ["README.md", "readme.md", "Readme.md", "README.MD"]


async def _fetch_readme(owner: str, repo: str) -> str | None:
    """Пытается найти и скачать README.md из корня репозитория."""
    async with httpx.AsyncClient(base_url=settings.github_api_url, timeout=20.0) as client:
        for filename in README_CANDIDATES:
            resp = await client.get(
                f"/repos/{owner}/{repo}/contents/{filename}",
                headers=auth_headers(),
            )
            if resp.status_code == 200:
                data = resp.json()
                content_b64 = data.get("content", "")
                try:
                    return base64.b64decode(content_b64).decode("utf-8", errors="ignore")
                except Exception:
                    return None
            if resp.status_code == 403:
                raise HTTPException(
                    status_code=429,
                    detail="Превышен rate limit GitHub API при загрузке README",
                )
        return None


async def _call_openrouter(prompt: str) -> str:
    if not settings.openrouter_api_key:
        raise HTTPException(
            status_code=500,
            detail="OPENROUTER_API_KEY не настроен на сервере",
        )

    headers = {
        "Authorization": f"Bearer {settings.openrouter_api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": settings.openrouter_model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.3,
        "max_tokens": 1000,
    }

    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(settings.openrouter_api_url, headers=headers, json=payload)

        if resp.status_code == 429:
            raise HTTPException(
                status_code=429,
                detail="Превышен rate limit бесплатной модели OpenRouter",
            )
        if resp.status_code >= 400:
            raise HTTPException(
                status_code=502,
                detail=f"Ошибка OpenRouter API: {resp.text}",
            )

        data = resp.json()
        try:
            return data["choices"][0]["message"]["content"].strip()
        except (KeyError, IndexError):
            raise HTTPException(
                status_code=502,
                detail="OpenRouter вернул неожиданный формат ответа",
            )


async def generate_ai_summary(github_url: str) -> str:
    owner, repo = parse_github_url(github_url)

    readme = await _fetch_readme(owner, repo)
    if not readme or not readme.strip():
        return NO_README_SUMMARY

    truncated_readme = readme[:MAX_README_CHARS]
    prompt = SUMMARY_PROMPT.format(readme=truncated_readme)

    try:
        return await _call_openrouter(prompt)
    except HTTPException:
        return FALLBACK_SUMMARY
