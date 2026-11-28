from rcagents.graph import build_rca_graph, investigate
from rcagents.hypotheses import Hypothesis, candidate_causes, verify
from rcagents.simulator import Cause
from rcagents.tools import Toolkit
from tests.stubs import ScriptedChatModel


def test_verified_agents_find_most_root_causes(world) -> None:  # type: ignore[no-untyped-def]
    wh, truths = world
    hits = 0
    for t in truths:
        s = investigate(Toolkit(wh, t.incident_id))
        hits += s["root_service"] == t.service and s["root_cause"] == t.cause.value
        if s["verified"]:
            assert "✔" in s["report"]
        else:
            assert s["escalate"] and "escalate" in s["report"].lower()
    assert hits / len(truths) >= 0.85


def test_without_verification_no_escalation(world) -> None:  # type: ignore[no-untyped-def]
    wh, truths = world
    s = investigate(Toolkit(wh, truths[0].incident_id), verify_hypotheses=False)
    assert s["escalate"] is False and s["root_service"]


def test_narrator_llm_writes_report_but_not_decision(world) -> None:  # type: ignore[no-untyped-def]
    wh, truths = world
    llm = ScriptedChatModel(responses=["Blameless RCA text"])
    s = build_rca_graph(Toolkit(wh, truths[0].incident_id), narrator=llm).invoke(
        {"incident": truths[0].incident_id}
    )
    assert s["report"] == "Blameless RCA text"
    assert s["root_service"] == truths[0].service


def test_widen_runs_when_nothing_verifies(world) -> None:  # type: ignore[no-untyped-def]
    wh, truths = world
    s = investigate(Toolkit(wh, truths[0].incident_id), max_candidates=0)
    assert s["widened"] is True and s["ranked"]


def test_no_anomaly_returns_empty_report(world) -> None:  # type: ignore[no-untyped-def]
    wh, _ = world
    s = investigate(Toolkit(wh, "INC-does-not-exist"))
    assert s["root_service"] is None and s["escalate"] is True


def test_priors_and_playbooks(world) -> None:  # type: ignore[no-untyped-def]
    wh, truths = world
    assert candidate_causes("postgres-main")[0][0] is Cause.DB_SATURATION
    assert candidate_causes("payments-provider")[0][0] is Cause.DEPENDENCY_OUTAGE
    t = truths[0]
    h = verify(Toolkit(wh, t.incident_id), Hypothesis(t.service, t.cause, 0.5))
    assert h.checks_total >= 1 and 0 <= h.score <= 1
