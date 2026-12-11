# cifi — CI Failure Diagnostics

A GitHub Action that runs [cifi](https://github.com/aryanp160/cifi) against a saved CI log and writes a machine-readable JSON diagnostic report.

cifi uses deterministic parsers and explainable rules. It does not need an LLM API key.

## Quick start

First, save the output of the step you want to diagnose to a file. The action does not automatically capture every previous step's terminal output.

```yaml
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
        shell: bash
        run: |
          set -o pipefail
          python -m pytest -q 2>&1 | tee pytest.log

      - name: Diagnose the test log
        if: always()
        uses: aryanp160/cifi-actions@a52b87d364f20f2f96e7b5ca735e17979d484b7b
        with:
          log-file: pytest.log
          parser: pytest
          report-file: artifacts/cifi-report.json

      # Keep the original test result as the final job result.
      - name: Preserve test failure
        if: ${{ steps.tests.outcome == 'failure' }}
        run: exit 1
```

The example pins each action to a full 40-character commit SHA. When upgrading cifi-actions, review the new commit and update this ref deliberately rather than using a moving branch name.

## Inputs

| Input | Required | Default | Description |
|---|---:|---|---|
| `log-file` | Yes | — | CI log path relative to `GITHUB_WORKSPACE`. |
| `parser` | No | `auto` | `auto`, `github_actions`, `pytest`, `jest`, `cargo`, or `generic`. |
| `cifi-version` | No | `0.2.2a0` | Exact `tesslore-cifi` package version installed from PyPI. |
| `report-file` | No | `cifi-report.json` | Workspace-relative JSON report path. |
| `fail-on-findings` | No | `false` | Set to `true` to fail this action when error diagnostics are found. |

The default package version is currently the prerelease `0.2.2a0`. Keep the version explicit when upgrading so builds remain reproducible.

## Outputs

| Output | Meaning |
|---|---|
| `failure-count` | Number of diagnostics whose severity is `error`. |
| `matched-count` | Number of diagnostics matched to a deterministic cifi rule. |
| `report-file` | Workspace-relative path to the generated JSON report. |

The report includes parsed diagnostics, rule matches, fingerprints, confidence, and remediation details provided by the installed cifi version.

## Supported log encodings

The wrapper reads UTF-8, UTF-8 with BOM, and BOM-marked UTF-16 little- or big-endian logs. UTF-16 support is useful for logs written by Windows PowerShell. The action still passes the decoded text to cifi's normal pipeline.

## Runtime requirements

- GitHub Actions runner with Python 3.10 or newer available on `PATH`.
- Network access to install the selected `tesslore-cifi` version from PyPI.
- A log file already present in the checked-out workspace.

Use `actions/setup-python` before this action to select a predictable Python runtime.

## Security and privacy

- The action does not require a GitHub token or additional repository permissions.
- Input and report paths must remain inside the workspace; absolute paths and path traversal are rejected.
- The action does not print raw log contents to the job summary.
- The JSON report may contain excerpts from your build output, file paths, or diagnostic messages. Treat it as sensitive, review it before uploading or sharing it, and do not publish logs containing credentials or personal data.
- Avoid running workflows that expose secrets on untrusted pull-request code.

## License

Apache-2.0. See [LICENSE](LICENSE).
