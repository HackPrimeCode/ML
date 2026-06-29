import json
import re
from pathlib import Path

import httpx
from fastapi import HTTPException

from config import settings
from routers.repo_files import is_excluded_path

MAX_AGENT_STEPS = 20
MAX_TOOL_OUTPUT_CHARS = 4000
MAX_READ_FILE_CHARS = 4000
MAX_GREP_RESULTS = 50
TREE_PREVIEW_MAX_DEPTH = 2  # глубина дерева, которую даём модели сразу, без вызова инструмента

FALLBACK_SUMMARY = "Не удалось сгенерировать AI-резюме проекта (сервис LLM временно недоступен)."

SYSTEM_PROMPT = (
    "Ты — агент анализа кода для жюри хакатона. Тебе дана файловая система "
    "репозитория команды-участника. Твоя задача: разобраться, что делает "
    "проект и на каком стеке он написан, используя инструменты исследования "
    "файлов (tree, grep, read_file, read_file_part). Инструмент log_note "
    "можно использовать, чтобы фиксировать промежуточные выводы по ходу "
    "исследования — это твоя рабочая память.\n\n"
    "Когда информации достаточно, ответь ОБЫЧНЫМ ТЕКСТОМ (без вызова "
    "инструментов) — выжимкой проекта в 1-2 предложения: суть продукта, "
    "основной стек, и ключевые технические подходы/решения (архитектурные "
    "детали, используемые техники, особенности реализации). Без воды, без "
    "вступлений, без markdown-форматирования. "
    f"У тебя не более {MAX_AGENT_STEPS} шагов на исследование — трать их "
    "разумно: не нужно читать все файлы подряд, ищи самые информативные "
    "(README, точки входа, конфиги, основные модули зависимостей).\n\n"
    "Итоговый ответ верни на русском языке. СТРОГО НЕ БОЛЬШЕ 3 ПРЕДЛОЖЕНИЙ."
)

