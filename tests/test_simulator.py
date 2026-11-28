import sqlite3

from rcagents.simulator import simulate


def test_deterministic_and_truth_not_leaked() -> None:
    a, b = sqlite3.connect(":memory:"), sqlite3.connect(":memory:")
    assert simulate(a, 6, seed=1) == simulate(b, 6, seed=1)
    tables = {r[0] for r in a.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert tables == {"metrics", "logs", "changes"}
    cols = {r[1] for r in a.execute("PRAGMA table_info(changes)")}
    assert "cause" not in cols
