"""Label reports by hand, so the LLM judge can be checked against a human.

    python -m evals.label evals/runs/<run id> [more run folders]

Shows each report that has no label yet and asks for a 1-5 score per dimension
(the same rubric the judge uses) and whether the report is good enough to ship.
Labels are appended to evals/labels/human.jsonl, which you commit.

Labels are most useful when report quality varies, so label runs made with
different settings too, for example a weaker model:
    GROQ_SMART_MODEL=openai/gpt-oss-20b python -m evals.run --no-judge
"""
import argparse
import hashlib
import json
import sys
import textwrap
from datetime import datetime, timezone
from pathlib import Path

from evals import config
from evals.config import DEV_SHARE, DIMENSIONS
from evals.dataset import load_cases

RUBRIC = {
    "faithfulness": "claims supported by the sources?  5 all · 4 one minor slip · 3 a few unsupported · "
                    "2 several important ones unsupported · 1 mostly invented",
    "coverage":     "states the expected claims?  5 all · 4 most · 3 about half · 2 a few · 1 none",
    "relevance":    "answers the question asked (and handles false premises / ambiguity)?  "
                    "5 fully · 4 minor gap · 3 partly · 2 barely · 1 not at all",
    "depth":        "Analysis interprets rather than repeats?  5 causes, trade-offs, limits · 4 mostly · "
                    "3 half restated · 2 reworded list · 1 none or filler",
}


def label_id(case_id: str, report: str) -> str:
    return hashlib.sha256(f"{case_id}\n{report}".encode()).hexdigest()[:16]


def split_for(lid: str) -> str:
    """Stable split: the same report always lands in the same split."""
    return "dev" if int(lid[:8], 16) / 0xFFFFFFFF < DEV_SHARE else "test"


def load_labels(path: Path | None = None) -> list[dict]:
    path = path or config.LABELS_PATH
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def ask(prompt: str, valid: set[str], read=input) -> str:
    while True:
        answer = read(prompt).strip().lower()
        if answer in valid:
            return answer
        print(f"  please answer one of: {', '.join(sorted(valid))}")


def show(result: dict, case, out=print) -> None:
    out("\n" + "═" * 80)
    out(f"CASE {result['case_id']}  ·  {result['query']}")
    if case and case.notes:
        out(f"Notes: {case.notes}")
    if case and case.must_include:
        out("Expected claims:\n" + "\n".join(f"  • {c}" for c in case.must_include))
    if case and case.must_not_include:
        out("Must NOT assert:\n" + "\n".join(f"  ✗ {c}" for c in case.must_not_include))
    out("─" * 80)
    out(result["report"])
    out("─" * 80)


def show_sources(result: dict, out=print) -> None:
    for r in result["search_results"]:
        out(f"\n[{r.get('title')}] {r.get('url')}")
        out(textwrap.fill(r.get("content") or "", 100, initial_indent="  ", subsequent_indent="  "))


def label_results(results: list[dict], source: str, path: Path | None = None, read=input, out=print) -> int:
    path = path or config.LABELS_PATH
    cases = {c.id: c for c in load_cases()}
    done = {l["id"] for l in load_labels(path)}
    todo = [r for r in results if not r.get("error") and label_id(r["case_id"], r["report"]) not in done]
    out(f"{len(todo)} reports to label ({len(results) - len(todo)} already labelled or failed).")

    written = 0
    for n, r in enumerate(todo, 1):
        case = cases.get(r["case_id"])
        show(r, case, out)
        action = ask(f"[{n}/{len(todo)}] Enter to label · s sources · k skip · q quit: ", {"", "s", "k", "q"}, read)
        if action == "q":
            break
        if action == "k":
            continue
        if action == "s":
            show_sources(r, out)

        labels = {}
        for d in DIMENSIONS:
            out(f"\n{d}: {RUBRIC[d]}")
            labels[d] = int(ask(f"  {d} (1-5): ", {"1", "2", "3", "4", "5"}, read))
        acceptable = ask("Good enough to show a user as is? (y/n): ", {"y", "n"}, read) == "y"
        comment = read("Comment (optional): ").strip()

        lid = label_id(r["case_id"], r["report"])
        record = {
            "id": lid, "split": split_for(lid), "case_id": r["case_id"], "query": r["query"],
            "report": r["report"], "search_results": r["search_results"],
            "facts": r["facts"],
            "must_include": case.must_include if case else [],
            "must_not_include": case.must_not_include if case else [],
            "labels": labels, "acceptable": acceptable, "comment": comment,
            "source_run": source, "labeled_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
        written += 1
    out(f"\nSaved {written} labels to {path}")
    return written


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("runs", nargs="+", help="run folders containing results.jsonl")
    args = p.parse_args(argv)
    for run in args.runs:
        lines = Path(run, "results.jsonl").read_text(encoding="utf-8").splitlines()
        label_results([json.loads(l) for l in lines if l.strip()], source=Path(run).name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
