"""Give a finished report a reference list with real links.

The writer often names its sources by title only, and an LLM can mistype a URL. The searcher
knows the exact address of every page, so the reference list is built from those instead.
"""
import re
from urllib.parse import urlsplit

from agents.synthesizer import NO_ANSWER_FACT, NO_RESULTS_FACT
from state import ResearchState

REFERENCES = re.compile(r"^#{1,3}[ \t]*\**(?:References|Sources)\**:?[ \t]*$.*?(?=^#{1,3}[ \t]|\Z)",
                        re.MULTILINE | re.DOTALL | re.IGNORECASE)
SAFE_URL = re.compile(r"https?://[^\s<>]+")
TITLE_START = 30   # writers shorten long titles, so the first characters are enough to match


def _plain(text: str) -> str:
    """Lowercase words only: LLMs swap hyphens, quotes and spaces for lookalikes."""
    return " ".join(re.findall(r"\w+", text.lower()))


def _pages(state: ResearchState) -> list[dict]:
    pages = {}
    for r in state["search_results"]:
        url = (r.get("url") or "").strip()
        if SAFE_URL.fullmatch(url):
            title = " ".join((r.get("title") or "").split())
            pages.setdefault(url, {"url": url, "title": title or urlsplit(url).netloc})
    return list(pages.values())


def cited_pages(state: ResearchState) -> list[dict]:
    """The pages the facts or the report mention, or every page read if none can be recognised."""
    if state["synthesized_facts"] in ([NO_ANSWER_FACT], [NO_RESULTS_FACT]):
        return []
    text = "\n".join([*state["synthesized_facts"], state["draft"]])
    plain = _plain(text)
    pages = _pages(state)
    cited = [p for p in pages
             if p["url"] in text or (start := _plain(p["title"])[:TITLE_START]) and start in plain]
    return cited or pages


def linked_report(state: ResearchState) -> str:
    """The draft with its reference list replaced by links to the pages that were read."""
    pages = cited_pages(state)
    if not pages:
        return state["draft"]
    links = "\n".join("- [{}](<{}>)".format(re.sub(r"([\\\[\]<>*_`])", r"\\\1", p["title"]), p["url"])
                      for p in pages)
    body = REFERENCES.sub("", state["draft"]).rstrip()
    return f"{body}\n\n## References\n{links}\n"
