from datetime import datetime, timedelta, timezone

from schemas import AntiCheatResult, CommitInfo, PulseStatus


SUSPICIOUS_SHARE_THRESHOLD = 0.8  # 80% кода одним коммитом — порог срабатывания

ANTI_CHEAT_CLEAN_MESSAGE = (
    "История коммитов ровная, аномальных заливок кода не обнаружено."
)
ANTI_CHEAT_ALERT_MESSAGE = (
    "Высокий риск использования готового шаблона. "
    "Проверьте историю коммитов."
)


def detect_template_dump(
    commits: list[CommitInfo],
    deadline: datetime,
    suspicious_window_hours: float = 1.0,
) -> AntiCheatResult:
    """
    Проверяет, не залила ли команда основную массу кода одним коммитом
    в последние часы перед дедлайном (признак готового шаблона).

    Логика: берём коммиты, попавшие в окно [deadline - window, deadline].
    Если среди них есть коммит, чьи additions составляют >= 80% от
    суммы additions коммитов репозитория — это подозрительно.
    """
    if not commits:
        return AntiCheatResult(is_suspicious=False, message=ANTI_CHEAT_CLEAN_MESSAGE)

    total_additions = sum(c.additions for c in commits)
    if total_additions == 0:
        return AntiCheatResult(is_suspicious=False, message=ANTI_CHEAT_CLEAN_MESSAGE)

    window_start = deadline - timedelta(hours=suspicious_window_hours)

    for commit in commits:
        commit_date = _ensure_aware(commit.date)
        if not (window_start <= commit_date <= _ensure_aware(deadline)):
            continue

        share = commit.additions / total_additions
        if share >= SUSPICIOUS_SHARE_THRESHOLD:
            return AntiCheatResult(
                is_suspicious=True,
                message=ANTI_CHEAT_ALERT_MESSAGE,
            )

    return AntiCheatResult(is_suspicious=False, message=ANTI_CHEAT_CLEAN_MESSAGE)


PULSE_GREEN_MAX_MINUTES = 30
PULSE_YELLOW_MAX_HOURS = 3


def calculate_pulse(commits: list[CommitInfo], now: datetime | None = None) -> PulseStatus:
    """
    Оценивает "пульс" команды по времени последнего коммита относительно
    текущего момента.

    < 30 мин -> GREEN
    30 мин - 3 часа -> YELLOW
    > 3 часов (или коммитов нет вовсе) -> RED
    """
    if not commits:
        return PulseStatus.RED

    now = _ensure_aware(now or datetime.now(timezone.utc))
    last_commit_date = max(_ensure_aware(c.date) for c in commits)

    elapsed = now - last_commit_date

    if elapsed <= timedelta(minutes=PULSE_GREEN_MAX_MINUTES):
        return PulseStatus.GREEN
    if elapsed <= timedelta(hours=PULSE_YELLOW_MAX_HOURS):
        return PulseStatus.YELLOW
    return PulseStatus.RED


def _ensure_aware(dt: datetime) -> datetime:
    """Приводит datetime к timezone-aware UTC, чтобы избежать ошибок сравнения."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt
