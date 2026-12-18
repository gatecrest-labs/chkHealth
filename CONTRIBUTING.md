# Contributing

Thank you for considering a contribution to check.health!

## Development Setup

```bash
git clone <repo-url>
cd check.health
uv sync
cp .env.example .env  # fill in values
python manage_users.py add dev --role admin
uv run flask --app app run --debug
```

## Running Tests

```bash
uv run pytest -v
```

## Branch Convention

- `main` — stable releases
- `development` — active development; open PRs against this branch
- Feature branches: `feat/<short-description>`

## Pull Requests

1. Fork the repo and create a feature branch from `development`
2. Write tests for new behaviour
3. Never return `str(exc)`, `repr(exc)` or a traceback in a response. Show the
   message of an error the app raised itself with `public_message()`, and log
   anything unexpected with `internal_error()` (both in `app/errors.py`) or
   `internal_api_error()` / `upstream_api_error()` (in `app/security.py`).
4. Ensure all tests pass (`uv run pytest`)
5. Open a PR against the `development` branch with a clear description

CI also runs the shared security checks (CodeQL, a gitleaks secret scan and dependency
review) from [.github/workflows/security-checks.yml](.github/workflows/security-checks.yml).
They warn instead of failing for now; read their summary on your pull request.
