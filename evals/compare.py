"""Compare a run with the committed baseline and decide whether it regressed."""
import json
import shutil
from datetime import datetime, timezone
from statistics import mean

from evals import config
from evals.config import (BOOTSTRAP_SAMPLES, CONFIDENCE, DIMENSIONS, MAX_MEAN_DROP,
                          MIN_PAIRWISE_WIN_RATE)
from evals.stats import bootstrap_mean_ci

MIN_PAIRWISE_CASES = 5     # below this, a win rate is too noisy to gate on


def case_passed(r: dict) -> bool:
    return (not r.get("error")
            and all(c["passed"] for c in r["checks"].values())
            and not r.get("judge", {}).get("coverage", {}).get("forbidden_asserted"))


def scores(r: dict) -> dict:
    return {d: r.get("judge", {}).get(d, {}).get("score") for d in DIMENSIONS}


# ── Baseline ──────────────────────────────────────────────────────────

def load_baseline(directory=None) -> dict | None:
    directory = directory or config.BASELINE_DIR
    path = directory / "summary.json"
    if not path.exists():
        return None
    baseline = json.loads(path.read_text(encoding="utf-8"))
    for case_id, case in baseline["cases"].items():
        report = directory / "reports" / f"{case_id}.md"
        case["report"] = report.read_text(encoding="utf-8") if report.exists() else ""
    return baseline


