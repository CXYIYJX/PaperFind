from __future__ import annotations

import os

import pytest

# Keep offline unit tests fast; production default remains 3.0 seconds.
os.environ.setdefault("ARXIV_MIN_INTERVAL_SECONDS", "0.01")


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"