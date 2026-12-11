#!/usr/bin/env python3
"""Run cifi against a workspace log without changing the caller's Python environment."""

from __future__ import annotations

import html
import json
import os
import re
import subprocess
import sys
import tempfile
import venv
from pathlib import Path
from typing import Any


SUPPORTED_PARSERS = {"auto", "github_actions", "pytest", "jest", "cargo", "generic"}
VERSION_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9.!+_-]*")
MAX_SUMMARY_ITEMS = 20
MAX_SUMMARY_VALUE_LENGTH = 500


def workspace_file(raw_value: str, label: str, workspace: Path, *, must_exist: bool = False) -> Path:
    """Resolve a relative path and prevent reads or writes outside the workspace."""
    value = raw_value.strip()
    if not value or "\n" in value or "\r" in value:
        raise ValueError(f"{label} must be a non-empty workspace-relative path.")

    candidate = Path(value)
    if candidate.is_absolute():
        raise ValueError(f"{label} must be relative to GITHUB_WORKSPACE.")

    resolved = (workspace / candidate).resolve()
    try:
        resolved.relative_to(workspace)
    except ValueError as exc:
        raise ValueError(f"{label} must stay inside GITHUB_WORKSPACE.") from exc

    if must_exist and not resolved.is_file():
        raise FileNotFoundError(f"{label} does not exist: {value}")
    return resolved


def read_log(path: Path) -> str:
    """Decode UTF-8 and BOM-marked UTF-16 logs."""
    raw = path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", errors="replace")
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig", errors="replace")
    return raw.decode("utf-8", errors="replace")


def validate_configuration() -> str:
    """Fail fast on invalid configuration before creating a virtual environment."""
    workspace = Path(os.environ.get("GITHUB_WORKSPACE", Path.cwd())).resolve()
    if not workspace.is_dir():
        raise ValueError("GITHUB_WORKSPACE does not point to an existing directory.")

    log_path = workspace_file(
        os.environ.get("CIFI_LOG_FILE", ""), "log-file", workspace, must_exist=True
    )
    report_path = workspace_file(
        os.environ.get("CIFI_REPORT_FILE", "cifi-report.json"), "report-file", workspace
    )
    if log_path == report_path:
        raise ValueError("report-file must not overwrite the input log-file.")

    parser_name = os.environ.get("CIFI_PARSER", "auto").strip().lower() or "auto"
    if parser_name not in SUPPORTED_PARSERS:
        choices = ", ".join(sorted(SUPPORTED_PARSERS))
        raise ValueError(f"Unsupported parser '{parser_name}'. Choose one of: {choices}.")

    fail_on_findings = os.environ.get("CIFI_FAIL_ON_FINDINGS", "false").strip().lower()
    if fail_on_findings not in {"true", "false"}:
        raise ValueError("fail-on-findings must be either 'true' or 'false'.")

    if not read_log(log_path).strip():
        raise ValueError("The supplied CI log file is empty.")

    version = os.environ.get("CIFI_VERSION", "0.2.2a0").strip() or "0.2.2a0"
    if not VERSION_PATTERN.fullmatch(version):
        raise ValueError("cifi-version must be an exact package version.")
    return version


def install_cifi(version: str, python_executable: Path) -> None:
    """Install the exact package version with tested dependency constraints."""
    action_path = Path(os.environ.get("CIFI_ACTION_PATH", Path(__file__).resolve().parent))
    constraints_path = action_path / "constraints.txt"
    if not constraints_path.is_file():
        raise FileNotFoundError("The action's dependency constraints file is missing.")

    subprocess.run(
        [
            str(python_executable), "-m", "pip", "install",
            "--disable-pip-version-check", "--no-input", "--pre",
            "--constraint", str(constraints_path),
            f"tesslore-cifi=={version}",
        ],
        check=True,
    )


