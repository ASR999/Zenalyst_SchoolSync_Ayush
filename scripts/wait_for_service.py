"""Exit 0 once the service answers on BASE_URL, or explain how to start it.

Used by `make test` before the public tests, which call the running service over HTTP.
"""
from __future__ import annotations

import os
import sys
import time

import httpx

BASE_URL = os.environ.get("BASE_URL", "http://localhost:8000").rstrip("/")
WAIT_SECONDS = 10


def main() -> int:
    deadline = time.monotonic() + WAIT_SECONDS
    while True:
        try:
            if httpx.get(f"{BASE_URL}/healthz", timeout=2).status_code == 200:
                return 0
        except httpx.HTTPError:
            pass
        if time.monotonic() > deadline:
            print(
                f"No SchoolSync service is answering on {BASE_URL}.\n"
                "Start it in another terminal with `make run`, then run the tests again.",
                file=sys.stderr,
            )
            return 1
        time.sleep(0.5)


if __name__ == "__main__":
    sys.exit(main())
