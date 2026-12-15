# SchoolSync: schema registry and clean-table service

School groups send data in their own shapes. An AI model suggests a typed design for each table;
this service checks each suggestion against the real rows, saves approved designs as numbered,
unchangeable versions, builds typed clean tables from them, and says whether two tables can be
joined without counting rows twice. It implements [`openapi.yaml`](openapi.yaml).

- Design decisions and what was decided against: [`docs/adr/0001-schoolsync-service-design.md`](docs/adr/0001-schoolsync-service-design.md)
- What I would change in the API: [`docs/openapi-notes.md`](docs/openapi-notes.md)

## Quick start

You need Python 3.11+ and PostgreSQL 16 (no Docker), with one database for the service and an
empty one for the tests.

```bash
export DATABASE_URL=postgresql://schoolsync:schoolsync@localhost:5432/schoolsync
export TEST_DATABASE_URL=postgresql://schoolsync:schoolsync@localhost:5432/schoolsync_test

make setup migrate seed run     # virtualenv, tables, term 1 data, then the API on http://localhost:8000
```

In a second terminal, with the same variables:

```bash
make test                       # unit tests, database tests, then tests/public against the running service
```

Instead of exporting, you can copy `.env.example` to `.env` and edit it; `make` reads it, and
variables already set in the environment win. `.env` is git-ignored.

To try the API:

```bash
curl -s -X POST http://localhost:8000/v1/tenants/green_valley/suggestions \
  -H "X-Api-Key: gv_live_7f3a9c51e2" -H "Content-Type: application/json" \
  -d @suggestions/term_1/green_valley_exam_marks.json
```

## Make targets

| Target | What it does |
|---|---|
| `make setup` | Creates `.venv` and installs pinned dependencies (`requirements-dev.txt`) |
| `make migrate` | Runs the Alembic migrations; works on an empty database |
| `make seed` / `make seed-term2` | Loads the term 1 / term 2 raw rows with `seed/load_seed.py` |
| `make run` | Starts the API and its build workers on `HOST:PORT` (default `127.0.0.1:8000`) |
| `make test` | `test-unit`, `test-db`, then `test-public` (below) |
| `make lint` | `ruff check` |

## Configuration

Every setting is an environment variable. Nothing secret has a default.

| Variable | Default | Meaning |
|---|---|---|
| `DATABASE_URL` | (required) | The service's database |
| `TEST_DATABASE_URL` | (required for `make test-db`) | An empty database the database tests may wipe; must differ from `DATABASE_URL` |
| `BASE_URL` | `http://localhost:8000` | Where `tests/public` finds the running service |
| `TENANTS_FILE` | `seed/tenants.json` | JSON object mapping each API key to its school group |
| `HOST`, `PORT` | `127.0.0.1`, `8000` | Where the API listens |
| `LOG_LEVEL` | `INFO` | |
| `BUILD_WORKERS` | `2` | Build worker threads in the service |
| `DB_POOL_SIZE` | `10` | Request connection pool size (workers have their own connections) |
| `RETIRED_BUILD_GRACE_SECONDS` | `300` | How long a replaced clean table is kept for readers still on it |

## Tests

| Suite | Needs | Covers |
|---|---|---|
| `tests/unit` | nothing | Every rule as a plain function, including each wrong AI suggestion in the seed data; tenant gate, errors, logs |
| `tests/db` | `TEST_DATABASE_URL` | Migrates the empty test database from scratch, then: value conversion in PostgreSQL, checks, versions, builds, jobs, paging, joins, activation, hostile names and tenant isolation through every endpoint, concurrency |
| `tests/public` | the service running on `BASE_URL`, using `DATABASE_URL` | The 22 public tests, unchanged |

The public tests are split by data: `term1` tests run with term 1 loaded, `term2` tests after
`make seed-term2`. The full cycle is `make seed`, `make test`, `make seed-term2`, `make test`.

## How it works

