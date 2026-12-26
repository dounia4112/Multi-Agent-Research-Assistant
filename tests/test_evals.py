"""Offline tests for the eval harness: fakes stand in for Groq, Tavily and the judge."""
import json
import re
from types import SimpleNamespace

import pytest

import agents.grader as grader_mod
import agents.planner as planner_mod
import agents.synthesizer as synth_mod
import agents.web_searcher as search_mod
import agents.writer as writer_mod
from evals import calibrate, compare, config, judge, label, metrics, replay, run, stats
from evals.dataset import load_cases
from fakes import FakeLLM, FakeTavily


def report(quality=4, url="https://example.com/a", words=160):
    filler = " ".join(["detail"] * words)
    return (f"## Executive Summary\nSummary QUALITY={quality}.\n\n## Key Findings\n- {filler}\n\n"
            f"## Analysis\nWhy it matters.\n\n## References\n- [Source]({url})")


@pytest.fixture
def eval_dirs(tmp_path, monkeypatch):
    """Point every eval path at a temporary folder."""
    for name, sub in [("CASSETTES_DIR", "cassettes"), ("BASELINE_DIR", "baseline"), ("RUNS_DIR", "runs"),
                      ("CACHE_DIR", "cache"), ("LABELS_PATH", "labels/human.jsonl"),
                      ("CALIBRATION_PATH", "calibration.json")]:
        monkeypatch.setattr(config, name, tmp_path / sub)
    return tmp_path


def assessment(score=4, required=(), forbidden=()):
    """A judge answer: the same score on every dimension, and the given claim verdicts."""
    return judge.Assessment(
        faithfulness_reasoning="r", faithfulness=score, relevance_reasoning="r", relevance=score,
        depth_reasoning="r", depth=score,
        required=[judge.ClaimVerdict(index=i, verdict=v) for i, v in enumerate(required)],
        forbidden=[judge.ForbiddenVerdict(index=i, asserted=a) for i, a in enumerate(forbidden)])


def in_turn(*answers):
    """A FakeLLM answer that returns (or raises) each of `answers` in turn."""
    answers = iter(answers)

    def next_answer():
        a = next(answers)
        if isinstance(a, Exception):
            raise a
        return a
    return next_answer


class ScriptedJudge:
    """Stands in for ChatGroq in evals.judge: scores come from the QUALITY=n marker in the report,
    and the pairwise judge prefers the report with the higher marker."""

    def __call__(self, *args, **kwargs):
        return self

    def with_structured_output(self, schema, **kwargs):
        def invoke(prompt):
            if schema is judge.Preference:
                a, b = (int(x) for x in re.findall(r"QUALITY=(\d)", prompt))
                return judge.Preference(reasoning="r", winner="A" if a > b else "B" if b > a else "tie")
            q = int(m.group(1)) if (m := re.search(r"QUALITY=(\d)", prompt)) else 3
            claims = prompt.split("Required claims:\n")[1].split("Forbidden claims:")[0]
            n = len(re.findall(r"^\d+\. ", claims, re.M))
            return assessment(q, required=["yes" if q >= 4 else "no"] * n)
        return SimpleNamespace(invoke=invoke)


# ── Dataset ───────────────────────────────────────────────────────────

def test_golden_dataset_is_valid():
    cases = load_cases()
    assert len(cases) >= 20
    assert len({c.id for c in cases}) == len(cases)
    assert all(c.query and (c.must_include or c.must_not_include) for c in cases)
    assert any(c.critical for c in cases)


def test_dataset_filters():
    assert [c.id for c in load_cases(ids=["tcp-vs-udp"])] == ["tcp-vs-udp"]
    assert all("adversarial" in c.tags for c in load_cases(tags=["adversarial"]))
    assert len(load_cases(limit=3)) == 3
    with pytest.raises(ValueError):
        load_cases(ids=["no-such-case"])


# ── Deterministic checks ──────────────────────────────────────────────

