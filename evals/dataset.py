"""The golden dataset: one JSON object per line in evals/datasets/golden.jsonl.

Fields
    id                unique, stable slug (also names the cassette file)
    query             the research question
    tags              free-form labels used for filtering and per-tag scores
    must_include      claims a good report states (judged for coverage)
    must_not_include  claims a report must not assert (wrong facts, false premises, made-up findings)
    critical          a critical case that fails any check fails the whole eval
    notes             guidance for whoever labels reports of this case
"""
import json
from dataclasses import dataclass, field
from pathlib import Path

from evals import config


@dataclass
class Case:
    id: str
    query: str
    tags: list[str] = field(default_factory=list)
    must_include: list[str] = field(default_factory=list)
    must_not_include: list[str] = field(default_factory=list)
    critical: bool = False
    notes: str = ""


def load_cases(path: Path | None = None, ids: list[str] | None = None,
               tags: list[str] | None = None, limit: int | None = None) -> list[Case]:
    path = path or config.DATASET_PATH
    cases, seen = [], set()
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            case = Case(**json.loads(line))
        except (TypeError, json.JSONDecodeError) as exc:
            raise ValueError(f"{path.name} line {n}: {exc}") from exc
        if case.id in seen:
            raise ValueError(f"{path.name} line {n}: duplicate id {case.id!r}")
        seen.add(case.id)
        cases.append(case)

    if ids:
        unknown = set(ids) - seen
        if unknown:
            raise ValueError(f"unknown case ids: {', '.join(sorted(unknown))}")
        cases = [c for c in cases if c.id in ids]
    if tags:
        cases = [c for c in cases if set(tags) & set(c.tags)]
    return cases[:limit] if limit else cases