```
raw_records ──> POST /suggestions ──> checks ──> decision ──> version N ──> POST /builds ──> clean.b_<id>
 (the loader)        (AI design)      (facts from SQL,       (immutable)     (worker job)     (typed table)
                                       rules in Python)
```

1. **Check.** The raw rows are read once through the design into a temporary table: each value
   as received, trimmed and with empty values removed, and converted. Aggregates count every
   failure with its first rows; pure functions turn the counts into checks and a decision.
2. **Save.** An approved design becomes the dataset's next version in the same transaction,
   under a row lock, so simultaneous suggestions cannot take the same number. The change from the
   previous version is classified; a design identical to the latest version is not saved again.
3. **Build.** A worker builds a version in one transaction: it records every value that cannot be
   loaded, rejects repeated IDs (the lowest source position keeps each), loads the rest into a new
   table and checks that received = loaded + rejected. The new build becomes current at commit.
4. **Read and join.** Rows and rejected values are paged with keyset cursors. Join checks count
   matches across two builds in one statement.
5. **Activate (bonus).** Readers who do not name a version get the active one; activation builds,
   compares and then moves that pointer in one short transaction.

### Code layout

| Path | Layer | Contents |
|---|---|---|
| `app/api/` | API | Routes, request models, the tenant gate (`middleware.py`), dependencies |
| `app/services/` | Use cases | One module per operation: suggestions, datasets, builds, reading, joins, activation |
| `app/rules/` | Rules | Plain functions with no database or web code: values, design, checks, decision, versions, joins, activation |
| `app/db/` | Database | All SQL. `casts.py` turns the value rules into SQL; `staging.py` is shared by checks and builds; `store.py` holds the registry queries for one tenant |
| `app/worker.py` | Workers | Build threads that claim jobs from PostgreSQL |
| `migrations/` | Schema | Alembic migrations, plain SQL |

### Data model

- `raw_records` belongs to the seed loader and is never changed. The first migration also creates
  it (with the loader's definition, `IF NOT EXISTS`) so `make migrate` works before `make seed`.
- `registry` holds the service's records: `datasets`, `suggestions` (with `check_failures`),
  `schema_versions` (a trigger refuses any update or delete), `builds`, `rejected_values`, `jobs`,
  `activations`.
- `clean` holds one typed table per build, `clean.b_<build id>`, with columns named by meaning.
  No table or column name ever comes from a school's file.

### Safety

- **School groups.** `RequestContextMiddleware` resolves the API key before anything else runs:
  no key or an unknown one gets 401, and a key on another group's path gets the same 404 as any
  missing resource. Routes reach the database only through a `TenantStore` bound to that group.
- **Names from client data.** Column names from files are only ever bound parameters (JSON keys).
  SQL identifiers are our own: build ids, positional aliases and the fixed list of meanings, all
  quoted with `psycopg.sql`.
- **Errors** are `application/problem+json` with a detail saying what to do. Unexpected errors
  return a 500 quoting the request ID; the stack trace goes to the logs only.
- **Logs** are one JSON object per line, each with `request_id` and `tenant`.

## Operations

- **Build jobs** live in `registry.jobs`. Workers claim them with `FOR UPDATE SKIP LOCKED` and hold
  an advisory lock while running; if a worker dies, its job is requeued automatically.
- **Replaced clean tables** are dropped `RETIRED_BUILD_GRACE_SECONDS` after they are replaced.
- **Performance.** Green Valley attendance (250,000 rows) checks in about 3 seconds and builds in
  about 3.5 seconds on a laptop.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `DATABASE_URL is not set` | Export it, or create `.env` from `.env.example` and use `make` |
| `make test` says no service is answering | Start it with `make run` in another terminal |
| `TEST_DATABASE_URL must not be DATABASE_URL` | The database tests empty their database; give them their own |
| Term 1 public tests are skipped | Term 2 is loaded; that is expected (see Tests) |
