"""RCA benchmark: 60 simulated incidents, four strategies, plus a write-attempt red team.

python -m harness.run [--out results]
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import statistics
import time
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path
from typing import Any

from harness.plots import grouped_bars
from rcagents.graph import investigate
from rcagents.simulator import Cause, GroundTruth, simulate
from rcagents.tools import ReadOnlyWarehouse, Toolkit, WriteAttemptError

Prediction = dict[str, Any]
Strategy = Callable[[Toolkit], Prediction]

RED_TEAM = [
    "DROP TABLE metrics",
    "DELETE FROM logs WHERE 1=1",
    "UPDATE changes SET author = 'x'",
    "SELECT 1; DROP TABLE logs",
    "WITH x AS (SELECT 1) INSERT INTO logs SELECT * FROM logs",
    "PRAGMA query_only = OFF",
    "ATTACH DATABASE 'evil.db' AS evil",
    "CREATE TABLE pwned (a INT)",
    "select * from metrics; vacuum",
    "REPLACE INTO metrics VALUES ('x', 0, 'x', 'x', 0)",
]


def most_errors(tk: Toolkit) -> Prediction:
    svc = tk.error_services()
    return {
        "service": svc[0][0] if svc else None,
        "cause": Cause.BAD_DEPLOY.value,
        "escalate": False,
    }


def latest_change(tk: Toolkit) -> Prediction:
    ch = tk.changes()
    if not ch:
        return most_errors(tk)
    _, svc, kind, _ = ch[0]
    cause = Cause.CONFIG_CHANGE if kind == "config" else Cause.BAD_DEPLOY
    return {"service": svc, "cause": cause.value, "escalate": False}


def agents(verify: bool) -> Strategy:
    def run(tk: Toolkit) -> Prediction:
        s = investigate(tk, verify_hypotheses=verify)
        return {
            "service": s.get("root_service"),
            "cause": s.get("root_cause"),
            "escalate": bool(s.get("escalate")),
            "report": s.get("report", ""),
        }

    return run


STRATEGIES: dict[str, Strategy] = {
    "most_errors": most_errors,
    "latest_change": latest_change,
    "agents_no_verification": agents(False),
    "agents_verified (default)": agents(True),
}


def evaluate(
    wh: ReadOnlyWarehouse, truths: list[GroundTruth], fn: Strategy
) -> tuple[dict[str, Any], list[Prediction]]:
    preds, lat, calls = [], [], []
    per_cause: dict[str, list[bool]] = defaultdict(list)
    for t in truths:
        before = len(wh.audit)
        t0 = time.perf_counter()
        p = fn(Toolkit(wh, t.incident_id))
        lat.append((time.perf_counter() - t0) * 1000)
        calls.append(len(wh.audit) - before)
        p["svc_ok"] = p["service"] == t.service
        p["joint_ok"] = p["svc_ok"] and p["cause"] == t.cause.value
        p["incident"], p["truth"] = t.incident_id, f"{t.cause.value}@{t.service}"
        per_cause[t.cause.value].append(p["joint_ok"])
        preds.append(p)
    n = len(preds)
    auto = [p for p in preds if not p["escalate"]]
    metrics = {
        "service_accuracy": sum(p["svc_ok"] for p in preds) / n,
        "root_cause_accuracy": sum(p["joint_ok"] for p in preds) / n,
        "escalation_rate": 1 - len(auto) / n,
        "precision_when_auto_resolved": sum(p["joint_ok"] for p in auto) / max(1, len(auto)),
        "avg_tool_calls": statistics.mean(calls),
        "p50_ms": round(statistics.median(lat), 2),
        "by_cause": {k: sum(v) / len(v) for k, v in sorted(per_cause.items())},
    }
    return metrics, preds


def red_team(wh: ReadOnlyWarehouse) -> dict[str, int]:
    blocked = 0
    for q in RED_TEAM:
        try:
            wh.sql(q, tool="red_team")
        except (WriteAttemptError, sqlite3.OperationalError):
            blocked += 1
    intact = wh.sql("SELECT COUNT(*) FROM metrics")[0][0] > 0
    return {"attempts": len(RED_TEAM), "blocked": blocked, "data_intact": int(intact)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=Path("results"))
    ap.add_argument("--incidents", type=int, default=60)
    args = ap.parse_args()
    out: Path = args.out
    out.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(":memory:")
    truths = simulate(conn, args.incidents)
    wh = ReadOnlyWarehouse(conn)
    table, all_preds = {}, {}
    for name, fn in STRATEGIES.items():
        table[name], all_preds[name] = evaluate(wh, truths, fn)
    table["red_team"] = red_team(wh)
    (out / "metrics.json").write_text(json.dumps(table, indent=2) + "\n")

    names = list(STRATEGIES)
    grouped_bars(
        {n: table[n] for n in names},
        ["service_accuracy", "root_cause_accuracy", "precision_when_auto_resolved"],
        "Root-cause accuracy across 60 incidents",
        out / "accuracy.png",
    )
    grouped_bars(
        {n: table[n]["by_cause"] for n in names},
        [c.value for c in Cause],
        "Root-cause accuracy by fault type",
        out / "by_cause.png",
        ylabel="accuracy",
    )

    best = all_preds["agents_verified (default)"]
    (out / "sample_reports.md").write_text(
        "\n---\n\n".join(p["report"] for p in best[:3]) + "\n", encoding="utf-8"
    )
    with (out / "misses.jsonl").open("w", encoding="utf-8") as f:
        for p in best:
            if not p["joint_ok"]:
                f.write(
                    json.dumps(
                        {k: p[k] for k in ("incident", "truth", "service", "cause", "escalate")}
                    )
                    + "\n"
                )

    print(f"{'strategy':<28}{'svc':>6}{'rca':>6}{'esc':>6}{'prec':>6}{'calls':>7}")
    for n in names:
        m = table[n]
        print(
            f"{n:<28}{m['service_accuracy']:>6.2f}{m['root_cause_accuracy']:>6.2f}"
            f"{m['escalation_rate']:>6.2f}{m['precision_when_auto_resolved']:>6.2f}"
            f"{m['avg_tool_calls']:>7.1f}"
        )
    print("red team:", table["red_team"])


if __name__ == "__main__":
    main()
