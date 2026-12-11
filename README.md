# cifi — CI Failure Diagnostics

A GitHub Action that runs [cifi](https://github.com/aryanp160/cifi) against saved CI logs and writes an explainable JSON diagnostic report and a useful GitHub Actions job summary.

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
| `cifi-version` | No | `0.2.2a0` | Exact `tesslore-cifi` version installed from PyPI. |
| `report-file` | No | `cifi-report.json` | Workspace-relative JSON report path. |
| `fail-on-findings` | No | `false` | Fail this action when error diagnostics are found. |

## Outputs

| Output | Meaning |
|---|---|
| `failure-count` | Number of error-severity diagnostics. |
| `matched-count` | Number of diagnostics matched to deterministic cifi rules. |
| `report-file` | Workspace-relative path to the JSON report. |

## Runtime and installation

- Python 3.10 or newer; the integration workflow covers Python 3.10, 3.11, 3.12 and 3.13.
- The action creates a temporary virtual environment under `RUNNER_TEMP` and removes it after execution.
- The caller's Python packages are not modified.
- The exact `tesslore-cifi` version is installed using the tested dependency pins in `constraints.txt`.
- Update and test `constraints.txt` together with `cifi-version` when refreshing the package version.
- Network access to PyPI and a log file already present in the workspace are required.

## GitHub Actions summary

The job summary shows error counts, rule matches, normalized severity and categories, deterministic rule identifiers/names, and confidence labels. It deliberately omits log-derived summaries, source paths, explanations and raw excerpts to reduce accidental disclosure. Detailed explanations, paths, remediation and log context remain in the JSON report.

The JSON report can still contain diagnostic messages and context extracted from the source log. Review it before uploading or sharing it.

## Failure behavior

By default, findings do not change the job's success state. Set `fail-on-findings: "true"` to fail this action when error-severity diagnostics are found. For a failed test step, use `continue-on-error: true`, run cifi with `if: always()`, then explicitly restore the original test result.

Invalid configuration, missing or empty logs, dependency installation errors and report-writing errors fail the action. Configuration validation runs before dependency installation.

## Security and privacy

- No GitHub token or additional repository permissions are required.
- Absolute paths and paths escaping `GITHUB_WORKSPACE` are rejected for both input and output.
- Logs are processed locally on the runner and are not sent to Tesslore.
- Raw log contents are not printed to the job summary.
- The JSON report may contain file paths, excerpts or diagnostic messages. Treat it as sensitive and do not publish reports containing credentials or personal data.
- Avoid exposing secrets to untrusted pull-request code.

## Tests

The smoke-test workflow exercises pytest, Jest, Cargo, GitHub Actions and generic parsers, plus automatic detection, on Python 3.10–3.13. It checks UTF-16 and UTF-8 BOM logs, summary content and privacy, strict-mode behavior, path traversal, unsupported parsers, input overwrite protection, missing and empty logs, and that installation leaves the caller's Python environment unchanged.

## License

Apache-2.0. See `LICENSE`.
