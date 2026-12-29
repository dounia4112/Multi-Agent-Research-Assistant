"""Offline tests: the LLM and search clients are replaced with fakes, so no API keys are needed."""
import json

import pytest

import agents.grader as grader_mod
import agents.planner as planner_mod
import agents.synthesizer as synth_mod
import agents.web_searcher as search_mod
import agents.writer as writer_mod
from graph import build_graph, run_pipeline, supervisor_router
from state import initial_state
from fakes import FakeLLM, FakeTavily


@pytest.fixture
def offline(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "test")
    monkeypatch.setenv("DATABASE_URL", "")
    # graph.py loads .env, so make sure a developer's real Langfuse keys never receive test traces
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)
    monkeypatch.setattr(search_mod, "TavilyClient", FakeTavily)

    def install(grades):
        grades = iter(grades)
        monkeypatch.setattr(planner_mod, "ChatGroq", FakeLLM({"Plan": planner_mod.Plan(sub_tasks=["a", "b", "c"])}))
        monkeypatch.setattr(synth_mod, "ChatGroq", FakeLLM({"Facts": synth_mod.Facts(facts=["fact 1", "fact 2"])}))
        monkeypatch.setattr(writer_mod, "ChatGroq", FakeLLM())
        monkeypatch.setattr(grader_mod, "ChatGroq", FakeLLM({"Grade": lambda: next(grades)}))
    return install


# ── Supervisor routing ────────────────────────────────────────────────

def state_with(**overrides):
    return {**initial_state("q"), **overrides}


@pytest.mark.parametrize("overrides, expected", [
    ({}, "planner"),
    ({"sub_tasks": ["a", "b"], "current_task_idx": 1}, "web_searcher"),
    ({"sub_tasks": ["a"], "current_task_idx": 1}, "synthesizer"),
    ({"sub_tasks": ["a"], "current_task_idx": 1, "synthesized_facts": ["f"]}, "writer"),
    ({"sub_tasks": ["a"], "current_task_idx": 1, "synthesized_facts": ["f"], "draft": "d"}, "grader"),
    ({"sub_tasks": ["a"], "current_task_idx": 1, "synthesized_facts": ["f"], "draft": "d",
      "grade": "needs_revision"}, "writer"),
    ({"is_done": True}, "END"),
])
def test_supervisor_router(overrides, expected):
    assert supervisor_router(state_with(**overrides)) == expected


# ── Full graph ────────────────────────────────────────────────────────

def test_pipeline_passes_first_time(offline):
    offline([grader_mod.Grade(grade="pass", score=9)])
    events = list(run_pipeline(build_graph(), "q"))
    agents = [e["agent"] for e, _ in events]
    final = events[-1][1]

    assert agents == ["planner", "web_searcher", "web_searcher", "web_searcher",
                      "synthesizer", "writer", "grader"]
    assert final["grade"] == "pass" and final["revision"] == 1
    assert len(final["search_results"]) == 3
    assert events[-1][0]["next"] == "END"


def test_pipeline_revises_after_rejection(offline):
    offline([grader_mod.Grade(grade="needs_revision", feedback="add analysis", score=4),
             grader_mod.Grade(grade="pass", score=8)])
    events = list(run_pipeline(build_graph(), "q"))
    agents = [e["agent"] for e, _ in events]

    assert agents[-4:] == ["writer", "grader", "writer", "grader"]
    assert events[-1][1]["revision"] == 2


def test_revisions_are_capped(offline):
    offline([grader_mod.Grade(grade="needs_revision", feedback="x", score=3)] * 5)
    final = list(run_pipeline(build_graph(), "q"))[-1][1]

    assert final["revision"] == grader_mod.MAX_REVISIONS
    assert final["grade"] == "pass"


# ── Agent fallbacks ───────────────────────────────────────────────────

def test_planner_falls_back_to_query(monkeypatch):
    monkeypatch.setattr(planner_mod, "ChatGroq", FakeLLM({"Plan": ValueError("bad json")}))
    assert planner_mod.planner(initial_state("my question"))["sub_tasks"] == ["my question"]


def test_synthesizer_falls_back_to_snippets(monkeypatch):
    monkeypatch.setattr(synth_mod, "ChatGroq", FakeLLM({"Facts": ValueError("bad json")}))
    state = state_with(search_results=[{"url": "u", "title": "t", "content": "c"}])
    assert synth_mod.synthesizer(state)["synthesized_facts"] == ["c (u)"]


def test_synthesizer_does_not_pass_on_irrelevant_results(monkeypatch):
    """No relevant facts is an answer: the raw snippets must not reach the writer as facts."""
    monkeypatch.setattr(synth_mod, "ChatGroq", FakeLLM({"Facts": synth_mod.Facts(facts=[])}))
    state = state_with(search_results=[{"url": "u", "title": "t", "content": "unrelated"}])
    assert synth_mod.synthesizer(state)["synthesized_facts"] == [synth_mod.NO_ANSWER_FACT]


def test_grader_sees_the_facts(monkeypatch):
    prompts = []

    class RecordingLLM(FakeLLM):
        def with_structured_output(self, schema, **kwargs):
            def invoke(prompt):
                prompts.append(prompt)
                return grader_mod.Grade(grade="pass", score=8)
            return type("Structured", (), {"invoke": staticmethod(invoke)})

    monkeypatch.setattr(grader_mod, "ChatGroq", RecordingLLM())
    grader_mod.grader(state_with(draft="the draft", synthesized_facts=["the only fact"]))
    assert "- the only fact" in prompts[0] and "the draft" in prompts[0]


