"""Expose the read-only toolkit over MCP so any MCP client (or another agent) can
investigate incidents with the same guarantees the built-in agents have."""

from __future__ import annotations

import sqlite3
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from rcagents.graph import investigate
from rcagents.tools import ReadOnlyWarehouse, Toolkit, WriteAttemptError

RO = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)


def build_server(conn: sqlite3.Connection) -> MCPServer:
    wh = ReadOnlyWarehouse(conn)
    mcp = MCPServer(
        "incident-rca",
        version="0.1.0",
        instructions="Read-only incident telemetry. All tools are side-effect free.",
    )

    @mcp.tool(annotations=RO)
    def error_services(incident: str) -> list[dict[str, Any]]:
        """Services whose error rate rose after incident onset, largest shift first."""
        return [
            {"service": s, "shift": round(d, 2)} for s, d in Toolkit(wh, incident).error_services()
        ]

    @mcp.tool(annotations=RO)
    def recent_changes(incident: str, service: str | None = None) -> list[dict[str, Any]]:
        """Deploys and config changes in the 15 minutes before onset."""
        return [
            {"minute": m, "service": s, "kind": k, "ref": r}
            for m, s, k, r in Toolkit(wh, incident).changes(service)
        ]

    @mcp.tool(annotations=RO)
    def error_logs(incident: str, service: str) -> list[str]:
        """Distinct ERROR log messages for a service around onset."""
        return Toolkit(wh, incident).logs(service)

    @mcp.tool(annotations=RO)
    def run_sql(query: str) -> dict[str, Any]:
        """Ad-hoc SELECT against the telemetry warehouse. Writes are rejected."""
        try:
            rows = wh.sql(query, tool="run_sql")
        except WriteAttemptError as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "rows": [list(r) for r in rows[:200]]}

    @mcp.tool(annotations=RO)
    def investigate_incident(incident: str) -> dict[str, Any]:
        """Run the full multi-agent investigation and return the verified RCA."""
        s = investigate(Toolkit(wh, incident))
        return {
            "service": s.get("root_service"),
            "cause": s.get("root_cause"),
            "confidence": s.get("confidence"),
            "report": s.get("report"),
        }

    return mcp


def main() -> None:
    """Serve a simulated incident warehouse over stdio (demo / integration testing)."""
    import argparse

    from rcagents.simulator import simulate

    ap = argparse.ArgumentParser(description="incident-rca MCP server")
    ap.add_argument("--db", help="SQLite telemetry warehouse (omit to simulate 20 incidents)")
    args = ap.parse_args()
    if args.db:
        conn = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True, check_same_thread=False)
    else:
        conn = sqlite3.connect(":memory:", check_same_thread=False)
        simulate(conn, 20)
    build_server(conn).run("stdio")