def write_outputs(failure_count: int, matched_count: int, report_relative: str) -> None:
    output_file = os.environ.get("GITHUB_OUTPUT")
    if not output_file:
        return
    with open(output_file, "a", encoding="utf-8") as handle:
        handle.write(f"failure-count={failure_count}\n")
        handle.write(f"matched-count={matched_count}\n")
        handle.write(f"report-file={report_relative}\n")


def safe_markdown(value: Any, limit: int = MAX_SUMMARY_VALUE_LENGTH) -> str:
    """Render untrusted diagnostic text as bounded, escaped Markdown text."""
    text = " ".join(str(value if value is not None else "").split())
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    text = html.escape(text, quote=True).replace("|", "&#124;")
    for marker in ("\\", chr(96), "*", "_", "[", "]", "(", ")", "!"):
        text = text.replace(marker, f"\\{marker}")
    return text or "—"


def confidence_label(score: Any) -> str:
    try:
        numeric_score = float(score)
    except (TypeError, ValueError):
        return "Unknown"
    if numeric_score >= 0.85:
        return "High"
    if numeric_score >= 0.60:
        return "Medium"
    return "Low"


def write_summary(
    report_data: dict[str, Any],
    failure_count: int,
    matched_count: int,
    report_relative: str,
) -> None:
    """Write useful, bounded findings without copying raw log excerpts."""
    summary_file = os.environ.get("GITHUB_STEP_SUMMARY")
    if not summary_file:
        return

    diagnostics = report_data.get("diagnostics") or []
    lines = [
        "## cifi — CI failure diagnostics",
        "",
        f"- **Error diagnostics:** {failure_count}",
        f"- **Rule-matched diagnostics:** {matched_count}",
        f"- **JSON report:** {safe_markdown(report_relative, 240)}",
        "",
    ]

    if not diagnostics:
        lines.append("No diagnostics were reported for this log.")
    else:
        lines.extend(["### Findings", ""])
        for index, diagnostic in enumerate(diagnostics[:MAX_SUMMARY_ITEMS], start=1):
            rule = diagnostic.get("rule_match") or {}
            location = diagnostic.get("location") or {}
            explanation = diagnostic.get("explainability") or {}
            lines.extend([
                f"#### {index}. {safe_markdown(diagnostic.get('summary', 'Diagnostic'))}",
                "",
                (
                    f"- **Severity:** {safe_markdown(diagnostic.get('severity', 'unknown'), 40)}"
                    f" · **Category:** {safe_markdown(diagnostic.get('category', 'unknown'), 80)}"
                ),
            ])

            if rule:
                rule_id = safe_markdown(rule.get("rule_id", "Matched rule"), 80)
                rule_name = safe_markdown(rule.get("rule_name", ""), 120)
                lines.append(f"- **Rule:** {rule_id} — {rule_name}")
            else:
                lines.append("- **Rule:** No deterministic rule matched")

            lines.append(f"- **Confidence:** {confidence_label(diagnostic.get('confidence_score'))}")

            if location.get("file_path"):
                location_text = safe_markdown(location["file_path"], 200)
                if location.get("line_number"):
                    location_text += f":{safe_markdown(location['line_number'], 20)}"
                lines.append(f"- **Location:** {location_text}")

            if explanation.get("reason"):
                lines.append(f"- **Explanation:** {safe_markdown(explanation['reason'])}")
            if diagnostic.get("suggested_remediation"):
                lines.append(
                    f"- **Suggested fix:** {safe_markdown(diagnostic['suggested_remediation'])}"
                )
            lines.append("")

        remaining = len(diagnostics) - MAX_SUMMARY_ITEMS
        if remaining > 0:
            lines.append(f"_And {remaining} additional finding(s) in the JSON report._")

    with open(summary_file, "a", encoding="utf-8") as handle:
        handle.write("\n".join(lines).rstrip() + "\n")


