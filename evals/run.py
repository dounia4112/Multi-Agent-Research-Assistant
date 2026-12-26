"""Run the golden dataset through the pipeline, score it, and compare with the baseline.

    python -m evals.run                      # replay recorded searches, judge, compare (what CI runs)
    python -m evals.run --record             # record searches for cases or sub-tasks not seen yet
    python -m evals.run --rerecord           # record every case's searches again
    python -m evals.run --update-baseline    # make this run the new baseline
    python -m evals.run --from-run evals/runs/<id>   # re-judge saved reports without re-running the agents
    python -m evals.run --cases tcp-vs-udp --no-judge   # quick check of one case
    python -m evals.run --pairwise           # also compare each report with the baseline's, head to head

Groq's free tier allows 100 requests per model per day. A run makes about 6 agent calls
per case (split between the fast and smart models) and 1 judge call per case, plus 2 with
--pairwise, so one full run fits in a day; use --limit or --tags to iterate.

Exits with status 1 when the gate fails, so it can block a CI job.
"""
import argparse
import hashlib
import json
import logging
import os
import sys
import time
from datetime import datetime, timezone

from langchain_core.callbacks import get_usage_metadata_callback

from graph import build_graph, run_pipeline   # first: loads .env before the agents read their models
import agents.grader as grader_mod
import agents.planner as planner_mod
import agents.synthesizer as synth_mod
import agents.web_searcher as search_mod
import agents.writer as writer_mod
from agents import models
from evals import judge
from evals.compare import compare, load_baseline, load_calibration, markdown, save_baseline
from evals import config as eval_config
from evals.config import JUDGE_MODEL
from evals.dataset import Case, load_cases
from evals.metrics import run_checks, run_stats
from evals.replay import Cassette

logger = logging.getLogger("evals")


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def current_config() -> dict:
    """Everything that can change the eval's outcome, so a report can say what changed."""
    return {
        "fast_model":  models.FAST_MODEL,
        "smart_model": models.SMART_MODEL,
        "judge_model": JUDGE_MODEL,
        "prompts": {
            "planner":     _hash(planner_mod.PLANNER_PROMPT),
            "synthesizer": _hash(synth_mod.SYNTH_PROMPT),
            "writer":      _hash(writer_mod.WRITER_PROMPT),
            "grader":      _hash(grader_mod.GRADER_PROMPT),
            "judge":       judge.fingerprint(),
        },
        "settings": {
            "results_per_task": search_mod.RESULTS_PER_TASK,
            "max_revisions":    grader_mod.MAX_REVISIONS,
        },
    }


