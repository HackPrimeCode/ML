# ml-service

Микросервис на FastAPI для автоматической проверки репозиториев хакатонных команд.  
Анализирует активность разработки, выявляет подозрительные паттерны, оценивает качество кода, сканирует зависимости на уязвимости, проводит статический анализ безопасности и генерирует AI-резюме проекта.

---

## Возможности

| Модуль | Что делает |
|---|---|
| **Pulse** | Показывает активность команды по времени последнего коммита |
| **Anti-Cheat** | Детектирует шаблонные вбросы кода перед дедлайном |
| **Code Quality** | Анализирует цикломатическую сложность через Maintainability Index (radon) |
| **SCA** | Сканирует сторонние зависимости на известные CVE (Syft + Grype) |
| **SAST** | Статический анализ исходного кода на уязвимости и баги (Semgrep) |
| **AI Summary** | Генерирует краткое резюме проекта через OpenRouter |

---

## Быстрый старт

### Переменные окружения

Скопируй `.env.example` в `.env` и заполни значения:

```bash
cp .env.example .env
```

### Docker

```bash
docker build -t ml-service .
docker run --env-file .env -p 8000:8000 ml-service
```

### Локально

> Для SCA-анализа необходимо установить [Syft](https://github.com/anchore/syft) и [Grype](https://github.com/anchore/grype) отдельно. В Docker они устанавливаются автоматически.

```bash
pip install -r requirements.txt
uvicorn main:app
```

Swagger UI доступен по адресу: [http://localhost:8000/docs](http://localhost:8000/docs)

---

## API

### `GET /health`

Проверка работоспособности сервиса.

**Response `200 OK`**
```json
{
  "status": "ok"
}
```

---

### `POST /api/analyze`

Главный эндпоинт. Принимает ссылку на GitHub-репозиторий и дедлайн хакатона, асинхронно прогоняет все проверки и возвращает итоговый отчёт.

**Request body**

```json
{
  "github_url": "https://github.com/octocat/Hello-World",
  "deadline": "2026-06-20T18:00:00Z",
  "suspicious_window_hours": 1.0
}
```

| Поле | Тип | Обязательное | Описание |
|---|---|---|---|
| `github_url` | `string` | ✅ | Ссылка на публичный репозиторий GitHub |
| `deadline` | `string (ISO 8601)` | ✅ | Дедлайн хакатона. Используется для расчёта окна античита |
| `suspicious_window_hours` | `float` | ❌ (default: `1.0`) | Размер окна перед дедлайном в часах, в котором ищутся признаки шаблонной заливки |

**Response `200 OK`**

```json
{
  "pulse_status": "GREEN",
  "anti_cheat": {
    "is_suspicious": false,
    "message": "Ок"
  },
  "code_quality": {
    "grade": "A+",
    "details": "Индекс поддерживаемости кода: 82%. Высокая поддерживаемость. Проанализировано файлов: 12."
  },
  "ai_summary": "Платформа для проведения хакатонов на стеке React и FastAPI.",
  "sca": {
    "total_vulnerabilities": 2,
    "critical": 0,
    "high": 1,
    "medium": 1,
    "low": 0,
    "vulnerabilities": [
      {
        "package": "requests",
        "version": "2.28.0",
        "cve": "CVE-2023-32681",
        "severity": "High",
        "description": "Proxy-Authorization header leak on redirect."
      }
    ],
    "details": "Обнаружено 2 уязвимостей: критических — 0, высоких — 1, средних — 1, низких — 0."
  },
  "sast": {
    "total_findings": 3,
    "error": 1,
    "warning": 2,
    "info": 0,
    "findings": [
      {
        "rule_id": "python.lang.security.audit.exec-detected",
        "severity": "ERROR",
        "file": "app/utils.py",
        "line": 42,
        "message": "Use of exec() is a security risk."
      }
    ],
    "details": "Semgrep обнаружил 3 проблемы: ошибок — 1, предупреждений — 2, информационных — 0."
  }
}
```

**Описание полей ответа**

**`pulse_status`** — активность команды по времени последнего коммита:

| Значение | Условие |
|---|---|
| `GREEN` | Последний коммит менее 30 минут назад |
| `YELLOW` | Последний коммит 30 минут — 3 часа назад |
| `RED` | Последний коммит более 3 часов назад |

**`anti_cheat`** — результат проверки на шаблонный вброс кода:

| Поле | Тип | Описание |
|---|---|---|
| `is_suspicious` | `boolean` | `true`, если более 80% кода добавлено одним коммитом в окне перед дедлайном |
| `message` | `string` | Текстовое описание результата проверки |

**`code_quality`** — оценка качества кода на основе Maintainability Index (radon):

| Поле | Тип | Описание |
|---|---|---|
| `grade` | `string` | Буквенная оценка: `A+`, `B` или `C` |
| `details` | `string` | Краткое текстовое описание оценки |

Шкала оценок:

| Оценка | MI | Описание |
|---|---|---|
| `A+` | > 70 | Хорошая поддерживаемость |
| `B` | 35–70 | Средняя поддерживаемость |
| `C` | < 35 | Спагетти-код |

**`sca`** — анализ сторонних зависимостей (Syft + Grype):

| Поле | Тип | Описание |
|---|---|---|
| `total_vulnerabilities` | `int` | Общее число найденных CVE |
| `critical` / `high` / `medium` / `low` | `int` | Счётчики по уровню severity |
| `vulnerabilities` | `array` | До 20 уязвимостей с деталями (пакет, версия, CVE, severity, описание) |
| `details` | `string` | Текстовая сводка |

**`sast`** — статический анализ исходного кода (Semgrep):

| Поле | Тип | Описание |
|---|---|---|
| `total_findings` | `int` | Общее число находок |
| `error` / `warning` / `info` | `int` | Счётчики по уровню severity |
| `findings` | `array` | До 20 находок с деталями (правило, severity, файл, строка, сообщение) |
| `details` | `string` | Текстовая сводка |

**`ai_summary`** — краткое резюме проекта, сгенерированное LLM на основе README.md репозитория.

**Ошибки**

| Код | Когда возникает |
|---|---|
| `422 Unprocessable Entity` | Невалидное тело запроса (неверный формат URL, отсутствуют обязательные поля) |
| `404 Not Found` | Репозиторий не найден на GitHub |
| `500 Internal Server Error` | Внутренняя ошибка сервиса |

> Все модули деградируют gracefully: при ошибке возвращают нейтральный результат с описанием причины вместо того, чтобы ронять весь запрос.

---

## Стек

- **Python 3.10**
- **FastAPI** — веб-фреймворк
- **httpx** — асинхронные запросы к GitHub API
- **radon** — анализ Maintainability Index
- **Syft** — генерация SBOM для SCA
- **Grype** — сканирование SBOM на CVE
- **Semgrep** — статический анализ безопасности (SAST)
- **OpenRouter** — LLM-провайдер для AI-резюме
