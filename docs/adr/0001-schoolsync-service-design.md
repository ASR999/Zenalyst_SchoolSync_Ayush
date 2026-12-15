# ADR 0001: SchoolSync service design

**Status:** accepted · **Date:** 2026-12-15

## Context

AI suggestions for each school table must be checked against the real rows, saved as versions
that never change, and turned into typed tables dashboards can trust. Wrong data that goes
unflagged is the worst outcome. Constraints: Python, FastAPI, one PostgreSQL 16, no other
services, about 250,000 rows built in under 60 seconds, and table and column names that come from
schools' files.

## Decisions

1. **SQL counts, Python decides.** Each check reads the raw rows once, set-based, into a temporary
   table; aggregates return counts and the first failing rows. The rules (`app/rules`) are plain
   functions over those counts, unit tested without a database.
2. **One definition of a value.** Trimming, empty values and conversion are written once and
   compiled to SQL (`app/db/casts.py`, `staging.py`); checks and builds both use it, so a check can
   never pass a value a build then rejects. Dates are rebuilt as `YYYY-MM-DD` and tested with
   `pg_input_is_valid`, so a bad value never aborts a statement and DateStyle cannot matter.
3. **One table per build, named by our id.** `clean.b_<build id>`, columns named by `meaning` (a
   fixed list). Client column names are only ever bound parameters, so names do no harm by
   construction rather than by escaping. A whole build is one transaction; at commit it becomes
   its version's current build. Replaced tables are dropped after a grace period, so a reader that
   looked one up just before the switch can finish.
4. **Pointers, not table swaps.** "Current build" and "active version" are row values changed in a
   short transaction. Readers resolve the pointer once and read one complete build.
5. **The queue is a table.** Build jobs live in `registry.jobs`, claimed with `FOR UPDATE SKIP
   LOCKED`; a session advisory lock marks a live worker, so abandoned jobs are requeued.
6. **The tenant is decided in one place.** A middleware maps the key to a school group before
   routing or body parsing; routes reach the database only through a store bound to that group.
7. **The database enforces what it can:** a trigger makes versions unchangeable, a constraint makes
   build counts add up, foreign keys carry the tenant.

## Decided against

- **Converting values in Python and COPYing the result.** One implementation of the rules, but a
  row-at-a-time loop: slower and holding the GIL while live reads are being served.
- **Naming clean tables after the tenant and dataset.** Readable, but the names come from clients
  and run into the 63-byte limit; the registry maps ids to names instead.
- **Swapping a view on activation.** It takes an exclusive lock that queues readers; a pointer row
  does not.
- **Row-level security as the tenant guard.** It does not apply to superusers or table owners, so
  it can silently stop protecting anything. Worth adding as a second layer with a restricted role.
- **An ORM.** The work is set-based SQL with dynamic identifiers; plain SQL shows what runs.

## Consequences and production changes

- Checks run inside the request: fine for 250,000 rows (about 3 s), but files ten times bigger
  should be checked by a job like builds. Builds could also be incremental (only new files).
- For 50 school groups: a few thousand clean tables is fine for PostgreSQL; partition
  `raw_records` by group, run workers as their own processes, and cap concurrent builds per group.
- In production the queue would stay in PostgreSQL until volume demands otherwise; API keys would
  come from a secret store rather than a file.
