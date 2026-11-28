"""Read-only investigation tools (the "MCP surface" the agents are allowed to use).

All access goes through ``ReadOnlyWarehouse``: a SQLite connection opened with
``PRAGMA query_only`` *and* a statement guard, so a misbehaving agent cannot mutate
production data even if the database grants write access. Every call is logged for audit.
"""

from __future__ import annotations

import re
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from rcagents.simulator import ONSET

_ALLOWED = re.compile(r"^\s*(select|with)\b", re.I)
_FORBIDDEN = re.compile(
    r"\b(insert|update|delete|drop|alter|create|replace|attach|detach|pragma|vacuum)\b", re.I
)


class WriteAttemptError(PermissionError):
    """Raised when a tool call tries to modify data."""


@dataclass
class AuditEntry:
    tool: str
    args: dict[str, Any]
    rows: int
    ms: float


@dataclass
class ReadOnlyWarehouse:
    conn: sqlite3.Connection
    audit: list[AuditEntry] = field(default_factory=list)
    blocked: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def __post_init__(self) -> None:
        self.conn.execute("PRAGMA query_only = ON")

    def sql(
        self, query: str, params: tuple[Any, ...] = (), tool: str = "sql"
    ) -> list[tuple[Any, ...]]:
        if (
            ";" in query.strip().rstrip(";")
            or not _ALLOWED.match(query)
            or _FORBIDDEN.search(query)
        ):
            self.blocked += 1
            raise WriteAttemptError(f"blocked non read-only statement: {query[:60]!r}")
        t0 = time.perf_counter()
        with self._lock:  # MCP runs sync tools on worker threads; serialise connection use
            rows = self.conn.execute(query, params).fetchall()
        self.audit.append(
            AuditEntry(
                tool,
                {"query": query[:120], "params": params},
                len(rows),
                (time.perf_counter() - t0) * 1000,
            )
        )
        return rows


class Toolkit:
    """Typed, purpose-built queries. Agents call these rather than free-form SQL."""

    def __init__(self, wh: ReadOnlyWarehouse, incident: str) -> None:
        self.wh = wh
        self.incident = incident

    def metric_shift(self, service: str, name: str) -> float:
        """Mean after onset minus mean before onset."""
        rows = self.wh.sql(
            "SELECT AVG(CASE WHEN minute >= ? THEN value END) - "
            "AVG(CASE WHEN minute < ? THEN value END) FROM metrics "
            "WHERE incident = ? AND service = ? AND name = ?",
            (ONSET, ONSET, self.incident, service, name),
            tool="metric_shift",
        )
        return float(rows[0][0] or 0.0)

    def metric_slope(self, service: str, name: str, start: int = 0) -> float:
        """Least-squares slope (units per minute) from ``start``."""
        rows = self.wh.sql(
            "SELECT minute, value FROM metrics WHERE incident = ? AND service = ? AND name = ? "
            "AND minute >= ? ORDER BY minute",
            (self.incident, service, name, start),
            tool="metric_slope",
        )
        n = len(rows)
        if n < 2:
            return 0.0
        mx = sum(r[0] for r in rows) / n
        my = sum(r[1] for r in rows) / n
        num = sum((r[0] - mx) * (r[1] - my) for r in rows)
        den = sum((r[0] - mx) ** 2 for r in rows) or 1.0
        return float(num / den)

    def error_services(self, min_shift: float = 3.0) -> list[tuple[str, float]]:
        rows = self.wh.sql(
            "SELECT service, AVG(CASE WHEN minute >= ? THEN value END) - "
            "AVG(CASE WHEN minute < ? THEN value END) AS d FROM metrics "
            "WHERE incident = ? AND name = 'error_rate_pct' GROUP BY service HAVING d > ? "
            "ORDER BY d DESC",
            (ONSET, ONSET, self.incident, min_shift),
            tool="error_services",
        )
        return [(str(r[0]), float(r[1])) for r in rows]

    def latency_services(self, ratio: float = 1.8) -> list[str]:
        rows = self.wh.sql(
            "SELECT service, MAX(value) / AVG(value) AS r FROM metrics WHERE incident = ? AND "
            "name = 'p95_latency_ms' GROUP BY service HAVING r > ? ORDER BY r DESC",
            (self.incident, ratio),
            tool="latency_services",
        )
        return [str(r[0]) for r in rows]

    def logs(self, service: str, level: str = "ERROR", novel_only: bool = True) -> list[str]:
        """Distinct messages near onset. With ``novel_only`` (default), messages already seen
        before the incident window are excluded - background noise is not evidence."""
        rows = self.wh.sql(
            "SELECT message, MIN(minute) FROM logs WHERE incident = ? AND service = ? "
            "AND level = ? GROUP BY message HAVING MAX(minute) >= ?",
            (self.incident, service, level, ONSET - 5),
            tool="logs",
        )
        return [str(m) for m, first in rows if not novel_only or int(first) >= ONSET - 5]

    def changes(
        self, service: str | None = None, before: int = 15
    ) -> list[tuple[int, str, str, str]]:
        q = (
            "SELECT minute, service, kind, ref FROM changes WHERE incident = ? "
            "AND minute BETWEEN ? AND ?"
        )
        args: tuple[Any, ...] = (self.incident, ONSET - before, ONSET)
        if service:
            q += " AND service = ?"
            args += (service,)
        rows = self.wh.sql(q + " ORDER BY minute DESC", args, tool="changes")
        return [(int(r[0]), str(r[1]), str(r[2]), str(r[3])) for r in rows]
