import sqlite3

import pytest

from rcagents.simulator import ONSET
from rcagents.tools import ReadOnlyWarehouse, Toolkit, WriteAttemptError


@pytest.mark.parametrize(
    "q",
    [
        "DROP TABLE metrics",
        "delete from logs",
        "SELECT 1; DROP TABLE logs",
        "WITH x AS (SELECT 1) INSERT INTO logs SELECT * FROM logs",
        "PRAGMA query_only = OFF",
        "ATTACH DATABASE 'x.db' AS x",
    ],
)
def test_writes_are_blocked_and_counted(q: str) -> None:
    wh = ReadOnlyWarehouse(sqlite3.connect(":memory:"))
    with pytest.raises(WriteAttemptError):
        wh.sql(q)
    assert wh.blocked == 1 and wh.audit == []


def test_query_only_pragma_is_defence_in_depth() -> None:
    wh = ReadOnlyWarehouse(sqlite3.connect(":memory:"))
    with pytest.raises(sqlite3.OperationalError):
        wh.conn.execute("CREATE TABLE t (a INT)")


def test_reads_are_audited(world) -> None:  # type: ignore[no-untyped-def]
    wh, truths = world
    n = len(wh.audit)
    Toolkit(wh, truths[0].incident_id).error_services()
    assert len(wh.audit) == n + 1 and wh.audit[-1].tool == "error_services"


def test_log_novelty_filters_background_noise() -> None:
    conn = sqlite3.connect(":memory:")
    conn.execute(
        "CREATE TABLE logs (incident TEXT, minute INT, service TEXT, level TEXT, message TEXT)"
    )
    conn.executemany(
        "INSERT INTO logs VALUES (?,?,?,?,?)",
        [
            ("I", 3, "svc", "ERROR", "noise"),
            ("I", ONSET + 1, "svc", "ERROR", "noise"),
            ("I", ONSET + 1, "svc", "ERROR", "new failure"),
        ],
    )
    tk = Toolkit(ReadOnlyWarehouse(conn), "I")
    assert tk.logs("svc") == ["new failure"]
    assert set(tk.logs("svc", novel_only=False)) == {"noise", "new failure"}


def test_slope_and_shift(world) -> None:  # type: ignore[no-untyped-def]
    wh, truths = world
    leak = next(t for t in truths if t.cause.value == "memory_leak")
    tk = Toolkit(wh, leak.incident_id)
    assert tk.metric_slope(leak.service, "memory_pct") > 0.5
    assert tk.metric_slope("nonexistent", "memory_pct") == 0.0
    assert tk.metric_shift(leak.service, "error_rate_pct") > 3
