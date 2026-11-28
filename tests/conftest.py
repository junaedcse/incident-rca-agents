from __future__ import annotations

import sqlite3

import pytest

from rcagents.simulator import GroundTruth, simulate
from rcagents.tools import ReadOnlyWarehouse


@pytest.fixture(scope="session")
def world() -> tuple[ReadOnlyWarehouse, list[GroundTruth]]:
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    truths = simulate(conn, n=18, seed=3)
    return ReadOnlyWarehouse(conn), truths


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"