def test_sections_check():
    assert metrics.check_sections(report())[0]
    ok, detail = metrics.check_sections("## Executive Summary\nx\n\n## Analysis\ny")
    assert not ok and "Key Findings" in detail and "References" in detail


def test_citation_check_catches_invented_urls():
    results = [{"url": "https://www.example.com/page/"}]
    assert metrics.check_citations("see https://example.com/page.", results)[0]
    ok, detail = metrics.check_citations("see https://example.com/page and https://made-up.org/x", results)
    assert not ok and "made-up.org" in detail


def test_shortened_links_are_not_invented_sources():
    results = [{"url": "https://projetcelsius.com/en/blog/ev-emissions"},
               {"url": "https://www.academia.edu/60259570/Review_on_Coffee"}]
    ok, detail = metrics.check_citations("(https://projetcelsius.com/…) and https://www.academia.edu/60259570", results)
    assert ok and "2 shortened" in detail
    assert not metrics.check_citations("https://otherhost.com/en/blog", results)[0]


def test_plan_check():
    assert metrics.check_plan(["a", "b", "c"])[0]
    assert not metrics.check_plan(["the raw query"])[0]     # planner fell back


# ── Statistics ────────────────────────────────────────────────────────

def test_kappa():
    assert stats.cohen_kappa([1, 2, 3, 4, 5], [1, 2, 3, 4, 5], weights="quadratic") == pytest.approx(1)
    # Near misses cost less than far misses under quadratic weights
    near = stats.cohen_kappa([1, 2, 3, 4, 5], [2, 2, 3, 4, 4], categories=[1, 2, 3, 4, 5], weights="quadratic")
    far = stats.cohen_kappa([1, 2, 3, 4, 5], [5, 2, 3, 4, 1], categories=[1, 2, 3, 4, 5], weights="quadratic")
    assert near > 0.8 > 0 > far
    assert stats.cohen_kappa([3, 3, 3], [3, 3, 3]) is None


def test_bootstrap_ci_contains_mean():
    m, lo, hi = stats.bootstrap_mean_ci([-1, -1, -2, 0, -1, -1])
    assert lo <= m <= hi < 0


# ── Replay ────────────────────────────────────────────────────────────

def test_record_then_replay(eval_dirs, monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "test")
    monkeypatch.setattr(replay, "RealTavilyClient", FakeTavily)

    rec = replay.Cassette("c1", "record")
    rec.search("solar panel efficiency")
    rec.save()
    assert rec.recorded == ["solar panel efficiency"]

    def no_web(*a, **k):
        raise AssertionError("replay must not search the web")
    monkeypatch.setattr(replay, "RealTavilyClient", no_web)

    play = replay.Cassette("c1")
    assert play.search("solar panel efficiency")["results"][0]["url"] == "https://example.com/solar panel efficiency"
    play.search("efficiency of solar panels")               # never recorded: nearest match
    assert play.misses[0]["served"] == "solar panel efficiency"

    with pytest.raises(replay.MissingCassette):
        replay.Cassette("never-recorded")


# ── Judge ─────────────────────────────────────────────────────────────

def test_one_call_scores_every_dimension(eval_dirs, monkeypatch):
    monkeypatch.setattr(judge, "ChatGroq", FakeLLM({"Assessment": assessment(
        4, required=["yes", "partial", "no"], forbidden=[True])}))

    out = judge.judge_report("q", "r", [], ["claim a", "claim b", "claim c"], ["wrong claim"])
    assert {d: out[d]["score"] for d in ("faithfulness", "relevance", "depth")} == \
           {"faithfulness": 4, "relevance": 4, "depth": 4}
    cov = out["coverage"]
    assert cov["share"] == pytest.approx(0.5) and cov["score"] == 3
    assert cov["missing"] == ["claim c"]
    assert cov["forbidden_asserted"] == ["wrong claim"]