def execute() -> int:
    """Run cifi inside the isolated environment after installation."""
    from cifi.exporter import JSONExporter
    from cifi.pipeline import LogIntelligencePipeline

    workspace = Path(os.environ.get("GITHUB_WORKSPACE", Path.cwd())).resolve()
    log_path = workspace_file(
        os.environ.get("CIFI_LOG_FILE", ""), "log-file", workspace, must_exist=True
    )
    report_path = workspace_file(
        os.environ.get("CIFI_REPORT_FILE", "cifi-report.json"), "report-file", workspace
    )

    if log_path == report_path:
        raise ValueError("report-file must not overwrite the input log-file.")

    parser_name = os.environ.get("CIFI_PARSER", "auto").strip().lower() or "auto"
    if parser_name not in SUPPORTED_PARSERS:
        choices = ", ".join(sorted(SUPPORTED_PARSERS))
        raise ValueError(f"Unsupported parser '{parser_name}'. Choose one of: {choices}.")

    fail_on_findings = os.environ.get("CIFI_FAIL_ON_FINDINGS", "false").strip().lower()
    if fail_on_findings not in {"true", "false"}:
        raise ValueError("fail-on-findings must be either 'true' or 'false'.")

    log_content = read_log(log_path)
    if not log_content.strip():
        raise ValueError("The supplied CI log file is empty.")

    report = LogIntelligencePipeline().run(
        log_content,
        source_name=log_path.relative_to(workspace).as_posix(),
        parser_type=None if parser_name == "auto" else parser_name,
    )

    diagnostics = report.diagnostics
    failure_count = sum(
        1 for item in diagnostics
        if getattr(item.severity, "value", item.severity) == "error"
    )
    matched_count = sum(1 for item in diagnostics if item.rule_match is not None)

    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_json = JSONExporter().export_json(report, pretty=True)
    report_data = json.loads(report_json)
    report_path.write_text(report_json + "\n", encoding="utf-8")

    report_relative = report_path.relative_to(workspace).as_posix()
    write_outputs(failure_count, matched_count, report_relative)
    write_summary(report_data, failure_count, matched_count, report_relative)

    print(
        f"cifi completed: {failure_count} error diagnostic(s), "
        f"{matched_count} rule-matched diagnostic(s)."
    )
    print(f"JSON report: {report_relative}")

    if fail_on_findings == "true" and failure_count > 0:
        print("cifi found error diagnostics; failing because fail-on-findings=true.")
        return 1
    return 0


def run_isolated(version: str) -> int:
    """Use a short-lived virtual environment without altering caller packages."""
    runner_temp = os.environ.get("RUNNER_TEMP")
    temp_parent: str | None = None
    if runner_temp:
        temp_path = Path(runner_temp)
        temp_path.mkdir(parents=True, exist_ok=True)
        if not temp_path.is_dir():
            raise ValueError("RUNNER_TEMP does not point to a directory.")
        temp_parent = str(temp_path)

    with tempfile.TemporaryDirectory(prefix="cifi-action-", dir=temp_parent) as temp_dir:
        environment_path = Path(temp_dir) / "venv"
        venv.EnvBuilder(with_pip=True).create(environment_path)
        if os.name == "nt":
            python_executable = environment_path / "Scripts" / "python.exe"
        else:
            python_executable = environment_path / "bin" / "python"

        install_cifi(version, python_executable)
        completed = subprocess.run(
            [str(python_executable), str(Path(__file__).resolve()), "--execute"],
            env=os.environ.copy(),
            check=False,
        )
        return completed.returncode


def main() -> int:
    try:
        if sys.argv[1:] == ["--execute"]:
            return execute()
        if sys.argv[1:]:
            raise ValueError("run_cifi.py does not accept command-line arguments.")
        version = validate_configuration()
        return run_isolated(version)
    except subprocess.CalledProcessError as error:
        print(
            "cifi action error: dependency installation failed "
            f"with exit code {error.returncode}.",
            file=sys.stderr,
        )
        return error.returncode or 1
    except (ImportError, OSError, RuntimeError, ValueError) as error:
        print(f"cifi action error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
