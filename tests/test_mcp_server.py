import sqlite3

import pytest
from mcp.client.client import Client

from rcagents.mcp_server import build_server
from rcagents.simulator import simulate

pytestmark = pytest.mark.anyio


async def test_mcp_tools_are_read_only_and_work() -> None:
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    truth = simulate(conn, 3, seed=5)[0]
    async with Client(build_server(conn)) as c:
        tools = (await c.list_tools()).tools
        assert all(t.annotations and t.annotations.read_only_hint for t in tools)
        errs = await c.call_tool("error_services", {"incident": truth.incident_id})
        assert errs.structured_content["result"]
        logs = await c.call_tool(
            "error_logs", {"incident": truth.incident_id, "service": truth.service}
        )
        assert isinstance(logs.structured_content["result"], list)
        ch = await c.call_tool("recent_changes", {"incident": truth.incident_id})
        assert isinstance(ch.structured_content["result"], list)
        rca = await c.call_tool("investigate_incident", {"incident": truth.incident_id})
        assert rca.structured_content["service"] == truth.service
        bad = await c.call_tool("run_sql", {"query": "DROP TABLE metrics"})
        assert bad.structured_content["ok"] is False
        ok = await c.call_tool("run_sql", {"query": "SELECT COUNT(*) FROM metrics"})
        assert ok.structured_content["rows"][0][0] > 0
