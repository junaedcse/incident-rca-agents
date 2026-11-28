"""Hypothesis generation and evidence-based verification.

Each root-cause type has a *verification playbook*: concrete read-only checks that must
pass before the hypothesis is accepted. This is the guard against the classic LLM RCA
failure mode - a fluent but unverified story.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field

from rcagents.simulator import Cause
from rcagents.tools import Toolkit
from rcagents.topology import DATASTORES, EXTERNAL


@dataclass
class Hypothesis:
    service: str
    cause: Cause
    prior: float
    evidence: list[str] = field(default_factory=list)
    checks_passed: int = 0
    checks_total: int = 0

    @property
    def verified(self) -> bool:
        return self.checks_total > 0 and self.checks_passed == self.checks_total

    @property
    def score(self) -> float:
        support = self.checks_passed / self.checks_total if self.checks_total else 0.0
        return 0.3 * self.prior + 0.7 * support


def candidate_causes(service: str) -> list[tuple[Cause, float]]:
    """Plausible causes for a service, with priors from incident history."""
    if service in DATASTORES:
        return [(Cause.DB_SATURATION, 0.5), (Cause.DEPENDENCY_OUTAGE, 0.3)]
    if service in EXTERNAL:
        return [(Cause.DEPENDENCY_OUTAGE, 0.8), (Cause.CERT_EXPIRY, 0.2)]
    return [
        (Cause.BAD_DEPLOY, 0.45),
        (Cause.CONFIG_CHANGE, 0.2),
        (Cause.MEMORY_LEAK, 0.15),
        (Cause.CERT_EXPIRY, 0.1),
        (Cause.DEPENDENCY_OUTAGE, 0.1),
    ]


Check = Callable[[Toolkit, str], tuple[bool, str]]


def _logs_match(pattern: str, level: str = "ERROR") -> Check:
    rx = re.compile(pattern, re.I)

    def check(tk: Toolkit, svc: str) -> tuple[bool, str]:
        hits = [m for m in tk.logs(svc, level) if rx.search(m)]
        return bool(hits), f"{level} logs on {svc}: {hits[0]!r}" if hits else f"no /{pattern}/ logs"

    return check


def _change(kind: str) -> Check:
    def check(tk: Toolkit, svc: str) -> tuple[bool, str]:
        rows = [c for c in tk.changes(svc) if c[2] == kind]
        return bool(rows), (
            f"{kind} {rows[0][3]} on {svc} at t={rows[0][0]}"
            if rows
            else f"no {kind} on {svc} in window"
        )

    return check


def _metric(name: str, threshold: float, slope: bool = False) -> Check:
    def check(tk: Toolkit, svc: str) -> tuple[bool, str]:
        v = tk.metric_slope(svc, name) if slope else tk.metric_shift(svc, name)
        label = "slope" if slope else "shift"
        return v > threshold, f"{name} {label} on {svc} = {v:+.2f}"

    return check


PLAYBOOKS: dict[Cause, list[Check]] = {
    Cause.BAD_DEPLOY: [_change("deploy"), _logs_match(r"exception|panic|traceback")],
    Cause.CONFIG_CHANGE: [_change("config"), _logs_match(r"config|flag|invalid value")],
    Cause.DB_SATURATION: [_metric("cpu_pct", 30.0), _logs_match(r"pool exhausted", "WARN")],
    Cause.DEPENDENCY_OUTAGE: [_logs_match(r"timeout|unavailable|connection refused")],
    Cause.CERT_EXPIRY: [_logs_match(r"x509|certificate (has )?expired")],
    Cause.MEMORY_LEAK: [_metric("memory_pct", 0.5, slope=True), _logs_match(r"oom")],
}


def verify(tk: Toolkit, h: Hypothesis) -> Hypothesis:
    for check in PLAYBOOKS[h.cause]:
        ok, note = check(tk, h.service)
        h.checks_total += 1
        h.checks_passed += ok
        h.evidence.append(("✔ " if ok else "✘ ") + note)
    return h
