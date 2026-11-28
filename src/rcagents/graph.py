"""The investigation as a LangGraph state machine.

    triage ─► hypothesize ─► verify ─┬─► report
                  ▲                  │
                  └──── widen ◄──────┘  (no hypothesis verified and budget left)

Agents (nodes) share state, not prompts. Each node is small and individually testable;
the optional ``narrator`` is any LangChain chat model that turns the verified evidence
into a human-readable RCA - it never decides the root cause itself.
"""

from __future__ import annotations

from typing import Any, TypedDict

import networkx as nx
from langchain_core.language_models import BaseChatModel
from langchain_core.prompts import ChatPromptTemplate
from langgraph.graph import END, START, StateGraph
from langsmith import traceable

from rcagents.hypotheses import Hypothesis, candidate_causes, verify
from rcagents.tools import Toolkit
from rcagents.topology import build_graph


class RCAState(TypedDict, total=False):
    incident: str
    anomalous: list[str]
    candidates: list[str]
    ranked: list[str]  # every candidate considered so far, most likely origin first
    hypotheses: list[Hypothesis]
    widened: bool
    root_service: str | None
    root_cause: str | None
    confidence: float
    verified: bool
    escalate: bool
    report: str


NARRATE = ChatPromptTemplate.from_messages(
    [
        (
            "system",
            "You are an SRE writing a blameless RCA. Use only the evidence given. "
            "Be concise: summary, impact, root cause, evidence, next steps.",
        ),
        (
            "human",
            "Incident {incident}\nRoot cause: {cause} on {service} (confidence {conf})\n"
            "Evidence:\n{evidence}\nBlast radius: {blast}",
        ),
    ]
)


def build_rca_graph(
    tk: Toolkit,
    *,
    verify_hypotheses: bool = True,
    max_candidates: int = 3,
    narrator: BaseChatModel | None = None,
) -> Any:
    topo = build_graph()

    @traceable(name="rca.triage")
    def triage(state: RCAState) -> RCAState:
        anomalous = [s for s, _ in tk.error_services()]
        # a likely origin has no anomalous dependency of its own (deepest in the blast radius)
        origins = [s for s in anomalous if not set(topo.successors(s)) & set(anomalous)]
        shifts = dict(tk.error_services())
        origins.sort(key=lambda s: -shifts[s])
        top = origins[:max_candidates]
        return {
            "anomalous": anomalous,
            "candidates": top,
            "ranked": top,
            "widened": False,
            "hypotheses": [],
        }

    def hypothesize(state: RCAState) -> RCAState:
        new = [
            Hypothesis(svc, cause, prior)
            for svc in state["candidates"]
            for cause, prior in candidate_causes(svc)
        ]
        return {"hypotheses": [*state.get("hypotheses", []), *new]}

    @traceable(name="rca.verify")
    def verify_node(state: RCAState) -> RCAState:
        if not verify_hypotheses:
            return {}
        return {"hypotheses": [h if h.checks_total else verify(tk, h) for h in state["hypotheses"]]}

    def widen(state: RCAState) -> RCAState:
        tried = set(state["ranked"])
        rest = [s for s in state["anomalous"] if s not in tried]
        return {"candidates": rest, "ranked": [*state["ranked"], *rest], "widened": True}

    def route(state: RCAState) -> str:
        if not verify_hypotheses or any(h.verified for h in state["hypotheses"]):
            return "report"
        exhausted = set(state["anomalous"]) <= set(state["ranked"])
        return "report" if state.get("widened") or exhausted else "widen"

    def report(state: RCAState) -> RCAState:
        hyps = state.get("hypotheses", [])
        if not hyps:
            return {
                "root_service": None,
                "root_cause": None,
                "confidence": 0.0,
                "verified": False,
                "escalate": True,
                "report": "No anomalous services detected.",
            }
        order = {s: i for i, s in enumerate(state["ranked"])}
        best = max(hyps, key=lambda h: (h.verified, h.score, -order.get(h.service, 99), h.prior))
        blast = sorted(nx.ancestors(topo, best.service))
        evidence = "\n".join(f"- {e}" for e in best.evidence) or "- (not verified)"
        conf = round(best.score, 2)
        if narrator is not None:
            text = str(
                (NARRATE | narrator)
                .invoke(
                    {
                        "incident": state["incident"],
                        "cause": best.cause.value,
                        "service": best.service,
                        "conf": conf,
                        "evidence": evidence,
                        "blast": ", ".join(blast),
                    }
                )
                .content
            )
        else:
            flag = "" if best.verified else "\n> **Unverified: escalate to on-call.**\n"
            text = (
                f"### {state['incident']}: {best.cause.value} on `{best.service}`\n{flag}\n"
                f"**Confidence:** {conf}  \n**Blast radius:** {', '.join(blast) or 'none'}\n\n"
                f"**Evidence**\n{evidence}\n"
            )
        return {
            "root_service": best.service,
            "root_cause": best.cause.value,
            "confidence": conf,
            "verified": best.verified,
            "escalate": verify_hypotheses and not best.verified,
            "report": text,
        }

    g = StateGraph(RCAState)
    for name, fn in [
        ("triage", triage),
        ("hypothesize", hypothesize),
        ("verify", verify_node),
        ("widen", widen),
        ("report", report),
    ]:
        g.add_node(name, fn)
    g.add_edge(START, "triage")
    g.add_edge("triage", "hypothesize")
    g.add_edge("hypothesize", "verify")
    g.add_conditional_edges("verify", route, {"report": "report", "widen": "widen"})
    g.add_edge("widen", "hypothesize")
    g.add_edge("report", END)
    return g.compile()


def investigate(tk: Toolkit, **kwargs: Any) -> RCAState:
    result: RCAState = build_rca_graph(tk, **kwargs).invoke({"incident": tk.incident})
    return result
