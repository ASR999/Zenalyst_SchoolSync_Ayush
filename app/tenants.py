"""Which school group an API key belongs to."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path


class TenantKeys:
    """Maps API keys to school groups. Keys are held only as SHA-256 digests."""

    def __init__(self, keys: dict[str, str]):
        self._by_digest = {self._digest(key): tenant for key, tenant in keys.items()}

    @classmethod
    def from_file(cls, path: Path) -> TenantKeys:
        """The file maps each key to its school group, like seed/tenants.json."""
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in data.items()):
            raise ValueError(f"{path} must be a JSON object mapping API keys to school group names")
        return cls(data)

    def tenant_for(self, key: str | None) -> str | None:
        if not key:
            return None
        return self._by_digest.get(self._digest(key))

    @staticmethod
    def _digest(key: str) -> str:
        return hashlib.sha256(key.encode("utf-8")).hexdigest()
