"""Checking a suggestion, a person's approval, and saving the approved design as a version.

Each operation runs in the request's single transaction: the checks, the decision and the new
version are committed together, or not at all.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import UUID

from app.db.store import Dataset, TenantStore
from app.errors import conflict, invalid, not_found
from app.rules.checks import CheckResult, run_checks
from app.rules.decision import Decision, approval_blockers, decide
from app.rules.design import Design, DesignError, apply_changes, make_design
from app.rules.versions import Change, compare


def submit(store: TenantStore, *, dataset: str, columns: list[dict[str, Any]],
           tenant_id: str | None = None) -> dict[str, Any]:
    """Check an AI suggestion against the dataset's raw rows; save it at once if approved."""
    if tenant_id is not None and tenant_id != store.tenant:
        raise invalid(f"tenant_id {tenant_id!r} does not match this address; "
                      "send the suggestion to its own school group's path.")
    design = _valid_design(lambda: make_design(columns))
    if not store.has_raw_rows(dataset):
        raise not_found(f"There are no raw rows for dataset {dataset!r}. Check the name, "
                        "or load the dataset's file first.")

    registered = store.register_dataset(dataset)
    suggestion_id = store.create_suggestion(registered, columns, design)
    checks = run_checks(design, store.gather_facts(registered, design, record_failures_for=suggestion_id))
    return _settle(store, registered, suggestion_id, design, checks, by_person=False, approved_by=None)


def get(store: TenantStore, suggestion_id: str) -> dict[str, Any]:
    record = store.get_suggestion(_uuid(suggestion_id))
    if record is None:
        raise not_found()
    return record.result


def approve(store: TenantStore, suggestion_id: str, *, changes: list[dict[str, Any]],
            approved_by: str | None) -> dict[str, Any]:
    """A person approves, optionally changing columns. Data checks must then pass."""
    record = store.get_suggestion(_uuid(suggestion_id), for_update=True)
    if record is None:
        raise not_found()
    if record.status == Decision.APPROVED:
        raise conflict("already_approved", "Already approved",
                       f"This suggestion is already saved as version {record.result.get('version')}.")

    design = _valid_design(lambda: apply_changes(record.design, changes))
    checks = run_checks(design, store.gather_facts(record.dataset, design, record_failures_for=record.id))

    blockers = approval_blockers(checks)
    if blockers:
        # Nothing is saved: raising rolls back the transaction, including the re-check's records.
        store.lock_dataset(record.dataset)
        change = compare(_latest_design(store, record.dataset), design)
        result = _result(record.id, record.dataset, decide(checks, change.needs_person), None, change, checks)
        failing = ", ".join(f"{c.check} ({c.column})" if c.column else c.check for c in blockers)
        raise conflict("data_checks_failed", "Data checks still fail",
                       f"These checks must pass before this design can be approved: {failing}. "
                       "Change the columns they name, or fix the data, and approve again.", result=result)
    return _settle(store, record.dataset, record.id, design, checks, by_person=True, approved_by=approved_by)


def _settle(store: TenantStore, dataset: Dataset, suggestion_id: UUID, design: Design,
            checks: list[CheckResult], *, by_person: bool, approved_by: str | None) -> dict[str, Any]:
    """Decide and, if approved, save the version. A person's approval accepts judgement checks and
    changes that need a person; the caller has already refused it if any data check fails."""
    store.lock_dataset(dataset)  # held to commit: one version number per design, in order
    latest = store.latest_version(dataset)
    change = compare(latest.design if latest else None, design)
    decision = Decision.APPROVED if by_person else decide(checks, change.needs_person)

    version = None
    if decision is Decision.APPROVED:
        if change.change_type is None:
            version = latest  # identical to the latest version: nothing new to save
        else:
            version = store.add_version(dataset, design, change.change_type, suggestion_id, approved_by)

    result = _result(suggestion_id, dataset, decision, version.number if version else None, change, checks)
    store.save_suggestion(suggestion_id, status=decision, design=design, result=result,
                          version_id=version.id if version else None, approved_by=approved_by)
    return result


def _result(suggestion_id: UUID, dataset: Dataset, decision: Decision, version: int | None, change: Change,
            checks: list[CheckResult]) -> dict[str, Any]:
    return {
        "suggestion_id": str(suggestion_id),
        "dataset": dataset.name,
        "decision": decision.value,
        "version": version,
        "change_type": change.change_type.value if change.change_type else None,
        "checks": [c.to_dict() for c in checks],
    }


def _latest_design(store: TenantStore, dataset: Dataset) -> Design | None:
    latest = store.latest_version(dataset)
    return latest.design if latest else None


def _valid_design(build: Callable[[], Design]) -> Design:
    try:
        return build()
    except DesignError as e:
        raise invalid(str(e)) from None


def _uuid(value: str) -> UUID:
    try:
        return UUID(value)
    except ValueError:
        raise not_found() from None
