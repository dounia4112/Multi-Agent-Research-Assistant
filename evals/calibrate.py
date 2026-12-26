"""Check the LLM judge (and the pipeline's own Grader agent) against human labels.

    python -m evals.calibrate --split dev     # while tuning judge prompts: look only at dev labels
    python -m evals.calibrate                 # held-out test labels; writes evals/calibration.json
    python -m evals.calibrate --check         # CI: fail if a trusted dimension fell below the bar

Agreement is quadratic-weighted Cohen's kappa: 1 is perfect, 0 is chance level, and
close misses (4 vs 5) cost less than far ones (1 vs 5). A dimension is "reliable", and
may block CI, once it reaches MIN_KAPPA on at least MIN_LABELS held-out labels.

Tune the judge prompts on the dev split only. Looking at test-split disagreements while
editing prompts overfits the judge to your labels and makes the test number meaningless.
"""
import argparse
import json
import sys
from datetime import datetime, timezone

import agents.grader as grader_mod
from evals import judge
from evals.compare import load_calibration
from evals import config
from evals.config import DIMENSIONS, JUDGE_MODEL, MIN_KAPPA, MIN_LABELS
from evals.label import load_labels
from evals.stats import cohen_kappa


def agreement(human: list[int], model: list[int]) -> dict:
    n = len(human)
    kappa = cohen_kappa(human, model, categories=[1, 2, 3, 4, 5], weights="quadratic") if n else None
    return {
        "n": n,
        "kappa": None if kappa is None else round(kappa, 3),
        "exact": round(sum(h == m for h, m in zip(human, model)) / n, 3) if n else None,
        "within_1": round(sum(abs(h - m) <= 1 for h, m in zip(human, model)) / n, 3) if n else None,
        # Positive bias: the judge is more generous than the human
        "bias": round(sum(m - h for h, m in zip(human, model)) / n, 2) if n else None,
        "reliable": bool(n >= MIN_LABELS and kappa is not None and kappa >= MIN_KAPPA),
    }


def grader_agreement(labels: list[dict]) -> dict:
    """Would the Grader agent have accepted the same reports the human accepted?"""
    matrix = {"tp": 0, "fp": 0, "fn": 0, "tn": 0}
    human, grader, failed = [], [], 0
    for l in labels:
        out = grader_mod.grader({"query": l["query"], "draft": l["report"], "revision": 0,
                                 "synthesized_facts": l["facts"]})
        if out["score"] == 0:          # the grader's own fallback after an error
            failed += 1
            continue
        g, h = out["grade"] == "pass", l["acceptable"]
        matrix[{(True, True): "tp", (True, False): "fp", (False, True): "fn", (False, False): "tn"}[(g, h)]] += 1
        human.append(h)
        grader.append(g)
    n = len(human)
    kappa = cohen_kappa(human, grader, categories=[False, True]) if n else None
    return {"n": n, "errors": failed, **matrix,
            "accuracy": round((matrix["tp"] + matrix["tn"]) / n, 3) if n else None,
            "kappa": None if kappa is None else round(kappa, 3),
            # Share of reports the human rejected that the grader let through
            "false_pass_rate": round(matrix["fp"] / (matrix["fp"] + matrix["tn"]), 3)
                               if matrix["fp"] + matrix["tn"] else None}


def calibrate(labels: list[dict], use_cache: bool = True, with_grader: bool = True) -> dict:
    pairs = {d: ([], []) for d in DIMENSIONS}
    errors = 0
    for n, l in enumerate(labels, 1):
        print(f"  judging label {n}/{len(labels)} ({l['case_id']})", file=sys.stderr)
        scores = judge.judge_report(l["query"], l["report"], l["search_results"],
                                    l.get("must_include", []), l.get("must_not_include", []), use_cache=use_cache)
        for d in DIMENSIONS:
            human, model = l["labels"].get(d), scores[d].get("score")
            errors += bool(scores[d].get("error"))
            if human is not None and model is not None:
                pairs[d][0].append(human)
                pairs[d][1].append(model)
    return {
        "judge_model": JUDGE_MODEL,
        "judge_fingerprint": judge.fingerprint(),
        "judge_errors": errors,
        "dimensions": {d: agreement(*pairs[d]) for d in DIMENSIONS},
        "grader": grader_agreement(labels) if with_grader else None,
    }


def print_table(result: dict, split: str) -> None:
    print(f"\nJudge `{result['judge_model']}` vs human labels ({split} split)\n")
    print(f"{'dimension':<14}{'n':>4}{'kappa':>8}{'exact':>8}{'±1':>8}{'bias':>8}  reliable")
    for d, a in result["dimensions"].items():
        f = lambda x: "–" if x is None else f"{x:.2f}"
        print(f"{d:<14}{a['n']:>4}{f(a['kappa']):>8}{f(a['exact']):>8}{f(a['within_1']):>8}"
              f"{f(a['bias']):>8}  {'yes' if a['reliable'] else 'no'}")
    g = result.get("grader")
    if g and g["n"]:
        print(f"\nGrader agent vs human 'good enough': accuracy {g['accuracy']:.0%}, kappa {g['kappa']}, "
              f"false passes {g['fp']}/{g['fp'] + g['tn']} rejected reports"
              f" · tp {g['tp']} fp {g['fp']} fn {g['fn']} tn {g['tn']}")
    print(f"\nreliable = kappa ≥ {MIN_KAPPA} on ≥ {MIN_LABELS} labels")


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--split", choices=["dev", "test", "all"], default="test")
    p.add_argument("--check", action="store_true",
                   help="fail if a dimension marked reliable in calibration.json is now below the bar")
    p.add_argument("--no-grader", action="store_true", help="skip checking the Grader agent")
    p.add_argument("--no-cache", action="store_true")
    args = p.parse_args(argv)

    labels = [l for l in load_labels() if args.split == "all" or l["split"] == args.split]
    if not labels:
        print(f"No {args.split}-split labels yet. Label some reports first: python -m evals.label evals/runs/<id>")
        return 0

    result = calibrate(labels, use_cache=not args.no_cache, with_grader=not args.no_grader and not args.check)
    print_table(result, args.split)

    if args.check:
        committed = load_calibration()
        trusted = [d for d, a in (committed or {}).get("dimensions", {}).items() if a.get("reliable")]
        broken = [d for d in trusted if not result["dimensions"][d]["reliable"]]
        if result["judge_errors"]:
            print(f"\n❌ {result['judge_errors']} judge calls failed.")
            return 1
        if broken:
            print(f"\n❌ The judge no longer agrees with human labels on: {', '.join(broken)}. "
                  f"Fix the judge prompt or model, or re-run calibration and commit it to stop gating on them.")
            return 1
        print("\n✅ Judge agreement holds for every trusted dimension.")
        return 0

    if args.split == "test":
        config.CALIBRATION_PATH.write_text(json.dumps({
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "split": "test", **result,
        }, indent=2) + "\n", encoding="utf-8")
        print(f"\nSaved {config.CALIBRATION_PATH}: commit it. "
              f"Only reliable dimensions will block CI.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
