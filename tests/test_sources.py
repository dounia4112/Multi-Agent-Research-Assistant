"""Reference lists are built from the pages the searcher read, not from what the writer typed."""
from agents.synthesizer import NO_ANSWER_FACT
from sources import linked_report
from state import initial_state

PAGES = [
    {"url": "https://a.org/week", "title": "Examining the 4-Day Work Week: Separating Hype from Reality | A.org"},
    {"url": "https://b.org/x_(y)", "title": "Case Studies [2026]"},
    {"url": "https://c.org/unused", "title": "Something nobody cited"},
    {"url": "https://a.org/week", "title": "Duplicate of the first page"},
    {"url": "javascript:alert(1)", "title": "Case Studies [2026]"},
]


def report(draft, facts=("a fact",), pages=PAGES):
    return linked_report({**initial_state("q"), "draft": draft, "synthesized_facts": list(facts),
                          "search_results": pages})


def test_titles_become_links():
    # Non-breaking hyphens and a shortened title, as gpt-oss really writes them
    out = report("## Analysis\ntext\n\n## References\n- Examining the 4‑Day Work Week: Separating Hype\n- Made-up paper",
                 facts=["it works (Case Studies [2026])"])
    assert out.count("## References") == 1 and out.startswith("## Analysis\ntext")
    assert "Separating Hype from Reality | A.org](<https://a.org/week>)" in out
    assert r"[Case Studies \[2026\]](<https://b.org/x_(y)>)" in out
    assert "Made-up" not in out and "c.org" not in out and "javascript" not in out


def test_missing_reference_list_is_added():
    out = report("## Analysis\ncut off mid", facts=["fact (https://c.org/unused)"])
    assert out.endswith("## References\n- [Something nobody cited](<https://c.org/unused>)\n")


def test_every_page_is_listed_when_none_is_recognised():
    assert report("## Analysis\ntext").count("](<https://") == 3


def test_sections_after_the_references_are_kept():
    assert "## Notes\nkeep" in report("## References\n- x\n\n## Notes\nkeep")


def test_nothing_is_cited_when_nothing_answered():
    draft = "## References\nNo relevant sources were found."
    assert report(draft, facts=[NO_ANSWER_FACT]) == draft
    assert report(draft, pages=[]) == draft
