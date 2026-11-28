"""Service dependency graph used by the simulator and by the triage agent."""

from __future__ import annotations

import networkx as nx

# caller -> callee
EDGES: list[tuple[str, str]] = [
    ("edge-proxy", "api-gateway"),
    ("api-gateway", "checkout"),
    ("api-gateway", "search"),
    ("api-gateway", "profile"),
    ("checkout", "payments"),
    ("checkout", "inventory"),
    ("checkout", "pricing"),
    ("search", "search-index"),
    ("search", "pricing"),
    ("profile", "user-db"),
    ("payments", "payments-provider"),
    ("payments", "postgres-main"),
    ("inventory", "postgres-main"),
    ("pricing", "redis-cache"),
    ("inventory", "kafka"),
]
DATASTORES = frozenset({"postgres-main", "redis-cache", "user-db", "search-index", "kafka"})
EXTERNAL = frozenset({"payments-provider"})


def build_graph() -> nx.DiGraph:
    g = nx.DiGraph()
    g.add_edges_from(EDGES)
    return g


def upstream(g: nx.DiGraph, service: str) -> set[str]:
    """Every service whose requests transitively reach ``service`` (blast radius)."""
    return set(nx.ancestors(g, service))


def depth(g: nx.DiGraph, service: str) -> int:
    return int(nx.shortest_path_length(g, "edge-proxy", service))
