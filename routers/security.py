import asyncio
import json
import logging
import subprocess
from pathlib import Path

from schemas import ScaResult, ScaVulnerability, SastFinding, SastResult

logger = logging.getLogger(__name__)

_MAX_ITEMS = 20


def _run_sca_sync(repo_root: Path) -> ScaResult:
    def _fail(msg: str) -> ScaResult:
        return ScaResult(
            total_vulnerabilities=0,
            critical=0, high=0, medium=0, low=0,
            vulnerabilities=[],
            details=msg,
        )

    try:
        syft = subprocess.run(
            ["syft", f"dir:{repo_root}", "-o", "json"],
            capture_output=True, text=True, timeout=120,
        )
        if syft.returncode != 0:
            return _fail(f"Syft завершился с ошибкой: {syft.stderr[:300]}")

        grype = subprocess.run(
            ["grype", "-o", "json"],
            input=syft.stdout,
            capture_output=True, text=True, timeout=120,
        )
        if grype.returncode not in (0, 1):
            return _fail(f"Grype завершился с ошибкой: {grype.stderr[:300]}")

        matches = json.loads(grype.stdout).get("matches", [])
        counts: dict[str, int] = {}
        vulns: list[ScaVulnerability] = []

        for match in matches:
            vuln = match.get("vulnerability", {})
            artifact = match.get("artifact", {})
            sev = vuln.get("severity", "Unknown")
            counts[sev] = counts.get(sev, 0) + 1
            if len(vulns) < _MAX_ITEMS:
                desc = vuln.get("description") or ""
                vulns.append(ScaVulnerability(
                    package=artifact.get("name", "unknown"),
                    version=artifact.get("version", "unknown"),
                    cve=vuln.get("id", "unknown"),
                    severity=sev,
                    description=desc[:300],
                ))

        total = len(matches)
        critical = counts.get("Critical", 0)
        high = counts.get("High", 0)
        medium = counts.get("Medium", 0)
        low = counts.get("Low", 0)

        if total == 0:
            details = "Уязвимостей в сторонних зависимостях не обнаружено."
        else:
            details = (
                f"Обнаружено {total} уязвимостей: "
                f"критических — {critical}, высоких — {high}, "
                f"средних — {medium}, низких — {low}."
            )

        return ScaResult(
            total_vulnerabilities=total,
            critical=critical, high=high, medium=medium, low=low,
            vulnerabilities=vulns,
            details=details,
        )

    except FileNotFoundError as exc:
        tool = "syft" if "syft" in str(exc) else "grype"
        return _fail(f"Инструмент {tool} не установлен — SCA-анализ пропущен.")
    except subprocess.TimeoutExpired:
        return _fail("Превышено время ожидания SCA-анализа.")
    except Exception:
        logger.exception("Ошибка SCA-анализа")
        return _fail("Внутренняя ошибка SCA-анализа.")


def _run_sast_sync(repo_root: Path) -> SastResult:
    def _fail(msg: str) -> SastResult:
        return SastResult(
            total_findings=0,
            error=0, warning=0, info=0,
            findings=[],
            details=msg,
        )

    try:
        proc = subprocess.run(
            ["semgrep", "--config=auto", "--json", "--no-git-ignore", str(repo_root)],
            capture_output=True, text=True, timeout=180,
        )
        if proc.returncode >= 2:
            return _fail(f"Semgrep завершился с ошибкой: {proc.stderr[:300]}")

        results = json.loads(proc.stdout).get("results", [])
        counts: dict[str, int] = {}
        findings: list[SastFinding] = []

        for r in results:
            sev = r.get("extra", {}).get("severity", "INFO").upper()
            counts[sev] = counts.get(sev, 0) + 1
            if len(findings) < _MAX_ITEMS:
                path = r.get("path", "unknown")
                try:
                    path = str(Path(path).relative_to(repo_root))
                except ValueError:
                    pass
                findings.append(SastFinding(
                    rule_id=r.get("check_id", "unknown"),
                    severity=sev,
                    file=path,
                    line=r.get("start", {}).get("line", 0),
                    message=r.get("extra", {}).get("message", "")[:300],
                ))

        total = len(results)
        error_count = counts.get("ERROR", 0)
        warning_count = counts.get("WARNING", 0)
        info_count = counts.get("INFO", 0)

        if total == 0:
            details = "Статический анализ (Semgrep) не выявил проблем."
        else:
            details = (
                f"Semgrep обнаружил {total} проблем: "
                f"ошибок — {error_count}, предупреждений — {warning_count}, "
                f"информационных — {info_count}."
            )

        return SastResult(
            total_findings=total,
            error=error_count, warning=warning_count, info=info_count,
            findings=findings,
            details=details,
        )

    except FileNotFoundError:
        return _fail("Semgrep не установлен — SAST-анализ пропущен.")
    except subprocess.TimeoutExpired:
        return _fail("Превышено время ожидания SAST-анализа.")
    except Exception:
        logger.exception("Ошибка SAST-анализа")
        return _fail("Внутренняя ошибка SAST-анализа.")


async def run_sca(repo_root: Path) -> ScaResult:
    return await asyncio.to_thread(_run_sca_sync, repo_root)


async def run_sast(repo_root: Path) -> SastResult:
    return await asyncio.to_thread(_run_sast_sync, repo_root)