def run_case(graph, case: Case, mode: str) -> dict:
    """Run one case with its recorded searches. Never raises: errors are recorded in the result."""
    result = {"case_id": case.id, "query": case.query, "tags": case.tags, "critical": case.critical,
              "report": "", "sub_tasks": [], "search_results": [], "facts": [], "error": None}
    real_client = search_mod.TavilyClient
    # The web searcher reads the key even when searches are replayed; without one (as in CI)
    # every search would fail and the reports would be scored as if nothing had been found.
    placeholder_key = mode == "replay" and not os.environ.get("TAVILY_API_KEY")
    if placeholder_key:
        os.environ["TAVILY_API_KEY"] = "replay"
    started = time.monotonic()
    try:
        cassette = Cassette(case.id, mode)
        search_mod.TavilyClient = cassette.client
        with get_usage_metadata_callback() as usage:
            state = None
            for _, state in run_pipeline(graph, case.query, source="eval"):
                pass
        cassette.save()
        if not state["search_results"] and any(s["results"] for s in cassette.searches.values()):
            raise RuntimeError("the pipeline got no search results although some are recorded")
        result.update(
            report=state["draft"], sub_tasks=state["sub_tasks"], search_results=state["search_results"],
            facts=state["synthesized_facts"], checks=run_checks(state), stats=run_stats(state),
            replay_misses=cassette.misses, recorded=len(cassette.recorded),
            usage={k: sum(u.get(k, 0) for u in usage.usage_metadata.values())
                   for k in ("input_tokens", "output_tokens", "total_tokens")},
        )
    except Exception as exc:
        logger.exception("Case %s failed", case.id)
        result["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        search_mod.TavilyClient = real_client
        if placeholder_key:
            del os.environ["TAVILY_API_KEY"]
    result.setdefault("checks", {})
    result["seconds"] = round(time.monotonic() - started, 1)
    return result


def score(result: dict, case: Case, baseline: dict | None, pairwise: bool, use_cache: bool) -> None:
    if result.get("error"):
        return
    result["judge"] = judge.judge_report(result["query"], result["report"], result["search_results"],
                                         case.must_include, case.must_not_include, use_cache=use_cache)
    base = (baseline or {}).get("cases", {}).get(case.id)
    if pairwise and base and base.get("report"):
        try:
            result["pairwise"] = judge.judge_pairwise(result["query"], base["report"], result["report"],
                                                      use_cache=use_cache)
        except judge.JudgeError as exc:
            logger.error("%s", exc)
            result["judge"]["pairwise"] = {"score": None, "error": str(exc)}


def parse_args(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--cases", help="comma-separated case ids")
    p.add_argument("--tags", help="comma-separated tags; runs cases having any of them")
    p.add_argument("--limit", type=int)
    rec = p.add_mutually_exclusive_group()
    rec.add_argument("--record", action="store_true", help="record searches not in the cassettes yet (needs TAVILY_API_KEY)")
    rec.add_argument("--rerecord", action="store_true", help="record every search again (needs TAVILY_API_KEY)")
    p.add_argument("--from-run", help="re-score the reports saved in this run folder instead of running the agents")
    p.add_argument("--no-judge", action="store_true", help="deterministic checks only")
    p.add_argument("--pairwise", action="store_true",
                   help="also ask the judge which report is better, baseline or new (2 extra calls per case)")
    p.add_argument("--no-cache", action="store_true", help="ignore cached judge answers")
    p.add_argument("--update-baseline", action="store_true", help="save this run as the new baseline")
    p.add_argument("--out", help="folder for this run's results (default: evals/runs/<timestamp>)")
    return p.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    logger.setLevel(logging.INFO)

    ids = args.cases.split(",") if args.cases else None
    tags = args.tags.split(",") if args.tags else None
    cases = load_cases(ids=ids, tags=tags, limit=args.limit)
    if args.update_baseline and (ids or tags or args.limit):
        print("--update-baseline needs the full dataset; drop --cases/--tags/--limit.", file=sys.stderr)
        return 2
    mode = "record" if args.record else "rerecord" if args.rerecord else "replay"
    if mode != "replay" and not os.environ.get("TAVILY_API_KEY"):
        print("Recording searches needs TAVILY_API_KEY.", file=sys.stderr)
        return 2

    baseline = load_baseline()
    config = current_config()

    if args.from_run:
        saved = {}
        with open(os.path.join(args.from_run, "results.jsonl"), encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                saved[r["case_id"]] = r
        results = [saved[c.id] for c in cases if c.id in saved]
        cases = [c for c in cases if c.id in saved]
    else:
        graph = build_graph()
        results = []
        for n, case in enumerate(cases, 1):
            logger.info("[%d/%d] %s", n, len(cases), case.id)
            results.append(run_case(graph, case, mode))

    if not args.no_judge:
        for n, (case, result) in enumerate(zip(cases, results), 1):
            logger.info("[%d/%d] judging %s", n, len(cases), case.id)
            result.pop("pairwise", None)
            score(result, case, baseline, pairwise=args.pairwise, use_cache=not args.no_cache)

    verdict = compare(results, baseline, load_calibration())
    report = markdown(verdict, results, config, baseline)

    out = args.out or eval_config.RUNS_DIR / datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "results.jsonl"), "w", encoding="utf-8") as f:
        f.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in results)
    with open(os.path.join(out, "summary.md"), "w", encoding="utf-8") as f:
        f.write(report)
    with open(os.path.join(out, "verdict.json"), "w", encoding="utf-8") as f:
        json.dump({"config": config, **verdict}, f, indent=2)

    print(report)
    print(f"Results saved in {out}")
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(report)

    if args.update_baseline:
        judge_failed = any(v.get("error") for r in results for v in r.get("judge", {}).values())
        if any(r.get("error") for r in results) or judge_failed or args.no_judge:
            print("Not updating the baseline: the run had errors or was not judged.", file=sys.stderr)
            return 1
        save_baseline(results, config)
        print("Baseline updated: commit evals/baseline/ with your change.")
        return 0
    return 0 if verdict["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