def test_pairwise_needs_a_consistent_preference(eval_dirs, monkeypatch):
    def judge_answers(*answers):
        answers = iter(answers)
        monkeypatch.setattr(judge, "ChatGroq", FakeLLM({"Preference": lambda: judge.Preference(
            reasoning="r", winner=next(answers))}))

    judge_answers("B", "A")                    # candidate preferred in both orders
    assert judge.judge_pairwise("q", "old", "new", use_cache=False) == "candidate"
    judge_answers("A", "A")                    # always picks the first report: position bias
    assert judge.judge_pairwise("q", "old", "new", use_cache=False) == "tie"
    assert judge.judge_pairwise("q", "same", "same") == "tie"


def test_judge_calls_are_cached(eval_dirs, monkeypatch):
    monkeypatch.setattr(judge, "ChatGroq", FakeLLM({"Assessment": assessment(4)}))
    assert judge.judge_report("q", "r", [])["depth"]["score"] == 4
    monkeypatch.setattr(judge, "ChatGroq", FakeLLM({"Assessment": RuntimeError("no network")}))
    assert judge.judge_report("q", "r", [])["depth"]["score"] == 4      # served from the cache
    failed = judge.judge_report("q", "another report", [])
    assert all("error" in failed[d] for d in config.DIMENSIONS)


def test_malformed_judge_answer_is_retried(eval_dirs, monkeypatch):
    monkeypatch.setattr(judge, "ChatGroq", FakeLLM({"Assessment": in_turn(
        RuntimeError("tool_use_failed"), assessment(5))}))
    assert judge.judge_report("q", "r", [], use_cache=False)["depth"]["score"] == 5


def test_incomplete_answer_is_retried(eval_dirs, monkeypatch):
    monkeypatch.setattr(judge, "ChatGroq", FakeLLM({"Assessment": in_turn(
        assessment(4), assessment(4, required=["yes"]))}))     # first answer forgot the verdict
    assert judge.judge_report("q", "r", [], ["claim"], use_cache=False)["coverage"]["score"] == 5


def test_rate_limits_wait_before_retrying(eval_dirs, monkeypatch):
    waits = []
    monkeypatch.setattr(judge, "SLEEP", waits.append)
    monkeypatch.setattr(judge, "ChatGroq", FakeLLM({"Assessment": in_turn(
        RuntimeError("Error code: 429 - rate_limit_exceeded. Please try again in 1m2.5s."), assessment(3))}))
    assert judge.judge_report("q", "r", [], use_cache=False)["depth"]["score"] == 3
    assert waits == [63.5]


def test_baseline_is_not_saved_when_a_judge_call_failed(fake_pipeline, eval_dirs, monkeypatch):
    fake_pipeline(quality=4)
    monkeypatch.setattr(judge, "SLEEP", lambda s: None)
    monkeypatch.setattr(judge, "ChatGroq", FakeLLM({"Assessment": RuntimeError("down")}))
    assert run.main(["--record", "--update-baseline", "--out", str(eval_dirs / "r")]) == 1
    assert not (eval_dirs / "baseline" / "summary.json").exists()


# ── Gate ──────────────────────────────────────────────────────────────

def result(case_id, s, critical=False, passed=True, pairwise=None):
    return {"case_id": case_id, "query": "q", "critical": critical, "report": "r", "pairwise": pairwise,
            "checks": {"sections": {"passed": passed, "detail": "x"}},
            "judge": {d: {"score": s} for d in config.DIMENSIONS}}


def baseline_of(results):
    return {"created_at": "2026-01-01", "config": {},
            "cases": {r["case_id"]: {"passed": True, "report": "r", "scores": compare.scores(r)} for r in results}}


def test_gate_passes_when_nothing_changed():
    base = baseline_of([result(f"c{i}", 4) for i in range(10)])
    verdict = compare.compare([result(f"c{i}", 4, pairwise="tie") for i in range(10)], base)
    assert verdict["passed"], verdict["failures"]


