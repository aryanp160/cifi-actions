#!/usr/bin/env python3
"""Run cifi against a workspace log and expose safe GitHub Actions outputs."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path


SUPPORTED_PARSERS = {"auto", "github_actions", "pytest", "jest", "cargo", "generic"}
VERSION_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9.!+_-]*")


def workspace_file(raw_value: str, label: str, workspace: Path) -> Path:
    """Resolve a relative file path and prevent reads/writes outside the workspace."""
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
    return resolved


def read_log(path: Path) -> str:
    """Decode common CI log encodings, including Windows PowerShell UTF-16 output."""
    raw = path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", errors="replace")
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig", errors="replace")
    return raw.decode("utf-8", errors="replace")


def install_cifi(version: str) -> None:
    """Install the exact requested PyPI release without invoking a shell."""
    if not VERSION_PATTERN.fullmatch(version):
        raise ValueError(
            "cifi-version contains unsupported characters; provide an exact package version."
        )

    subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--disable-pip-version-check",
            "--no-input",
            "--pre",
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


def write_summary(failure_count: int, matched_count: int) -> None:
    summary_file = os.environ.get("GITHUB_STEP_SUMMARY")
    if not summary_file:
        return

    summary = (
        "### cifi — CI failure diagnostics\n\n"
        f"- Error diagnostics: **{failure_count}**\n"
        f"- Diagnostics matched to a deterministic rule: **{matched_count}**\n"
        "- A JSON diagnostic report was written to the configured workspace path.\n"
    )
    with open(summary_file, "a", encoding="utf-8") as handle:
        handle.write(summary)


def main() -> int:
    workspace = Path(os.environ.get("GITHUB_WORKSPACE", Path.cwd())).resolve()
    if not workspace.is_dir():
        raise ValueError("GITHUB_WORKSPACE does not point to an existing directory.")

    log_path = workspace_file(os.environ.get("CIFI_LOG_FILE", ""), "log-file", workspace)
    report_path = workspace_file(
        os.environ.get("CIFI_REPORT_FILE", "cifi-report.json"),
        "report-file",
        workspace,
    )

    if log_path == report_path:
        raise ValueError("report-file must not overwrite the input log-file.")
    if not log_path.is_file():
        raise FileNotFoundError(f"CI log file does not exist: {log_path.relative_to(workspace)}")

    parser_name = os.environ.get("CIFI_PARSER", "auto").strip().lower() or "auto"
    if parser_name not in SUPPORTED_PARSERS:
        choices = ", ".join(sorted(SUPPORTED_PARSERS))
        raise ValueError(f"Unsupported parser '{parser_name}'. Choose one of: {choices}.")

    version = os.environ.get("CIFI_VERSION", "0.2.2a0").strip() or "0.2.2a0"
    fail_on_findings = os.environ.get("CIFI_FAIL_ON_FINDINGS", "false").strip().lower()
    if fail_on_findings not in {"true", "false"}:
        raise ValueError("fail-on-findings must be either 'true' or 'false'.")

    log_content = read_log(log_path)
    if not log_content.strip():
        raise ValueError("The supplied CI log file is empty.")

    install_cifi(version)

    from cifi.exporter import JSONExporter
    from cifi.pipeline import LogIntelligencePipeline

    source_name = log_path.relative_to(workspace).as_posix()
    report = LogIntelligencePipeline().run(
        log_content,
        source_name=source_name,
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
    report_path.write_text(report_json + "\n", encoding="utf-8")

    report_relative = report_path.relative_to(workspace).as_posix()
    write_outputs(failure_count, matched_count, report_relative)
    write_summary(failure_count, matched_count)

    print(
        "cifi completed: "
        f"{failure_count} error diagnostic(s), "
        f"{matched_count} rule-matched diagnostic(s)."
    )
    print(f"JSON report: {report_relative}")

    if fail_on_findings == "true" and failure_count > 0:
        print("cifi found error diagnostics; failing because fail-on-findings=true.")
        return 1
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, ValueError) as error:
        print(f"cifi action error: {error}", file=sys.stderr)
        raise SystemExit(1)
