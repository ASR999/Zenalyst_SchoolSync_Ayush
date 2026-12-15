import json

import pytest

from app.config import REPO_ROOT
from app.tenants import TenantKeys


def test_keys_from_the_seed_file():
    keys = TenantKeys.from_file(REPO_ROOT / "seed" / "tenants.json")
    assert keys.tenant_for("gv_live_7f3a9c51e2") == "green_valley"
    assert keys.tenant_for("sr_live_2b81d4a6f0") == "sunrise"


@pytest.mark.parametrize("key", [None, "", "gv_live_7f3a9c51e", "GV_LIVE_7F3A9C51E2"])
def test_unknown_keys_have_no_tenant(key):
    assert TenantKeys({"gv_live_7f3a9c51e2": "green_valley"}).tenant_for(key) is None


def test_malformed_file_is_refused(tmp_path):
    path = tmp_path / "tenants.json"
    path.write_text(json.dumps(["not", "a", "mapping"]))
    with pytest.raises(ValueError, match="mapping API keys"):
        TenantKeys.from_file(path)
