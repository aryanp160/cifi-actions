# cifi — CI Failure Diagnostics

A GitHub Action that runs [cifi](https://github.com/aryanp160/cifi) against a saved CI log and writes a bounded JSON diagnostic report plus an aggregate GitHub Actions job summary.

## Quick start

Save the output of the test step to a file; GitHub Actions does not automatically pass a previous step's full terminal output to another action.

```yaml
name: Tests
on: [push, pull_request]
permissions:
  contents: read
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7
      - uses: actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0 # v7
        with:
          python-version: "3.12"
      - name: Run pytest
        id: tests
        continue-on-error: true
        run: |
          set -o pipefail
          python -m pytest -q 2>&1 | tee pytest.log
      - name: Diagnose test log
        if: always()
        uses: aryanp160/cifi-actions@<reviewed-40-character-commit-sha>
        with:
          log-file: pytest.log
          parser: pytest
          report-file: artifacts/cifi-report.json
      - name: Preserve test failure
        if: ${{ steps.tests.outcome == 'failure' }}
        run: exit 1
```

Replace the action reference placeholder with the reviewed 40-character commit SHA you intend to use. Pinning a full SHA prevents a branch or tag from silently moving to different action code.

## Inputs

| Input | Required | Default | Description |
|---|---:|---|---|
| `log-file` | Yes | — | CI log path relative to `GITHUB_WORKSPACE`. |
| `parser` | No | `auto` | `auto`, `github_actions`, `pytest`, `jest`, `cargo` or `generic`. |
| `cifi-version` | No | `0.2.2a1` | Exact `tesslore-cifi` version installed from PyPI. |
| `report-file` | No | `cifi-report.json` | Workspace-relative JSON report path. |
| `fail-on-findings` | No | `false` | Fail this action when error diagnostics are found. |
| `max-log-bytes` | No | `10485760` | Maximum log size (10 MiB; hard ceiling 100 MiB). |
| `max-diagnostics` | No | `500` | Maximum retained findings (hard ceiling 10,000). |
| `max-report-bytes` | No | `20971520` | Maximum serialized JSON report size (20 MiB; hard ceiling 100 MiB). |
| `redact-secrets` | No | `true` | Best-effort common credential redaction before JSON export. |

Set lower limits when the workflow processes untrusted or unusually large logs. Set `redact-secrets: "false"` only when the raw report is intentionally required and its storage is appropriately restricted.

## Outputs

| Output | Meaning |
|---|---|
| `failure-count` | Number of error-severity diagnostics retained in the report. |
| `matched-count` | Number of retained diagnostics matched to deterministic cifi rules. |
| `report-file` | Workspace-relative path to the JSON report. |

When the parser reaches its diagnostic cap, report metadata records that additional findings may have been omitted. The output counts describe retained findings, not a guaranteed total across the entire log.

## Resource bounds and path handling

- The input is checked by file size before decoding and read once using a bounded read.
- On POSIX runners, input and output operations use workspace-relative directory descriptors and `O_NOFOLLOW`; report writes use a private temporary file and atomic replacement. This prevents symlink replacement between validation and use. Windows uses a validated path-based fallback because the required no-follow descriptor APIs are not exposed consistently by Python there.
- UTF-8, UTF-8 BOM and BOM-marked UTF-16 logs are supported.
- cifi independently enforces an input byte limit and a diagnostic count limit.
- Diagnostic messages, summaries, source locations and context lines are length-limited by the core parser layer.
- The JSON serializer measures the JSON-compatible report tree before encoding, then writes incrementally through the encoder; the Action streams directly to a temporary report file instead of building a second full JSON string.
- Absolute paths, parent-directory traversal and symbolic-link components are rejected for both input and output paths.
- The action uses a temporary Python virtual environment under `RUNNER_TEMP`; it does not modify the caller's Python packages.
- The temporary environment is removed automatically after execution.

## Secret redaction and report privacy

Redaction is enabled by default in this action. It covers common formats such as bearer credentials, GitHub/GitLab/Slack-style tokens, common API-key patterns, JWT-shaped strings, AWS access-key identifiers, and PEM private-key blocks.

This is best-effort pattern matching, not a secret scanner or guarantee that every credential will be detected. Review reports before sharing them. The JSON report can still contain diagnostic messages, source paths, stack traces and other sensitive data that do not match a configured pattern.

The job summary contains aggregate counts and static text only. It does not copy per-diagnostic messages, paths, explanations or remediation fields from the report.

For artifacts that contain reports, explicitly restrict who can access them and set a retention period appropriate for the sensitivity of your CI output. Do not upload sensitive reports to public artifacts. Avoid running workflows that expose secrets to untrusted pull-request code.

## Runtime and dependency installation

- Python 3.10 or newer; the integration workflow covers Python 3.10, 3.11, 3.12 and 3.13.
- Network access to PyPI and a log file already present in the checked-out workspace are required.
- The default `0.2.2a1` prerelease candidate must be published to PyPI before this action revision is released for general use. The currently published `0.2.2a0` package predates the new size-limit, redaction and streaming-writer APIs and is not a compatible fallback.
- The runner performs an API compatibility check after installation and stops with an explicit error if the selected package does not provide the required hardening interfaces.
- Before publishing an Action release, run the manual **PyPI release readiness** workflow. It performs a clean install of `0.2.2a1` and verifies the expected API surface.
- The action installs the exact `tesslore-cifi` version using the version pins in `constraints.txt`.
- Update and test `constraints.txt` together with `cifi-version` when refreshing the package version.

The current constraints file pins dependency versions but does not yet provide a complete cross-platform hash lock. The `pydantic-core` wheel set varies by Python ABI and runner platform, and the not-yet-published `0.2.2a1` distribution has no verified PyPI artifact hash available yet. Do not describe this installation as hash-verified until a complete lock containing the package and every supported dependency artifact is committed and CI-tested with `pip --require-hashes`.

## Failure behavior

By default, findings do not change the job's success state. Set `fail-on-findings: "true"` to fail this action when one or more error-severity diagnostics are found.

For a failed test step, use `continue-on-error: true`, run cifi with `if: always()`, then explicitly restore the original test result.

Invalid configuration, missing or empty logs, oversized inputs, unsupported parsers, dependency installation errors, reports exceeding the size limit and report-writing errors fail the action. Configuration and input-size validation run before dependency installation.

## Tests

The repository's hardening PR tests the action and matching core source revision together. The CI-only `CIFI_SOURCE_PATH` override is not a public action input and is omitted by normal consumers.

The smoke-test workflow exercises all parser modes and auto-detection on Python 3.10–3.13. It also checks UTF-16 and UTF-8 BOM logs, summary privacy, strict-mode behavior, traversal and symlink rejection, invalid limits, input overwrite protection, missing and empty logs, secret redaction, oversized logs, report-size limits and caller-environment isolation.

## License

Apache-2.0. See `LICENSE`.


## Maintainer integration testing

The repository CI workflow checks out the matching cifi source revision under `cifi-core/src` and sets the runner-only `CIFI_SOURCE_PATH` environment variable. This lets the integration suite exercise the action and core changes together before a new `tesslore-cifi` package version is published.

`CIFI_SOURCE_PATH` is a maintainer/test override, not a public action input. Normal action consumers should omit it and install the published package selected by `cifi-version`.
