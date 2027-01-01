# Contributing to FinWren

## Report a wrong answer

Open an [issue](https://github.com/hai-research-labs/finwren/issues) with:

- the question, word for word, and the question before it if it was a follow-up;
- the answer shown, and its label (SEC verified, or found in the filing);
- the right figure, with a link to the annual report (10-K) that states it.

Issues are public. Please leave out personal data and text from private documents.

## Set up the project

Requirements: [uv](https://docs.astral.sh/uv/) and Python 3.12. The tests need no model, no graphics
card and no access to the SEC: small stand-ins take their place.

```bash
uv sync
uv run pre-commit install --hook-type pre-commit --hook-type pre-push
uv run pytest
```

To run the site with the model, follow "Run it" in the [README](README.md#run-it).

## Propose a change

1. Open an issue first if the change adds a feature or alters an answer, so that the approach can be agreed.
2. Create a branch from `main`. Keep one subject to a pull request.
3. Add the tests together with the change:

| Kind | Where | What it covers |
|---|---|---|
| Edge cases | `tests/unit/` | wrong, missing and misspelt input; the SEC or the model being away |
| Whole app | `tests/integration/`, and `tests/browser/` for pages | the feature as the website and MCP use it |
| As a visitor | `scripts/user_tests.py` | the question as people type it, with figures that must not be shown |

4. Add the feature to [docs/testing.md](docs/testing.md). A test fails when one is missing there.
5. Describe a fixed fault in [docs/engineering-log.md](docs/engineering-log.md): symptom, cause, change, limits, tests.
6. Run the checks that CI runs:

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest --cov=finsight --cov-fail-under=95
uv run playwright install chromium
uv run --group browser pytest tests/browser
```

## Rules

- A figure is shown only when it stands in a filing or is calculated from figures that do. A change must not
  weaken a check to answer more questions.
- Companies and questions of the test sets never enter the training data. The sealed final test
  ([docs/final-test.json](docs/final-test.json)) is not opened before the final measurement.
- Results are stated with the way they were measured, also when they got worse.
- No keys, passwords or private data in the repository.

Contributions are published under the [MIT licence](LICENSE) of the project.
