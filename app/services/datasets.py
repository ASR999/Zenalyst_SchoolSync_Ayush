"""Finding a dataset and its versions, the way every dataset endpoint does it."""
from __future__ import annotations

from app.db.store import Dataset, TenantStore, VersionRecord
from app.errors import conflict, not_found

MAX_VERSION = 2**31 - 1  # versions are PostgreSQL integers


def find_dataset(store: TenantStore, name: str) -> Dataset | None:
    """The dataset's registry entry, or None if no version was ever saved.

    404 if the school group has no raw rows for it: by the contract, a dataset exists when it has
    at least one raw row.
    """
    if "\x00" in name or not store.has_raw_rows(name):  # no dataset name can hold NUL
        raise not_found(f"There are no raw rows for dataset {name!r}.")
    return store.find_dataset(name)


def find_version(store: TenantStore, name: str, number: int) -> tuple[Dataset, VersionRecord]:
    dataset = find_dataset(store, name)
    version = store.get_version(dataset, number) if dataset and 1 <= number <= MAX_VERSION else None
    if dataset is None or version is None:
        raise not_found(f"Dataset {name!r} has no version {number}.")
    return dataset, version


def list_versions(store: TenantStore, name: str) -> dict:
    dataset = find_dataset(store, name)
    versions = store.list_versions(dataset) if dataset else []
    return {"dataset": name, "versions": [v.summary() for v in versions]}


def version_detail(store: TenantStore, name: str, number: int) -> dict:
    _, version = find_version(store, name, number)
    return {
        "dataset": name,
        "version": version.number,
        "change_type": version.change_type,
        "columns": [c.to_dict() for c in version.design],
        "created_at": version.created_at,
    }


def version_to_read(store: TenantStore, name: str, number: int | None) -> VersionRecord:
    """The version asked for; or else the active version, if one was activated; or else the highest
    version with a completed build. 409 if there is none."""
    if number is not None:
        return find_version(store, name, number)[1]
    dataset = find_dataset(store, name)
    version = (store.active_version(dataset) or store.latest_built_version(dataset)) if dataset else None
    if version is None:
        raise conflict("not_built", "Not built",
                       f"Dataset {name!r} has no built version yet. Start one with POST "
                       f"/datasets/{name}/builds and wait for its job to succeed.")
    return version


def completed_build(store: TenantStore, name: str, version: VersionRecord) -> int:
    build_id = store.current_build(version)
    if build_id is None:
        raise conflict("not_built", "Not built",
                       f"Version {version.number} of {name!r} has not been built yet. Start a build with POST "
                       f"/datasets/{name}/builds and wait for its job to succeed.")
    return build_id


def readable_build(store: TenantStore, name: str, number: int | None) -> tuple[VersionRecord, int]:
    """The version to read and its completed build."""
    version = version_to_read(store, name, number)
    return version, completed_build(store, name, version)