def test_gate_fails_on_score_regression():
    base = baseline_of([result(f"c{i}", 4) for i in range(10)])
    verdict = compare.compare([result(f"c{i}", 2) for i in range(10)], base)
    assert not verdict["passed"]
    assert verdict["dimensions"]["depth"]["regressed"]


def test_uncalibrated_dimension_only_warns():
    base = baseline_of([result(f"c{i}", 4) for i in range(10)])
    calibration = {"dimensions": {d: {"reliable": d != "depth"} for d in config.DIMENSIONS}}
    cand = [result(f"c{i}", 4) for i in range(10)]
    for r in cand:
        r["judge"]["depth"]["score"] = 1
    verdict = compare.compare(cand, base, calibration)
    assert verdict["passed"]
    assert any("depth" in w and "not gating" in w for w in verdict["warnings"])


def test_gate_fails_on_critical_case_and_pairwise_losses():
    assert not compare.compare([result("c", 5, critical=True, passed=False)], None)["passed"]
    base = baseline_of([result(f"c{i}", 4) for i in range(6)])
    verdict = compare.compare([result(f"c{i}", 4, pairwise="baseline") for i in range(6)], base)
    assert not verdict["passed"] and verdict["win_rate"] == 0


# ── End to end ────────────────────────────────────────────────────────

@pytest.fixture
def fake_pipeline(eval_dirs, monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "test")
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.setattr(replay, "RealTavilyClient", FakeTavily)
    monkeypatch.setattr(planner_mod, "ChatGroq", FakeLLM({"Plan": planner_mod.Plan(sub_tasks=["a", "b", "c"])}))
    monkeypatch.setattr(synth_mod, "ChatGroq", FakeLLM({"Facts": synth_mod.Facts(facts=["fact"])}))
    monkeypatch.setattr(grader_mod, "ChatGroq", FakeLLM({"Grade": grader_mod.Grade(grade="pass", score=8)}))

    dataset = eval_dirs / "golden.jsonl"
    dataset.write_text("\n".join(json.dumps({"id": f"case-{i}", "query": f"question {i}",
                                             "must_include": ["x"], "critical": i == 0}) for i in range(6)))
    monkeypatch.setattr(config, "DATASET_PATH", dataset)

    def install(quality):
        monkeypatch.setattr(writer_mod, "ChatGroq", FakeLLM(text=report(quality)))
        monkeypatch.setattr(judge, "ChatGroq", ScriptedJudge())
    return install


def test_harness_end_to_end(fake_pipeline, eval_dirs):
    fake_pipeline(quality=4)
    assert run.main(["--record", "--update-baseline", "--out", str(eval_dirs / "r1")]) == 0
    assert (eval_dirs / "cassettes" / "case-0.json").exists()
    assert (eval_dirs / "baseline" / "reports" / "case-0.md").read_text().startswith("## Executive Summary")

    # Same prompts, replayed searches: no regression
    assert run.main(["--out", str(eval_dirs / "r2")]) == 0
    assert "Pairwise" not in (eval_dirs / "r2" / "summary.md").read_text(encoding="utf-8")   # opt-in

    # A worse writer: lower judge scores and pairwise losses fail the gate
    fake_pipeline(quality=2)
    assert run.main(["--pairwise", "--out", str(eval_dirs / "r3")]) == 1
    verdict = json.loads((eval_dirs / "r3" / "verdict.json").read_text())
    assert verdict["dimensions"]["depth"]["regressed"]
    assert verdict["pairwise"] == {"candidate": 0, "tie": 0, "baseline": 6}
    assert "Evals failed" in (eval_dirs / "r3" / "summary.md").read_text(encoding="utf-8")


