# SpecFlow

Reviews a requirements document (PDF, Markdown or UTF-8 text) and writes a report in Russian.

```
uv run --locked specflow path/to/requirements.pdf out/report.md
```

Exit codes: 0 review completed, 2 unusable input (a diagnostic report is written), 3 configuration, 4 incomplete review.

Copy `.env.example` to `.env` and paste one API key (OpenAI, Gemini or Anthropic). To check the key and the model
with one small structured request, without a document:

```
uv run --locked specflow --check-model
```

Tests run without an API key:

```
uv run --locked pytest
```
