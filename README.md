# cifi — CI Failure Diagnostics

A GitHub Action that runs [cifi](https://github.com/aryanp160/cifi) against a saved CI log and writes an explainable JSON diagnostic report plus a useful GitHub Actions job summary.

cifi uses deterministic parsers and explicit rules. It does not need an LLM API key.

## Quick start

Save the output of the step you want to diagnose to a file. GitHub Actions does not automatically pass the complete terminal output of a previous step to another action.

    name: Tests

    on:
      push:
      pull_request:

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

          - name: Diagnose the test log
            if: always()
            uses: aryanp160/cifi-actions@<full-commit-sha>
            with:
              log-file: pytest.log
              parser: pytest
              report-file: artifacts/cifi-report.json

          # Preserve the original test result after diagnostics have been written.
          - name: Preserve test failure
            if: ${{ steps.tests.outcome == 'failure' }}
            run: exit 1

Replace <full-commit-sha> with the reviewed 40-character commit SHA you intend to use. Pinning a full SHA prevents a tag or branch from silently moving to different action code.

## What the action does

1. Validates that input and output paths stay inside GITHUB_WORKSPACE.
2. Reads the saved log, including UTF-8, UTF-8 BOM and BOM-marked UTF-16.
3. Creates a temporary Python virtual environment under RUNNER_TEMP.
4. Installs the exact tesslore-cifi version selected by cifi-version.
5. Runs cifi's parser, deterministic rule engine and JSON exporter.
6. Writes a JSON report and a bounded GitHub Actions job summary.
7. Exposes counts and the report path as step outputs.

The temporary environment is removed after the action finishes. It does not install cifi or its dependencies into the caller's Python environment.

## Inputs

| Input | Required | Default | Description |
|---|---:|---|---|
| log-file | Yes | — | CI log path relative to GITHUB_WORKSPACE. |
| parser | No | auto | auto, github_actions, pytest, jest, cargo or generic. |
| cifi-version | No | 0.2.2a0 | Exact tesslore-cifi package version installed from PyPI. |
| report-file | No | cifi-report.json | Workspace-relative JSON report path. |
| fail-on-findings | No | false | Set to true to fail this action when error diagnostics are found. |

The default package version is the prerelease 0.2.2a0. The runner explicitly opts into prereleases and installs the exact version, rather than selecting a different package release implicitly.

## Outputs

| Output | Meaning |
|---|---|
| failure-count | Number of diagnostics whose severity is error. |
| matched-count | Number of diagnostics matched to a deterministic cifi rule. |
| report-file | Workspace-relative path to the generated JSON report. |

The JSON report contains the parsed diagnostics and the rule matches, fingerprints, confidence, explainability and remediation information supplied by the installed cifi version.

## GitHub Actions job summary

The action adds a compact summary containing error and matched-rule counts, diagnostic categories, matched rule identifiers, confidence labels, source locations, explanations and suggested fixes when available.

It deliberately does not copy raw log excerpts or full exception messages into the job summary. Diagnostic summaries, explanations and suggested fixes are treated as untrusted text, HTML-escaped and length-limited before they are written.

The JSON report can still contain diagnostic messages and context extracted from the source log. Review it before uploading or sharing it.

## Runtime requirements

- A GitHub Actions runner with Python 3.10 or newer on PATH.
- Network access to install the selected tesslore-cifi version from PyPI.
- A log file already present in the checked-out workspace.
- Bash, as required by this composite action's runner step.

Use actions/setup-python before this action to choose a predictable Python runtime.

## Failure behavior

By default, cifi reports findings but does not change the job's success state. Use fail-on-findings: "true" to make this action return a failure when one or more error-severity diagnostics are found.

When you are diagnosing a test step that can fail, use continue-on-error: true on that test step, run cifi with if: always(), and then explicitly restore the original test result. This prevents a diagnostic step from accidentally hiding a failed test.

The action itself fails for invalid inputs, missing or empty logs, package installation errors, or report-writing errors.

## Security and privacy

- The action does not require a GitHub token or additional repository permissions.
- Input and report paths must remain inside the workspace; absolute paths and path traversal are rejected.
- The action runs cifi in a temporary virtual environment and does not alter the caller's Python packages.
- Raw logs are processed locally on the GitHub Actions runner and are not sent to Tesslore.
- Raw log contents are not printed to the GitHub Actions job summary.
- The JSON report may contain excerpts from build output, file paths or diagnostic messages. Treat it as sensitive and do not publish reports containing credentials or personal data.
- Avoid running workflows that expose secrets to untrusted pull-request code.

## Development and tests

The repository's smoke-test workflow exercises explicit pytest, Jest, Cargo, GitHub Actions and generic parsers, plus automatic parser detection. It also checks strict-mode behavior, path validation, input-log overwrite protection and that cifi installation leaves the caller's Python package environment unchanged.

## License

Apache-2.0. See LICENSE.
