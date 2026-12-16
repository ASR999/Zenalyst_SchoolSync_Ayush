"""Switching the version readers see, without downtime (the bonus).

Readers who do not ask for a version get the dataset's active version. Activating a new one builds
it first if needed (on its own connection, while readers still see the old one), checks it against
the active version, then moves the pointer in one short transaction. Each read resolves the pointer
once and reads one complete build, so no answer mixes versions.
"""
from __future__ import annotations

import logging
from typing import Any, Protocol

from app.db.activation import compare_builds
from app.db.builds import BuildResult
from app.db.store import TenantStore
from app.errors import conflict
from app.rules.activation import refusals
from app.rules.design import Design
from app.services.datasets import completed_build, find_version

log = logging.getLogger(__name__)


class Builder(Protocol):
    def build_now(self, *, tenant: str, dataset: str, version_id: int, design: Design) -> BuildResult: ...


def activate(store: TenantStore, builder: Builder, name: str, number: int) -> dict[str, Any]:
    dataset, version = find_version(store, name, number)
    active = store.active_version(dataset)
    if active is not None and active.id == version.id:
        return {"dataset": name, "active_version": number}  # already active: nothing to do

    build_id = store.current_build(version)
    if build_id is None or store.build_is_stale(dataset, build_id):
        # Over the full history as it is now. Readers keep seeing the active version meanwhile.
        build_id = builder.build_now(tenant=store.tenant, dataset=name, version_id=version.id,
                                     design=version.design).build_id

    if active is not None:
        facts = compare_builds(store.conn, completed_build(store, name, active), active.design, build_id,
                               version.design)
        reasons = refusals(facts)
        if reasons:
            raise conflict("activation_refused", "Activation refused",
                           f"Version {number} cannot replace version {active.number}: {'; '.join(reasons)}. "
                           "Readers still see the active version.", reasons=reasons)

    store.lock_dataset(dataset)
    now_active = store.active_version(dataset)
    if (now_active.id if now_active else None) != (active.id if active else None) or \
            store.current_build(version) != build_id:
        raise conflict("changed_meanwhile", "Changed meanwhile",
                       f"The active version or version {number}'s build changed while it was being checked. "
                       "Activate it again.")
    store.switch_active(dataset, version, active, "activate")
    log.info("version activated", extra={"dataset": name, "version": number,
                                         "previous": active.number if active else None})
    return {"dataset": name, "active_version": number}


def rollback(store: TenantStore, name: str, number: int) -> dict[str, Any]:
    dataset, version = find_version(store, name, number)
    store.lock_dataset(dataset)
    active = store.active_version(dataset)
    if active is None or active.id != version.id:
        current = f"version {active.number} is" if active else "no version is"
        raise conflict("not_active", "Not the active version",
                       f"Only the active version can be rolled back, and {current} active, not version {number}.")
    previous_id = store.previously_active(dataset, version)
    previous = store.version_by_id(dataset, previous_id) if previous_id is not None else None
    if previous is None:
        raise conflict("nothing_to_roll_back_to", "Nothing to roll back to",
                       f"Version {number} was the first version activated, so there is no earlier one to return to.")
    completed_build(store, name, previous)  # it was active, so it was built; refuse if it no longer is
    store.switch_active(dataset, previous, version, "rollback")
    log.info("version rolled back", extra={"dataset": name, "from": number, "to": previous.number})
    return {"dataset": name, "active_version": previous.number}
