# SpecFlow

Reviews a requirements document (PDF, Markdown or UTF-8 text) and writes a report in Russian.

```
uv run --locked specflow path/to/requirements.pdf out/report.md
```

Exit codes: 0 review completed, 2 unusable input (a diagnostic report is written), 3 configuration, 4 incomplete review.

Tests run without an API key:

```
uv run --locked pytest
```
