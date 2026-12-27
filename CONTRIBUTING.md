# Contributing

Issues and pull requests are welcome.

Install [uv](https://docs.astral.sh/uv/), then run the checks:

```bash
uv sync
uv run ruff format --check .
uv run ruff check .
uv run mypy
uv run pytest
```

The tests do not use the network, and they do not need an API key.

Do not put API keys or licensed probe data in issues, tests, or commits. Use invented segment ids and values.
