"""Helpers for database and API tests."""
from __future__ import annotations

KEYS = {"green_valley": "gv_live_7f3a9c51e2", "sunrise": "sr_live_2b81d4a6f0"}


class Client:
    """The service for one school group, through the real app, middleware and database."""

    def __init__(self, http, tenant: str):
        self.http = http
        self.tenant = tenant
        self.headers = {"X-Api-Key": KEYS[tenant]}

    def get(self, path: str, **kw):
        return self.http.get(f"/v1/tenants/{self.tenant}{path}", headers=self.headers, **kw)

    def post(self, path: str, json=None, **kw):
        return self.http.post(f"/v1/tenants/{self.tenant}{path}", json=json, headers=self.headers, **kw)

    def suggest(self, dataset: str, columns: list[dict], expect: int = 201) -> dict:
        r = self.post("/suggestions", {"dataset": dataset, "columns": columns})
        assert r.status_code == expect, r.text
        return r.json()

    def approve(self, suggestion_id: str, columns: list[dict] | None = None, expect: int = 200) -> dict:
        r = self.post(f"/suggestions/{suggestion_id}/approve", {"approved_by": "tests", "columns": columns or []})
        assert r.status_code == expect, r.text
        return r.json()


def col(name: str, meaning: str, typ: str = "text", empty: bool = False, pid: bool = False, **extra) -> dict:
    return {"source_name": name, "meaning": meaning, "type": typ, "can_be_empty": empty, "part_of_id": pid,
            "confidence": 0.9, **extra}
