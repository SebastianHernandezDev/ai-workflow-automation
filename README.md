# AI Workflow Automation

Backend that receives documents and messages, extracts structured data from
them with a large language model, validates the result and stores it in
PostgreSQL. Built with Python, FastAPI, SQLAlchemy, Pydantic and PostgreSQL.

## Status

Work in progress. This repository is built in stages, and only what is listed
under "Implemented" exists today.

**Implemented (stage 3: data model)**

- SQLAlchemy 2.1 models for the five tables: `documents`, `processing_jobs`,
  `extraction_results`, `validation_issues`, `processing_errors`.
- Hand-written Alembic migration `0001` with explicit constraint names,
  partial indexes and composite foreign keys that keep each row tied to a
  single document.
- Integration tests against PostgreSQL 18 for the migration and for every
  database constraint.

**Implemented (stage 4: environment)**

- Typed settings from environment variables with pydantic-settings; secrets
  are never printed in `repr` or validation errors.
- Ruff (including Bandit security rules), strict mypy and pre-commit hooks.
- GitHub Actions CI: lint and type checks, and the test suite against
  PostgreSQL 18 on Python 3.12 and 3.13. Dependabot keeps dependencies and
  pinned actions up to date.

**Implemented (stage 5: REST API)**

- `POST /api/v1/documents` (PDF or UTF-8 text) and `POST /api/v1/messages`:
  respond `202 Accepted` and store the document and its queued job in one
  transaction. Identical content for the same profile returns the existing
  document (`200`, `duplicate: true`).
- `GET /api/v1/documents` (filters and cursor pagination),
  `GET /api/v1/documents/{id}`, `POST /api/v1/documents/{id}/reprocess`,
  `GET /api/v1/profiles` and `GET /health`.
- API key authentication (`X-API-Key`), request ids, a request body size
  limit and RFC 9457 `problem+json` errors that never expose internals.
- File type checked by content (PDF signature or valid UTF-8 text), never by
  extension; client file names are sanitized and never used as paths.

**Implemented (stage 6: processing and worker)**

- Worker process (`python -m app.worker`) with a PostgreSQL queue
  (`FOR UPDATE SKIP LOCKED`), so several workers can run safely in parallel.
- Text extraction from UTF-8 text and PDF (pypdf). PDFs are parsed in a child
  process with time, memory and page limits.
- Normalization: Unicode NFC, control and invisible format characters removed
  (a common way to hide prompt-injection text), whitespace tidied.
- Retries with exponential backoff and jitter for transient errors,
  immediate failure for permanent ones, every failure recorded in
  `processing_errors`. Jobs of a crashed worker are recovered after a lock
  timeout; graceful shutdown on SIGTERM/SIGINT.

**Implemented (stage 7: LLM integration)**

- `LLMProvider` port with two adapters: Anthropic Claude (official `anthropic`
  SDK, `AsyncAnthropic`) and a deterministic fake. Only
  `app/llm/anthropic_provider.py` imports the SDK. The default provider is the
  fake one (`LLM_PROVIDER=fake`); its results are stored with
  `llm_provider = "fake"` and contain no real data.
- Pydantic extraction schemas v1.0 for `invoice` and `customer_message`
  (fields, types, enums, nulls, format checks). The answer is requested with
  structured outputs and always validated again in our code, on the raw text;
  an answer that fails validation is kept and the document goes to
  `needs_review`.
- Versioned prompts in `app/llm/prompts/`. The document travels between
  delimiters, declared as untrusted data, and cannot close its own block; the
  model gets no tools.
- Errors classified by the SDK's typed exceptions: timeouts, rate limits and
  5xx are retried (at most 2 HTTP requests per queue attempt, 6 per document
  with the defaults); authentication errors, bad requests and refusals are not.
  Server-side refusal fallbacks are on by default (`LLM_FALLBACKS`).
- Each result records the model that actually answered, the prompt and schema
  versions, tokens, latency and an estimated cost (`NULL` when the model's
  price is unknown).

**Planned (not implemented yet)**

- Business validation rules (totals reconciliation, values present in the
  source), the repair attempt and validation issues: stage 8.
- Evaluation set and tuning of effort and model: stage 9.
- Full Docker setup for API and worker: stage 10.

Extraction profiles: `invoice` and `customer_message`.

## Requirements

- Python 3.12 or later and [uv](https://docs.astral.sh/uv/)
- PostgreSQL 18 or later (the schema uses the built-in `uuidv7()` function)
- Docker, optional, to run PostgreSQL locally

## Local setup

```bash
cp .env.example .env          # then set your own password
docker compose up -d db       # PostgreSQL 18 on 127.0.0.1:5432
uv sync
set -a && source .env && set +a
uv run alembic upgrade head
uv run uvicorn app.main:create_app --factory --reload
uv run python -m app.worker     # in a second terminal
```

Interactive API docs: http://127.0.0.1:8000/docs (disabled when `APP_ENV=production`).

```bash
curl -H "X-API-Key: $API_KEY" -F file=@invoice.pdf -F profile=invoice \
  http://127.0.0.1:8000/api/v1/documents
```

## Using Claude

The worker uses the fake provider unless you set `LLM_PROVIDER=anthropic` and
`ANTHROPIC_API_KEY` in `.env`. The default model is `claude-opus-5-6`
(configurable with `LLM_MODEL`). It requires the organization's default 30-day
data retention; under zero data retention use `claude-opus-5-5`.

To check your access with a synthetic invoice, without the database (it makes
one paid API call):

```bash
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
uv run python scripts/llm_smoke.py
```

## Tests

The database tests need `TEST_DATABASE_URL`. The suite **drops and recreates**
that database (and a `<name>_migrations` database next to it), so never point it
at data you want to keep. Without the variable the database tests are skipped.

```bash
uv run pytest
```

Tests never call the real API. The one test that does (`-m llm`) runs only
with `RUN_LLM_TESTS=1` and is not part of CI.

## Development

```bash
uv run pre-commit install     # run the checks on every commit
uv run ruff check .           # lint
uv run ruff format .          # format
uv run mypy                   # strict type check
uv run pytest                 # tests with coverage report
```

## Data model in brief

| Table | Purpose |
| --- | --- |
| `documents` | One row per received file or message; content hash is unique per profile. |
| `processing_jobs` | Work queue in PostgreSQL; at most one queued or running job per document. |
| `extraction_results` | Append-only record of each LLM call: raw output, validated data, tokens, cost. |
| `validation_issues` | Business-rule findings for a result. |
| `processing_errors` | Sanitized technical failures; no stack traces or document content. |

Monetary amounts inside `extraction_results.data` are stored as JSON strings
(for example `"110.00"`) so that they round-trip to `Decimal` without losing
precision or scale.

## License

[MIT](LICENSE)
