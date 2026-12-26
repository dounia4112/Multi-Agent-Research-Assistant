"""Deterministic checks: free, instant, and the same answer every time."""
import re

from agents.synthesizer import NO_ANSWER_FACT, NO_RESULTS_FACT

REQUIRED_SECTIONS = ["Executive Summary", "Key Findings", "Analysis", "References"]
MIN_SUB_TASKS, MAX_SUB_TASKS = 3, 5
MIN_WORDS = 150
MIN_WORDS_NOTHING_FOUND = 60

URL_RE = re.compile(r"https?://[^\s<>()\[\]\"'`]+")


def normalize_url(url: str) -> str:
    url = url.strip().rstrip(".,;:!?*_")
    url = re.sub(r"(…|\.\.\.)$", "", url)           # the writer sometimes shortens links
    url = re.sub(r"^https?://(www\.)?", "", url, flags=re.I)
    host, _, path = url.partition("/")
    return f"{host.lower()}/{path}".rstrip("/")


def _shortened_from(cited: str, known: set[str]) -> bool:
    """True when a cited URL is a cut-down version of a real result URL (same site, path prefix)."""
    host, _, path = cited.partition("/")
    for k in known:
        k_host, _, k_path = k.partition("/")
        if host in k_host and k_path.startswith(path):
            return True
    return False


def cited_urls(text: str) -> list[str]:
    return list(dict.fromkeys(URL_RE.findall(text)))


def sections(draft: str) -> dict[str, str]:
    """Body text of each `## Heading` in the draft, keyed by heading."""
    parts = re.split(r"^##\s+(.+?)\s*$", draft, flags=re.M)
    return {parts[i].strip().lower(): parts[i + 1].strip() for i in range(1, len(parts) - 1, 2)}


def check_sections(draft: str) -> tuple[bool, str]:
    found = sections(draft)
    missing = [s for s in REQUIRED_SECTIONS if s.lower() not in found]
    empty = [s for s in REQUIRED_SECTIONS if s.lower() in found and not found[s.lower()]]
    order = [h for h in found if h in {s.lower() for s in REQUIRED_SECTIONS}]
    in_order = order == [s.lower() for s in REQUIRED_SECTIONS if s.lower() in found]
    problems = ([f"missing: {', '.join(missing)}"] if missing else []) + \
               ([f"empty: {', '.join(empty)}"] if empty else []) + \
               ([] if in_order else ["sections out of order"])
    return not problems, "; ".join(problems) or "all 4 sections present"


def check_citations(draft: str, search_results: list[dict]) -> tuple[bool, str]:
    """Every URL in the report must come from the search results: anything else was made up.

    A link cut down from a real result URL (e.g. "https://site.com/…") is a broken link, not an
    invented source: it is reported but does not fail the check.
    """
    known = {normalize_url(r["url"]) for r in search_results if r.get("url")}
    urls = cited_urls(draft)
    unknown = [u for u in urls if normalize_url(u) not in known]
    shortened = [u for u in unknown if _shortened_from(normalize_url(u), known)]
    invented = [u for u in unknown if u not in shortened]
    note = f"; {len(shortened)} shortened (broken) links" if shortened else ""
    if invented:
        return False, f"{len(invented)}/{len(urls)} cited URLs not in search results: {', '.join(invented[:3])}{note}"
    return True, f"{len(urls)} cited URLs, all from search results{note}"


def check_plan(sub_tasks: list[str]) -> tuple[bool, str]:
    n = len(sub_tasks)
    ok = MIN_SUB_TASKS <= n <= MAX_SUB_TASKS
    return ok, f"{n} sub-tasks" + ("" if ok else f" (expected {MIN_SUB_TASKS}-{MAX_SUB_TASKS}; planner may have failed)")


def check_length(draft: str, facts: list[str] = ()) -> tuple[bool, str]:
    """Catch truncated or empty reports. "Nothing was found" is rightly short, so it needs less."""
    nothing_found = list(facts) in ([NO_ANSWER_FACT], [NO_RESULTS_FACT])
    minimum = MIN_WORDS_NOTHING_FOUND if nothing_found else MIN_WORDS
    words = len(draft.split())
    return words >= minimum, f"{words} words" + ("" if words >= minimum else f" (minimum {minimum})")


def run_checks(state: dict) -> dict[str, dict]:
    draft = state.get("draft", "")
    results = {
        "sections":  check_sections(draft),
        "citations": check_citations(draft, state.get("search_results", [])),
        "plan":      check_plan(state.get("sub_tasks", [])),
        "length":    check_length(draft, state.get("synthesized_facts", [])),
    }
    return {name: {"passed": ok, "detail": detail} for name, (ok, detail) in results.items()}


def run_stats(state: dict) -> dict:
    """Numbers worth watching that are not pass/fail."""
    return {
        "sub_tasks":    len(state.get("sub_tasks", [])),
        "results":      len(state.get("search_results", [])),
        "facts":        len(state.get("synthesized_facts", [])),
        "cited_urls":   len(cited_urls(state.get("draft", ""))),
        "words":        len(state.get("draft", "").split()),
        "revisions":    state.get("revision", 0),
        "grader_score": state.get("score", 0),
    }