def test_synthesizer_without_results():
    assert synth_mod.synthesizer(initial_state("q"))["synthesized_facts"] == [synth_mod.NO_RESULTS_FACT]


# ── API ───────────────────────────────────────────────────────────────

def test_stream_endpoint_sends_report_in_done_event(offline, monkeypatch):
    from fastapi.testclient import TestClient
    import main

    main._runs_by_client.clear()
    offline([grader_mod.Grade(grade="pass", score=9)])

    with TestClient(main.app) as client:
        r = client.post("/research/stream", json={"query": "test query"})
        events = [json.loads(line[6:]) for line in r.text.splitlines() if line.startswith("data: ")]

        assert events[-1]["agent"] == "done"
        assert events[-1]["payload"]["draft"].startswith("## Executive Summary")
        assert events[-1]["payload"]["created_at"]          # report is dated even without a DB
        assert events[-1]["payload"]["saved"] is False
        assert client.post("/research/stream", json={"query": "  "}).status_code == 422


def test_rate_limit(offline, monkeypatch):
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setattr(main, "RATE_LIMIT_RUNS", 1)
    main._runs_by_client.clear()
    offline([grader_mod.Grade(grade="pass", score=9)] * 2)

    with TestClient(main.app) as client:
        assert client.post("/research", json={"query": "first"}).status_code == 200
        assert client.post("/research", json={"query": "second"}).status_code == 429


def test_report_is_saved_with_its_date(offline, monkeypatch):
    from datetime import datetime
    from fastapi.testclient import TestClient
    import main

    saved = {}

    def fake_save_run(**kwargs):
        saved.update(kwargs)
        return 42

    monkeypatch.setattr(main.db, "save_run", fake_save_run)
    main._runs_by_client.clear()
    offline([grader_mod.Grade(grade="pass", score=9)])

    with TestClient(main.app) as client:
        body = client.post("/research", json={"query": "dated query"}).json()

    assert body["saved"] is True and body["id"] == 42
    assert saved["query"] == "dated query"
    assert "](<https://example.com/a>)" in saved["report"] and saved["report"] == body["draft"]
    assert isinstance(saved["created_at"], datetime) and saved["created_at"].tzinfo is not None
    assert body["created_at"] == saved["created_at"].isoformat()


def test_cors_allows_github_pages_only(monkeypatch):
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setenv("DATABASE_URL", "")

    preflight = {"Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "content-type"}
    with TestClient(main.app) as client:
        ok = client.options("/research/stream", headers={**preflight, "Origin": "https://dounia4112.github.io"})
        bad = client.options("/research/stream", headers={**preflight, "Origin": "https://evil.example"})

    assert ok.status_code == 200
    assert ok.headers["access-control-allow-origin"] == "https://dounia4112.github.io"
    assert "access-control-allow-origin" not in bad.headers


def test_head_requests_are_accepted(monkeypatch):
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setenv("DATABASE_URL", "")
    with TestClient(main.app) as client:
        assert client.head("/").status_code == 200
        assert client.head("/health").status_code == 200


# ── Langfuse tracing ──────────────────────────────────────────────────

def test_runs_are_not_traced_without_keys(offline):
    import observability

    trace = observability.RunTrace("cli")
    assert trace.trace_id is None and trace.config() == {}


def test_tracing_failure_does_not_break_the_run(offline, monkeypatch):
    import observability

    def broken_client():
        raise RuntimeError("langfuse down")

    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-test")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-test")
    monkeypatch.setattr(observability, "get_client", broken_client)
    offline([grader_mod.Grade(grade="pass", score=9)])

    assert list(run_pipeline(build_graph(), "q"))[-1][1]["grade"] == "pass"


def test_run_is_traced_and_scored(offline, monkeypatch):
    from langfuse import Langfuse
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
    import observability

    # Spans go to memory instead of a Langfuse server
    exporter = InMemorySpanExporter()
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-test")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-test")
    client = Langfuse(public_key="pk-test", secret_key="sk-test", base_url="http://127.0.0.1:9",
                      span_exporter=exporter)
    scores = []
    monkeypatch.setattr(client, "create_score", lambda **kwargs: scores.append(kwargs))
    monkeypatch.setattr(observability, "get_client", lambda: client)
    offline([grader_mod.Grade(grade="needs_revision", feedback="add analysis", score=4),
             grader_mod.Grade(grade="pass", score=8)])

    list(run_pipeline(build_graph(), "q", source="api"))
    client.flush()

    spans = exporter.get_finished_spans()
    trace_id = scores[0]["trace_id"]
    assert {format(s.context.trace_id, "032x") for s in spans} == {trace_id}   # one trace per run
    names = [s.name for s in spans]
    assert names[-1] == "research"
    assert names.count("writer") == 2 and names.count("grader") == 2
    assert "api" in spans[-1].attributes["langfuse.trace.tags"]

    by_name = {s["name"]: s["value"] for s in scores}
    assert by_name == {"grade": "pass", "revisions": 2, "grader_score": 8}
