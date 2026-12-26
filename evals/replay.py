"""Record Tavily searches once per golden case, then replay them in every eval run.

The web changes daily, so live search would make eval scores move for reasons that
have nothing to do with a prompt or model change. A cassette freezes what the web
searcher saw: evals/cassettes/<case id>.json maps each sub-task to its results.

When a prompt or model change makes the planner write a sub-task that was never
recorded, replay serves the closest recorded search (by word overlap) and counts
it as a miss. Many misses mean the cassettes should be recorded again.
"""
import json
import os
import re
from datetime import datetime, timezone

from tavily import TavilyClient as RealTavilyClient

from evals import config


class MissingCassette(RuntimeError):
    pass


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def similarity(a: str, b: str) -> float:
    wa, wb = _words(a), _words(b)
    return len(wa & wb) / len(wa | wb) if wa | wb else 0.0


class Cassette:
    """mode: "replay" (never touches the web), "record" (record searches not seen yet)
    or "rerecord" (forget earlier recordings for this case and record again)."""

    def __init__(self, case_id: str, mode: str = "replay", directory=None):
        if mode not in ("replay", "record", "rerecord"):
            raise ValueError(f"unknown cassette mode {mode!r}")
        self.case_id, self.mode = case_id, mode
        self.path = (directory or config.CASSETTES_DIR) / f"{case_id}.json"
        self.searches: dict[str, dict] = {}
        self.misses: list[dict] = []      # sub-tasks served by a nearest match
        self.recorded: list[str] = []     # sub-tasks fetched from the web in this run

        if self.path.exists() and mode != "rerecord":
            self.searches = json.loads(self.path.read_text(encoding="utf-8"))["searches"]
        elif mode == "replay":
            raise MissingCassette(
                f"No cassette for case {case_id!r}. Record it with a Tavily key:\n"
                f"    python -m evals.run --record --cases {case_id}")

    def search(self, query: str, max_results: int = 2) -> dict:
        if query in self.searches:
            return self.searches[query]

        if self.mode in ("record", "rerecord"):
            raw = RealTavilyClient(api_key=os.environ["TAVILY_API_KEY"]).search(query, max_results=max_results)
            # Keep only what the web searcher reads, so cassettes stay small and diffable
            self.searches[query] = {"results": [
                {"url": r.get("url"), "title": r.get("title"), "content": r.get("content")}
                for r in raw.get("results", [])
            ]}
            self.recorded.append(query)
            return self.searches[query]

        if not self.searches:
            return {"results": []}
        nearest = max(self.searches, key=lambda recorded: similarity(query, recorded))
        self.misses.append({"sub_task": query, "served": nearest,
                            "similarity": round(similarity(query, nearest), 2)})
        return self.searches[nearest]

    def client(self, api_key=None):
        """Stands in for the TavilyClient constructor used by agents.web_searcher."""
        return self

    def save(self) -> None:
        if not self.recorded and self.mode != "rerecord":
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({
            "case_id":     self.case_id,
            "recorded_at": datetime.now(timezone.utc).date().isoformat(),
            "searches":    self.searches,
        }, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