TOOLS_SCHEMA = [
    {
        "type": "function",
        "function": {
            "name": "tree",
            "description": "Показывает структуру директорий и файлов репозитория (или поддиректории) в виде дерева.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Путь относительно корня репозитория (по умолчанию — корень, '.')",
                    },
                    "max_depth": {
                        "type": "integer",
                        "description": "Максимальная глубина вложенности (по умолчанию 3)",
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "grep",
            "description": "Ищет текстовый паттерн (регулярное выражение) по содержимому файлов в указанной директории.",
            "parameters": {
                "type": "object",
                "properties": {
                    "pattern": {"type": "string", "description": "Регулярное выражение для поиска"},
                    "path": {
                        "type": "string",
                        "description": "Путь, в котором искать (по умолчанию — весь репозиторий)",
                    },
                },
                "required": ["pattern"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Читает содержимое файла целиком (обрезается, если файл очень большой).",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Путь к файлу относительно корня репозитория"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file_part",
            "description": "Читает указанный диапазон строк файла — полезно для больших файлов, которые read_file обрезает.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Путь к файлу относительно корня репозитория"},
                    "start_line": {"type": "integer", "description": "Номер первой строки (нумерация с 1)"},
                    "num_lines": {"type": "integer", "description": "Сколько строк прочитать начиная со start_line"},
                },
                "required": ["path", "start_line", "num_lines"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "log_note",
            "description": "Сохраняет промежуточный вывод/заметку по ходу исследования — используй как рабочую память.",
            "parameters": {
                "type": "object",
                "properties": {
                    "note": {"type": "string", "description": "Текст заметки"},
                },
                "required": ["note"],
            },
        },
    },
]


def _safe_resolve(repo_root: Path, relative_path: str) -> Path:
    """Резолвит путь, запрошенный моделью, и гарантирует, что он не выходит за пределы repo_root."""
    cleaned = (relative_path or ".").lstrip("/\\")
    candidate = (repo_root / cleaned).resolve()
    if not candidate.is_relative_to(repo_root.resolve()):
        raise ValueError("путь выходит за пределы репозитория")
    return candidate


def _build_tree(target: Path, max_depth: int) -> str:
    lines: list[str] = []

    def walk(dir_path: Path, depth: int) -> None:
        if depth > max_depth:
            return
        try:
            entries = sorted(dir_path.iterdir(), key=lambda p: (p.is_file(), p.name.lower()))
        except OSError:
            return
        for entry in entries:
            relative = entry.relative_to(target)
            if is_excluded_path(relative):
                continue
            indent = "  " * depth
            marker = "/" if entry.is_dir() else ""
            lines.append(f"{indent}{entry.name}{marker}")
            if entry.is_dir():
                walk(entry, depth + 1)

    walk(target, 0)
    return "\n".join(lines) if lines else "(пусто)"


def _tool_tree(repo_root: Path, args: dict) -> str:
    path = args.get("path") or "."
    max_depth = int(args.get("max_depth") or 3)
    try:
        target = _safe_resolve(repo_root, path)
    except ValueError as exc:
        return f"Ошибка: {exc}"
    if not target.exists() or not target.is_dir():
        return f"Ошибка: директория '{path}' не найдена"
    return _build_tree(target, max_depth)


def _tool_grep(repo_root: Path, args: dict) -> str:
    pattern = args.get("pattern") or ""
    path = args.get("path") or "."
    if not pattern:
        return "Ошибка: параметр 'pattern' обязателен"
    try:
        target = _safe_resolve(repo_root, path)
    except ValueError as exc:
        return f"Ошибка: {exc}"
    if not target.exists():
        return f"Ошибка: путь '{path}' не найден"

    try:
        regex = re.compile(pattern)
    except re.error as exc:
        return f"Ошибка в регулярном выражении: {exc}"

    candidates = [target] if target.is_file() else list(target.rglob("*"))
    matches: list[str] = []

    for file_path in candidates:
        if not file_path.is_file():
            continue
        relative = file_path.relative_to(repo_root)
        if is_excluded_path(relative):
            continue
        try:
            text = file_path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for line_num, line in enumerate(text.splitlines(), start=1):
            if regex.search(line):
                matches.append(f"{relative}:{line_num}: {line.strip()[:200]}")
                if len(matches) >= MAX_GREP_RESULTS:
                    break
        if len(matches) >= MAX_GREP_RESULTS:
            break

    if not matches:
        return "Совпадений не найдено."

    result = "\n".join(matches)
    if len(matches) >= MAX_GREP_RESULTS:
        result += f"\n... (показаны первые {MAX_GREP_RESULTS} совпадений)"
    return result


def _tool_read_file(repo_root: Path, args: dict) -> str:
    path = args.get("path") or ""
    if not path:
        return "Ошибка: параметр 'path' обязателен"
    try:
        target = _safe_resolve(repo_root, path)
    except ValueError as exc:
        return f"Ошибка: {exc}"
    if not target.exists() or not target.is_file():
        return f"Ошибка: файл '{path}' не найден"

    try:
        text = target.read_text(encoding="utf-8", errors="ignore")
    except OSError as exc:
        return f"Ошибка чтения файла: {exc}"

    if not text:
        return "(файл пуст)"

    if len(text) > MAX_READ_FILE_CHARS:
        total_lines = text.count("\n") + 1
        truncated = text[:MAX_READ_FILE_CHARS]
        return (
            f"{truncated}\n\n"
            f"[Файл обрезан: показаны первые {MAX_READ_FILE_CHARS} символов из {len(text)}. "
            f"Всего строк: {total_lines}. Используй read_file_part для чтения конкретного участка.]"
        )
    return text


def _tool_read_file_part(repo_root: Path, args: dict) -> str:
    path = args.get("path") or ""
    start_line = int(args.get("start_line") or 1)
    num_lines = int(args.get("num_lines") or 100)
    if not path:
        return "Ошибка: параметр 'path' обязателен"
    try:
        target = _safe_resolve(repo_root, path)
    except ValueError as exc:
        return f"Ошибка: {exc}"
    if not target.exists() or not target.is_file():
        return f"Ошибка: файл '{path}' не найден"

    try:
        lines = target.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError as exc:
        return f"Ошибка чтения файла: {exc}"

    start_idx = max(0, start_line - 1)
    end_idx = min(len(lines), start_idx + max(1, num_lines))
    chunk = "\n".join(lines[start_idx:end_idx])

    if not chunk:
        return f"Строки {start_line}-{start_line + num_lines - 1} вне диапазона файла (всего строк: {len(lines)})."
    return f"[Строки {start_idx + 1}-{end_idx} из {len(lines)}]\n{chunk}"


def _tool_log_note(log: list[str], args: dict) -> str:
    note = args.get("note") or ""
    if not note:
        return "Ошибка: параметр 'note' обязателен"
    log.append(note)
    return "Заметка сохранена."


def _dispatch_tool_call(repo_root: Path, log: list[str], name: str, args: dict) -> str:
    handlers = {
        "tree": lambda: _tool_tree(repo_root, args),
        "grep": lambda: _tool_grep(repo_root, args),
        "read_file": lambda: _tool_read_file(repo_root, args),
        "read_file_part": lambda: _tool_read_file_part(repo_root, args),
        "log_note": lambda: _tool_log_note(log, args),
    }
    handler = handlers.get(name)
    if handler is None:
        return f"Ошибка: неизвестный инструмент '{name}'"
    try:
        result = handler()
    except Exception as exc:
        return f"Ошибка выполнения инструмента: {exc}"
    return result[:MAX_TOOL_OUTPUT_CHARS]


async def _call_openrouter_with_tools(messages: list[dict], tool_choice: str = "auto") -> dict:
    if not settings.openrouter_api_key:
        raise HTTPException(status_code=500, detail="OPENROUTER_API_KEY не настроен на сервере")

    headers = {
        "Authorization": f"Bearer {settings.openrouter_api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": settings.openrouter_model,
        "messages": messages,
        "tools": TOOLS_SCHEMA,
        "tool_choice": tool_choice,
        "temperature": 0.2,
        "max_tokens": 1500,
    }

    async with httpx.AsyncClient(timeout=60.0) as client:
        resp = await client.post(settings.openrouter_api_url, headers=headers, json=payload)

        if resp.status_code == 429:
            raise HTTPException(status_code=429, detail="Превышен rate limit бесплатной модели OpenRouter")
        if resp.status_code >= 400:
            raise HTTPException(status_code=502, detail=f"Ошибка OpenRouter API: {resp.text}")

        data = resp.json()
        try:
            return data["choices"][0]["message"]
        except (KeyError, IndexError):
            raise HTTPException(status_code=502, detail="OpenRouter вернул неожиданный формат ответа")


async def generate_ai_summary(repo_root: Path) -> str:
    """
    Агентно исследует распакованные исходники репозитория с помощью
    tool calling (tree/grep/read_file/read_file_part/log_note) и
    возвращает финальную текстовую выжимку проекта.
    """
    initial_tree = _build_tree(repo_root, TREE_PREVIEW_MAX_DEPTH)
    messages: list[dict] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {
            "role": "user",
            "content": (
                "Структура репозитория (превью, глубина 2):\n"
                f"{initial_tree}\n\n"
                "Исследуй репозиторий и дай выжимку проекта."
            ),
        },
    ]

    log: list[str] = []

    for _ in range(MAX_AGENT_STEPS):
        message = await _call_openrouter_with_tools(messages)
        tool_calls = message.get("tool_calls")

        if not tool_calls:
            content = (message.get("content") or "").strip()
            return content or FALLBACK_SUMMARY

        messages.append(message)

        for call in tool_calls:
            function = call.get("function", {})
            name = function.get("name", "")
            raw_args = function.get("arguments") or "{}"
            try:
                args = json.loads(raw_args) if raw_args else {}
            except json.JSONDecodeError:
                args = {}

            result = _dispatch_tool_call(repo_root, log, name, args)
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call.get("id", ""),
                    "content": result,
                }
            )

    # Лимит шагов исчерпан — принудительно просим текстовый ответ (tool_choice="none"),
    # чтобы модель не продолжала вызывать инструменты сверх лимита.
    messages.append(
        {
            "role": "user",
            "content": (
                "Лимит шагов исследования исчерпан. Дай финальную выжимку проекта "
                "в 3-4 предложения на основе уже собранной информации, без вызова инструментов."
            ),
        }
    )
    try:
        final_message = await _call_openrouter_with_tools(messages, tool_choice="none")
        content = (final_message.get("content") or "").strip()
        if content:
            return content
    except HTTPException:
        pass

    if log:
        return " ".join(log)[:500]
    return FALLBACK_SUMMARY
