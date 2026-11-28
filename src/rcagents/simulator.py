"""Seeded incident simulator producing telemetry in a SQL warehouse.

Each incident injects one root cause, propagates symptoms to upstream callers, and adds
realistic noise: unrelated deploys, a red-herring latency blip on a healthy service, and
background error rates. Ground truth is returned separately and never written to the
warehouse, so agents cannot read the answer.
"""

from __future__ import annotations

import random
import sqlite3
from dataclasses import dataclass
from enum import StrEnum

from rcagents.topology import DATASTORES, EXTERNAL, build_graph, upstream

WINDOW = 60  # minutes of telemetry per incident
ONSET = 40  # minute at which the fault begins


class Cause(StrEnum):
    BAD_DEPLOY = "bad_deploy"
    CONFIG_CHANGE = "config_change"
    DB_SATURATION = "db_saturation"
    DEPENDENCY_OUTAGE = "dependency_outage"
    CERT_EXPIRY = "cert_expiry"
    MEMORY_LEAK = "memory_leak"


@dataclass(frozen=True, slots=True)
class GroundTruth:
    incident_id: str
    service: str
    cause: Cause


SCHEMA = """
CREATE TABLE metrics (incident TEXT, minute INT, service TEXT, name TEXT, value REAL);
CREATE TABLE logs    (incident TEXT, minute INT, service TEXT, level TEXT, message TEXT);
CREATE TABLE changes (incident TEXT, minute INT, service TEXT, kind TEXT, ref TEXT, author TEXT);
CREATE INDEX ix_m ON metrics(incident, service, name);
CREATE INDEX ix_l ON logs(incident, service);
CREATE INDEX ix_c ON changes(incident, service);
"""

AUTHORS = ["ana", "bo", "chidi", "dana", "eli", "femi"]


def _eligible(cause: Cause) -> list[str]:
    g = build_graph()
    apps = [n for n in g.nodes if n not in DATASTORES | EXTERNAL and n != "edge-proxy"]
    if cause is Cause.DB_SATURATION:
        return sorted(DATASTORES - {"kafka", "search-index"})
    if cause is Cause.DEPENDENCY_OUTAGE:
        return sorted(EXTERNAL | {"search-index", "kafka"})
    return sorted(apps)


def simulate(conn: sqlite3.Connection, n: int = 60, seed: int = 11) -> list[GroundTruth]:
    rng = random.Random(seed)
    g = build_graph()
    conn.executescript(SCHEMA)
    truths: list[GroundTruth] = []
    causes = list(Cause)
    for k in range(n):
        iid = f"INC-{1000 + k}"
        cause = causes[k % len(causes)]
        root = rng.choice(_eligible(cause))
        affected = upstream(g, root) | {root}
        truths.append(GroundTruth(iid, root, cause))
        red_herring = rng.choice(sorted(set(g.nodes) - affected))
        retry_storm = rng.random() < 0.3  # callers retry, amplifying their own error rate
        silent_root = cause is Cause.DB_SATURATION  # datastores rarely emit app errors
        log_gap = rng.random() < 0.15  # log pipeline dropped the root's logs
        m, lg, ch = [], [], []
        for svc in g.nodes:
            for t in range(WINDOW):
                err = max(0.0, rng.gauss(0.4, 0.15))
                lat = max(5.0, rng.gauss(80, 8))
                mem = 40 + rng.gauss(0, 2)
                cpu = 35 + rng.gauss(0, 4)
                if t >= ONSET and svc in affected:
                    if svc == root:
                        err += (2.0 if silent_root else 12.0) + rng.uniform(0, 3)
                    else:
                        err += (16.0 if retry_storm else 4.2) + rng.uniform(0, 4)
                    lat *= 1.8 if svc == root else 1.4
                if svc == red_herring and ONSET - 5 <= t < ONSET + 8:
                    lat *= 2.5  # unrelated blip that a naive triage will chase
                if svc == root and cause is Cause.MEMORY_LEAK:
                    mem = 40 + max(0, t - ONSET + 25) * 2.2
                if svc == root and cause is Cause.DB_SATURATION and t >= ONSET:
                    cpu = 96 + rng.uniform(0, 3)
                m += [
                    (iid, t, svc, "error_rate_pct", round(err, 3)),
                    (iid, t, svc, "p95_latency_ms", round(lat, 1)),
                    (iid, t, svc, "memory_pct", round(mem, 1)),
                    (iid, t, svc, "cpu_pct", round(cpu, 1)),
                ]
        # symptom logs on the root
        sig = {
            Cause.BAD_DEPLOY: ("ERROR", "NullPointerException in OrderMapper.map (v{v})"),
            Cause.CONFIG_CHANGE: ("ERROR", "invalid value for feature flag 'pricing.mode'"),
            Cause.DB_SATURATION: ("WARN", "connection pool exhausted (max=200)"),
            Cause.DEPENDENCY_OUTAGE: ("ERROR", "upstream timeout after 3000ms"),
            Cause.CERT_EXPIRY: ("ERROR", "x509: certificate has expired or is not yet valid"),
            Cause.MEMORY_LEAK: ("ERROR", "container OOMKilled, restarting"),
        }[cause]
        version = f"2.{rng.randint(10, 60)}.{rng.randint(0, 9)}"
        for t in range(ONSET, WINDOW, 3):
            if not log_gap:
                lg.append((iid, t, root, sig[0], sig[1].format(v=version)))
            for caller in g.predecessors(root):
                lg.append((iid, t, caller, "ERROR", f"call to {root} failed: 503"))
        background = [
            "slow request > 1s",
            "IllegalStateException in cache warmup (retried)",
            "read timeout talking to metrics sidecar",
            "certificate rotation scheduled",
        ]
        for t in range(0, WINDOW, 4):  # background noise everywhere, including before onset
            noisy = rng.choice(sorted(set(g.nodes) - {root}))
            lg.append((iid, t, noisy, rng.choice(["WARN", "ERROR"]), rng.choice(background)))
        if cause is Cause.BAD_DEPLOY:
            ch.append(
                (iid, ONSET - rng.randint(2, 8), root, "deploy", version, rng.choice(AUTHORS))
            )
        if cause is Cause.CONFIG_CHANGE:
            ch.append(
                (iid, ONSET - rng.randint(1, 6), root, "config", "flags.yaml", rng.choice(AUTHORS))
            )
        if rng.random() < 0.6:  # a healthy service happened to deploy just before onset
            coincident = rng.choice(sorted(set(g.nodes) - affected))
            ch.append(
                (
                    iid,
                    ONSET - rng.randint(1, 6),
                    coincident,
                    "deploy",
                    f"3.{rng.randint(0, 99)}.0",
                    rng.choice(AUTHORS),
                )
            )
        for _ in range(rng.randint(0, 2)):  # unrelated changes earlier in the window
            other = rng.choice(sorted(set(g.nodes) - {root}))
            ch.append(
                (
                    iid,
                    rng.randint(ONSET - 14, ONSET - 3),
                    other,
                    "deploy",
                    f"1.{rng.randint(0, 99)}.0",
                    rng.choice(AUTHORS),
                )
            )
        conn.executemany("INSERT INTO metrics VALUES (?,?,?,?,?)", m)
        conn.executemany("INSERT INTO logs VALUES (?,?,?,?,?)", lg)
        conn.executemany("INSERT INTO changes VALUES (?,?,?,?,?,?)", ch)
    conn.commit()
    return truths
