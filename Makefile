# SchoolSync: on a machine with only Python 3.11+ and PostgreSQL 16,
#   make setup migrate seed run   starts the service, and   make test   runs all the tests.
# Settings come from the environment (see .env.example). A .env file, if present, fills in
# anything the environment does not already set.

.PHONY: setup migrate seed seed-term2 run test test-unit test-db test-public lint

ifeq ($(OS),Windows_NT)
PYTHON ?= python
PY := .venv/Scripts/python
else
PYTHON ?= python3
PY := .venv/bin/python
endif

# The environment wins over .env: remember what it set before reading the file.
ENV_DATABASE_URL := $(DATABASE_URL)
ENV_TEST_DATABASE_URL := $(TEST_DATABASE_URL)
ENV_BASE_URL := $(BASE_URL)
-include .env
DATABASE_URL := $(or $(ENV_DATABASE_URL),$(DATABASE_URL))
TEST_DATABASE_URL := $(or $(ENV_TEST_DATABASE_URL),$(TEST_DATABASE_URL))
BASE_URL := $(or $(ENV_BASE_URL),$(BASE_URL),http://localhost:8000)
export DATABASE_URL TEST_DATABASE_URL BASE_URL

setup:    ## create a virtual environment and install dependencies
	$(PYTHON) -m venv .venv
	$(PY) -m pip install --quiet --upgrade pip
	$(PY) -m pip install --quiet -r requirements-dev.txt

migrate:  ## create every table the service needs, on an empty database
	$(PY) -m alembic upgrade head

seed:     ## load the term 1 raw rows
	$(PY) seed/load_seed.py

seed-term2: ## load the term 2 raw rows
	$(PY) seed/load_seed.py --term 2

run:      ## start the API on http://localhost:8000
	$(PY) -m app

test: test-unit test-db test-public ## unit and database tests, then tests/public against the running service

test-unit:
	$(PY) -m pytest tests/unit

test-db:  ## needs TEST_DATABASE_URL
	$(PY) -m pytest tests/db

test-public: ## needs the service running (make run) on BASE_URL, using DATABASE_URL
	$(PY) scripts/wait_for_service.py
	$(PY) -m pytest tests/public

lint:
	$(PY) -m ruff check .