def save_baseline(results: list[dict], run_config: dict, directory=None) -> None:
    """Reports go in their own Markdown files so a PR diff shows how each one changed."""
    directory = directory or config.BASELINE_DIR
    if (directory / "reports").exists():
        shutil.rmtree(directory / "reports")
    (directory / "reports").mkdir(parents=True)
    for r in results:
        (directory / "reports" / f"{r['case_id']}.md").write_text(r["report"] + "\n", encoding="utf-8")
    summary = {
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "config": run_config,
        "cases": {r["case_id"]: {"query": r["query"], "passed": case_passed(r), "scores": scores(r)}
                  for r in results},
    }
    (directory / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")


def load_calibration(path=None) -> dict | None:
    path = path or config.CALIBRATION_PATH
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def is_gated(dimension: str, calibration: dict | None) -> bool:
    """Until human labels exist every dimension gates; after that, only those the judge gets right."""
    if calibration is None:
        return True
    return calibration.get("dimensions", {}).get(dimension, {}).get("reliable", False)


# ── Gate ──────────────────────────────────────────────────────────────

def compare(results: list[dict], baseline: dict | None, calibration: dict | None = None) -> dict:
    failures, warnings, dims = [], [], {}

    for r in results:
        if r.get("error"):
            failures.append(f"`{r['case_id']}`: pipeline error: {r['error']}")
        for d, v in r.get("judge", {}).items():
            if v.get("error"):
                failures.append(f"`{r['case_id']}`: {d} judge failed, so the run is incomplete")
        if r["critical"] and not case_passed(r):
            failures.append(f"`{r['case_id']}` is critical and failed: {failure_reasons(r)}")

    base_cases = (baseline or {}).get("cases", {})
    for r in results:
        b = base_cases.get(r["case_id"])
        if b and b["passed"] and not case_passed(r) and not r["critical"]:
            warnings.append(f"`{r['case_id']}` passed in the baseline and now fails: {failure_reasons(r)}")

    for d in DIMENSIONS:
        cand = [s for r in results if (s := scores(r)[d]) is not None]
        pairs = [(base_cases[r["case_id"]]["scores"].get(d), scores(r)[d]) for r in results
                 if r["case_id"] in base_cases]
        pairs = [(b, c) for b, c in pairs if b is not None and c is not None]
        info = {"candidate": mean(cand) if cand else None, "baseline": None, "delta": None,
                "ci": None, "gated": is_gated(d, calibration), "regressed": False}
        if pairs:
            delta, lo, hi = bootstrap_mean_ci([c - b for b, c in pairs], BOOTSTRAP_SAMPLES, CONFIDENCE)
            info.update(baseline=mean(b for b, _ in pairs), delta=delta, ci=(lo, hi),
                        regressed=delta < -MAX_MEAN_DROP and hi < 0)
            if info["regressed"]:
                msg = (f"{d} dropped by {-delta:.2f} (95% CI {lo:+.2f} to {hi:+.2f}) "
                       f"across {len(pairs)} cases")
                (failures if info["gated"] else warnings).append(
                    msg if info["gated"] else msg + " — not gating: the judge is not calibrated for it")
        dims[d] = info

    prefs = [r["pairwise"] for r in results if r.get("pairwise")]
    pairwise = {k: prefs.count(k) for k in ("candidate", "tie", "baseline")}
    win_rate = (pairwise["candidate"] + 0.5 * pairwise["tie"]) / len(prefs) if prefs else None
    if win_rate is not None and len(prefs) >= MIN_PAIRWISE_CASES and win_rate < MIN_PAIRWISE_WIN_RATE:
        failures.append(f"candidate won only {win_rate:.0%} of pairwise comparisons with the baseline "
                        f"(minimum {MIN_PAIRWISE_WIN_RATE:.0%})")

    if baseline is None:
        warnings.append("No baseline yet: only critical checks gate. Create one with "
                        "`python -m evals.run --update-baseline`.")
    if calibration is None:
        warnings.append("Judge not yet checked against human labels (see `python -m evals.label`).")
    misses = sum(len(r.get("replay_misses", [])) for r in results)
    if misses:
        warnings.append(f"{misses} sub-tasks had no recording and were served the nearest recorded "
                        f"search. If this grows, re-record: `python -m evals.run --record`.")

    return {"passed": not failures, "failures": failures, "warnings": warnings,
            "dimensions": dims, "pairwise": pairwise, "win_rate": win_rate}


def failure_reasons(r: dict) -> str:
    if r.get("error"):
        return "pipeline error"
    reasons = [f"{name} ({c['detail']})" for name, c in r["checks"].items() if not c["passed"]]
    forbidden = r.get("judge", {}).get("coverage", {}).get("forbidden_asserted")
    if forbidden:
        reasons.append(f"asserted forbidden claim: {forbidden[0]!r}")
    return "; ".join(reasons)


# ── Report ────────────────────────────────────────────────────────────

def _fmt(x, signed=False):
    if x is None:
        return "–"
    return f"{x:+.2f}" if signed else f"{x:.2f}"


def config_changes(old: dict, new: dict) -> list[str]:
    changes = []
    for key in sorted(set(old) | set(new)):
        if isinstance(new.get(key), dict) or isinstance(old.get(key), dict):
            changes += [f"{key}.{c}" for c in config_changes(old.get(key) or {}, new.get(key) or {})]
        elif old.get(key) != new.get(key):
            changes.append(f"{key}: `{old.get(key)}` → `{new.get(key)}`")
    return changes


def markdown(verdict: dict, results: list[dict], run_config: dict, baseline: dict | None) -> str:
    lines = [f"## {'✅ Evals passed' if verdict['passed'] else '❌ Evals failed'}", ""]
    passed = sum(case_passed(r) for r in results)
    lines.append(f"{passed}/{len(results)} cases pass all checks · judge `{run_config['judge_model']}`")
    if baseline:
        changes = config_changes(baseline.get("config", {}), run_config)
        lines.append(f"Compared with the baseline from {baseline['created_at'][:10]}"
                     + (f" · changed: {'; '.join(changes)}" if changes else " · no config change"))
    lines.append("")

    for title, items in (("Failures", verdict["failures"]), ("Warnings", verdict["warnings"])):
        if items:
            lines += [f"**{title}**", ""] + [f"- {i}" for i in items] + [""]

    lines += ["| Dimension | Baseline | Candidate | Change | 95% CI | Gates CI |",
              "|---|---|---|---|---|---|"]
    for d, i in verdict["dimensions"].items():
        ci = f"{i['ci'][0]:+.2f} to {i['ci'][1]:+.2f}" if i["ci"] else "–"
        flag = " ⚠️" if i["regressed"] else ""
        lines.append(f"| {d}{flag} | {_fmt(i['baseline'])} | {_fmt(i['candidate'])} | "
                     f"{_fmt(i['delta'], True)} | {ci} | {'yes' if i['gated'] else 'no (uncalibrated)'} |")
    if verdict["win_rate"] is not None:
        p = verdict["pairwise"]
        lines += ["", f"Pairwise vs baseline: **{p['candidate']} wins · {p['tie']} ties · "
                      f"{p['baseline']} losses** (win rate {verdict['win_rate']:.0%})"]

    lines += ["", "<details><summary>Per case</summary>", "",
              "| Case | Checks | Faith | Cov | Rel | Depth | vs baseline | Tokens | Notes |",
              "|---|---|---|---|---|---|---|---|---|"]
    for r in results:
        s = scores(r)
        tokens = r.get("usage", {}).get("total_tokens")
        lines.append(
            f"| `{r['case_id']}`{' ⭐' if r['critical'] else ''} | {'✅' if case_passed(r) else '❌'} | "
            + " | ".join("–" if s[d] is None else str(s[d]) for d in DIMENSIONS)
            + f" | {r.get('pairwise') or '–'} | {tokens or '–'} | {failure_reasons(r) if not case_passed(r) else ''} |")
    lines += ["", "⭐ critical case", "</details>"]
    return "\n".join(lines) + "\n"
