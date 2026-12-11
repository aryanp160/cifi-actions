#!/usr/bin/env python3
"""Run cifi against a workspace log without changing the caller's Python environment."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import venv
from pathlib import Path, PureWindowsPath
from typing import Any


SUPPORTED_PARSERS = {"auto", "github_actions", "pytest", "jest", "cargo", "generic"}
VERSION_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9.!+_-]*")
DEFAULT_MAX_LOG_BYTES = 10 * 1024 * 1024
DEFAULT_MAX_DIAGNOSTICS = 500
DEFAULT_MAX_REPORT_BYTES = 20 * 1024 * 1024


def positive_int_setting(name: str, default: int, minimum: int, maximum: int) -> int:
    raw_value = os.environ.get(name, str(default)).strip()
    if not raw_value.isdecimal():
        raise ValueError(f"{name} must be a positive integer.")
    value = int(raw_value)
    if value < minimum or value > maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}.")
    return value


def workspace_file(
    raw_value: str,
    label: str,
    workspace: Path,
    *,
    must_exist: bool = False,
) -> Path:
    """Resolve a workspace-relative path and reject traversal and symlink components."""
    value = raw_value.strip()
    if not value or "\n" in value or "\r" in value or "\x00" in value:
        raise ValueError(f"{label} must be a non-empty workspace-relative path.")

    candidate = Path(value)
    windows_candidate = PureWindowsPath(value)
    if candidate.is_absolute() or windows_candidate.is_absolute() or windows_candidate.drive:
        raise ValueError(f"{label} must be relative to GITHUB_WORKSPACE.")

    current = workspace
    for part in candidate.parts:
        if part in ("", "."):
            continue
        if part == "..":
            raise ValueError(f"{label} must not contain parent-directory traversal.")
        current = current / part
        if current.is_symlink():
            raise ValueError(f"{label} must not contain symbolic links.")

    resolved = current.resolve(strict=must_exist)
    try:
        resolved.relative_to(workspace)
    except ValueError as exc:
        raise ValueError(f"{label} must stay inside GITHUB_WORKSPACE.") from exc

    if must_exist and not resolved.is_file():
        raise FileNotFoundError(f"{label} does not exist or is not a regular file: {value}")
    if not must_exist and resolved.exists() and not resolved.is_file():
        raise ValueError(f"{label} must identify a file, not a directory.")
    return resolved


def read_log(path: Path, max_bytes: int) -> str:
    """Read at most max_bytes plus one sentinel byte before decoding."""
    with path.open("rb") as handle:
        raw = handle.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise ValueError(f"Log file exceeds the configured maximum of {max_bytes} bytes.")

    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", errors="replace")
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig", errors="replace")
    return raw.decode("utf-8", errors="replace")


def validate_configuration() -> tuple[str, int, int, int, bool]:
    """Validate action inputs without reading the complete log."""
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

    max_log_bytes = positive_int_setting(
        "CIFI_MAX_LOG_BYTES", DEFAULT_MAX_LOG_BYTES, 1, 100 * 1024 * 1024
    )
    max_diagnostics = positive_int_setting(
        "CIFI_MAX_DIAGNOSTICS", DEFAULT_MAX_DIAGNOSTICS, 1, 10000
    )
    max_report_bytes = positive_int_setting(
        "CIFI_MAX_REPORT_BYTES", DEFAULT_MAX_REPORT_BYTES, 1024, 100 * 1024 * 1024
    )

    parser_name = os.environ.get("CIFI_PARSER", "auto").strip().lower() or "auto"
    if parser_name not in SUPPORTED_PARSERS:
        choices = ", ".join(sorted(SUPPORTED_PARSERS))
        raise ValueError(f"Unsupported parser '{parser_name}'. Choose one of: {choices}.")

    fail_on_findings = os.environ.get("CIFI_FAIL_ON_FINDINGS", "false").strip().lower()
    if fail_on_findings not in {"true", "false"}:
        raise ValueError("fail-on-findings must be either 'true' or 'false'.")

    redact_setting = os.environ.get("CIFI_REDACT_SECRETS", "true").strip().lower()
    if redact_setting not in {"true", "false"}:
        raise ValueError("redact-secrets must be either 'true' or 'false'.")

    log_size = log_path.stat().st_size
    if log_size == 0:
        raise ValueError("The supplied CI log file is empty.")
    if log_size > max_log_bytes:
        raise ValueError(f"Log file is {log_size} bytes; max-log-bytes is {max_log_bytes}.")

    version = os.environ.get("CIFI_VERSION", "0.2.2a0").strip() or "0.2.2a0"
    if not VERSION_PATTERN.fullmatch(version):
        raise ValueError("cifi-version must be an exact package version.")

    return (
        version,
        max_log_bytes,
        max_diagnostics,
        max_report_bytes,
        redact_setting == "true",
    )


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


def write_summary(
    report_data: dict[str, Any],
    failure_count: int,
    matched_count: int,
    report_relative: str,
) -> None:
    """Write aggregate counts only; never copy diagnostic or log-derived text."""
    summary_file = os.environ.get("GITHUB_STEP_SUMMARY")
    if not summary_file:
        return

    diagnostics = report_data.get("diagnostics") or []
    lines = [
        "## cifi — CI failure diagnostics",
        "",
        f"- **Error diagnostics:** {int(failure_count)}",
        f"- **Rule matches:** {int(matched_count)}",
        "",
        "### Findings summary",
        "",
        f"cifi produced {len(diagnostics)} diagnostic item(s).",
        "Diagnostic details and log context are available in the JSON report output.",
        "No diagnostic messages, paths, explanations or remediation text are copied into this summary.",
    ]
    with open(summary_file, "a", encoding="utf-8") as handle:
        handle.write("\n".join(lines).rstrip() + "\n")


def workspace_directory(
    raw_value: str,
    label: str,
    workspace: Path,
    *,
    must_exist: bool = False,
) -> Path:
    """Resolve a workspace-relative directory and reject symlinks and traversal."""
    value = raw_value.strip()
    if not value or "\n" in value or "\r" in value or "\x00" in value:
        raise ValueError(f"{label} must be a non-empty workspace-relative path.")

    candidate = Path(value)
    windows_candidate = PureWindowsPath(value)
    if candidate.is_absolute() or windows_candidate.is_absolute() or windows_candidate.drive:
        raise ValueError(f"{label} must be relative to GITHUB_WORKSPACE.")

    current = workspace
    for part in candidate.parts:
        if part in ("", "."):
            continue
        if part == "..":
            raise ValueError(f"{label} must not contain parent-directory traversal.")
        current = current / part
        if current.is_symlink():
            raise ValueError(f"{label} must not contain symbolic links.")

    resolved = current.resolve(strict=must_exist)
    try:
        resolved.relative_to(workspace)
    except ValueError as exc:
        raise ValueError(f"{label} must stay inside GITHUB_WORKSPACE.") from exc
    if must_exist and not resolved.is_dir():
        raise FileNotFoundError(f"{label} does not exist or is not a directory: {value}")
    return resolved


def execute() -> int:
    """Run cifi inside the isolated environment after installation."""
    (
        _version,
        max_log_bytes,
        max_diagnostics,
        max_report_bytes,
        redact_secrets,
    ) = validate_configuration()

    workspace = Path(os.environ.get("GITHUB_WORKSPACE", Path.cwd())).resolve()
    source_setting = os.environ.get("CIFI_SOURCE_PATH", "").strip()
    if source_setting:
        source_path = workspace_directory(
            source_setting,
            "cifi-source-path",
            workspace,
            must_exist=True,
        )
        if not (source_path / "cifi" / "__init__.py").is_file():
            raise ValueError("cifi-source-path must contain the cifi Python package.")
        sys.path.insert(0, str(source_path))

    # Import only after the optional workspace source path has been validated and
    # added ahead of the installed wheel in sys.path.
    from cifi.exporter import JSONExporter
    from cifi.pipeline import LogIntelligencePipeline

    log_path = workspace_file(
        os.environ.get("CIFI_LOG_FILE", ""), "log-file", workspace, must_exist=True
    )
    report_path = workspace_file(
        os.environ.get("CIFI_REPORT_FILE", "cifi-report.json"), "report-file", workspace
    )
    if log_path == report_path:
        raise ValueError("report-file must not overwrite the input log-file.")

    parser_name = os.environ.get("CIFI_PARSER", "auto").strip().lower() or "auto"
    fail_on_findings = os.environ.get("CIFI_FAIL_ON_FINDINGS", "false").strip().lower()

    log_content = read_log(log_path, max_log_bytes)
    if not log_content.strip():
        raise ValueError("The supplied CI log file is empty.")

    pipeline = LogIntelligencePipeline(
        max_input_bytes=max_log_bytes,
        max_diagnostics=max_diagnostics,
    )
    report = pipeline.run(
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
    report_json = JSONExporter().export_json(
        report,
        pretty=True,
        redact_secrets=redact_secrets,
        max_bytes=max_report_bytes - 1,
    )
    report_path.write_text(report_json + "\n", encoding="utf-8")

    report_relative = report_path.relative_to(workspace).as_posix()
    write_outputs(failure_count, matched_count, report_relative)
    write_summary(json.loads(report_json), failure_count, matched_count, report_relative)

    print(
        f"cifi completed: {failure_count} error diagnostic(s), "
        f"{matched_count} rule-matched diagnostic(s)."
    )
    if report.metadata.get("diagnostics_limit_reached"):
        print("cifi reached its diagnostic limit; additional findings may have been omitted.")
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
        version, *_ = validate_configuration()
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