def test_replay_needs_no_tavily_key(fake_pipeline, eval_dirs, monkeypatch):
    """CI has no Tavily key: the recorded results must still reach the pipeline."""
    fake_pipeline(quality=4)
    run.main(["--record", "--no-judge", "--out", str(eval_dirs / "r1")])
    monkeypatch.delenv("TAVILY_API_KEY")
    run.main(["--no-judge", "--out", str(eval_dirs / "r2")])
    results = [json.loads(l) for l in (eval_dirs / "r2" / "results.jsonl").read_text().splitlines()]
    assert all(r["error"] is None and len(r["search_results"]) == 3 for r in results)
    assert "TAVILY_API_KEY" not in run.os.environ


def test_failed_searches_are_an_error_not_a_low_score(fake_pipeline, eval_dirs, monkeypatch):
    fake_pipeline(quality=4)
    run.main(["--record", "--no-judge", "--out", str(eval_dirs / "r1")])

    def broken_search(self, *args, **kwargs):
        raise RuntimeError("search down")

    monkeypatch.setattr(replay.Cassette, "search", broken_search)
    assert run.main(["--no-judge", "--out", str(eval_dirs / "r2")]) == 1
    results = [json.loads(l) for l in (eval_dirs / "r2" / "results.jsonl").read_text().splitlines()]
    assert "no search results" in results[0]["error"]


def test_missing_cassette_fails_the_run(fake_pipeline, eval_dirs):
    fake_pipeline(quality=4)
    assert run.main(["--no-judge", "--out", str(eval_dirs / "r")]) == 1
    results = [json.loads(l) for l in (eval_dirs / "r" / "results.jsonl").read_text().splitlines()]
    assert "MissingCassette" in results[0]["error"]


def test_reports_that_found_nothing_may_be_short():
    draft = " ".join(["word"] * 100)
    assert not metrics.check_length(draft, ["a real fact"])[0]
    assert metrics.check_length(draft, [synth_mod.NO_ANSWER_FACT])[0]
    assert not metrics.check_length("too short", [synth_mod.NO_ANSWER_FACT])[0]


# ── Labels and calibration ────────────────────────────────────────────

def test_labelling_writes_one_record_per_report(eval_dirs):
    results = [{"case_id": "tcp-vs-udp", "query": "q", "report": report(), "search_results": [], "facts": ["f"]}]
    answers = iter(["", "5", "4", "4", "3", "y", "clear"])
    assert label.label_results(results, "run1", read=lambda _: next(answers), out=lambda *_: None) == 1
    saved = label.load_labels()
    assert saved[0]["labels"] == {"faithfulness": 5, "coverage": 4, "relevance": 4, "depth": 3}
    assert saved[0]["split"] in ("dev", "test") and saved[0]["must_include"]
    # Already labelled: nothing to ask
    assert label.label_results(results, "run1", read=lambda _: pytest.fail("asked again"), out=lambda *_: None) == 0


def test_calibration_marks_agreeing_dimensions_reliable(eval_dirs, monkeypatch):
    monkeypatch.setattr(judge, "ChatGroq", ScriptedJudge())
    monkeypatch.setattr(grader_mod, "ChatGroq", FakeLLM({"Grade": grader_mod.Grade(grade="pass", score=8)}))
    labels = [{"case_id": f"c{i}", "query": "q", "report": report(quality=1 + i % 5), "search_results": [],
               "facts": ["f"],
               "must_include": [], "labels": {"faithfulness": 1 + i % 5, "relevance": 1 + i % 5,
                                              "depth": 5 - i % 5},
               "acceptable": i % 5 >= 3} for i in range(25)]

    out = calibrate.calibrate(labels)
    assert out["dimensions"]["faithfulness"]["kappa"] == pytest.approx(1)
    assert out["dimensions"]["faithfulness"]["reliable"]
    assert not out["dimensions"]["depth"]["reliable"]            # the judge disagrees with the human
    assert out["dimensions"]["coverage"]["n"] == 0                # no expected claims, nothing to compare
    assert out["grader"]["false_pass_rate"] == 1.0                # grader passes everything
