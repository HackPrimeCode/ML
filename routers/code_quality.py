from pathlib import Path

from radon.metrics import mi_visit

from routers.repo_files import is_excluded_path
from schemas import CodeQualityResult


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


def analyze_extracted_repo(repo_root: Path) -> CodeQualityResult:
    """
    Синхронная (CPU-bound) часть: ходит по уже распакованным файлам и
    считает MI. Выполняется в threadpool вызывающей стороной (analyze.py).
    """
    weighted_sum = 0.0
    total_lines = 0
    files_analyzed = 0

    for py_file in repo_root.rglob("*.py"):
        relative = py_file.relative_to(repo_root)
        if is_excluded_path(relative):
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
