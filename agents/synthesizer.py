import logging
from typing import List

from langchain_groq import ChatGroq
from pydantic import BaseModel, Field

from agents.models import SMART_MODEL
from state import ResearchState

logger = logging.getLogger(__name__)

SYNTH_PROMPT = """
You are a research analyst. Given these search results about "{query}",
extract a list of unique, factual claims. Remove duplicates.
Mention the source (title or URL) a claim comes from where possible.
Only include claims that help answer the question, and never attribute a claim to a
person, organization or document that the source itself does not name.
If the search results do not answer the question, return an empty list.

Search results:
{results_text}
"""

NO_RESULTS_FACT = "No web search results were found for this query."
NO_ANSWER_FACT = "The web search results contain no information that answers this query."


class Facts(BaseModel):
    facts: List[str] = Field(description="Unique factual claims taken from the search results")


def synthesizer(state: ResearchState) -> dict:
    results = state["search_results"]
    if not results:
        return {"synthesized_facts": [NO_RESULTS_FACT]}

    results_text = "\n\n".join(
        f"[{r['title']}] ({r['url']})\n{r['content']}" for r in results
    )

    llm = ChatGroq(model=SMART_MODEL, temperature=0)

    try:
        parsed = llm.with_structured_output(Facts, method="json_schema").invoke(SYNTH_PROMPT.format(
            query=state["query"],
            results_text=results_text[:8000],
        ))
    except Exception:
        # The call itself failed: use the raw snippets so the writer still has material
        logger.exception("Synthesizer failed, falling back to raw snippets")
        facts = [f"{r['content']} ({r['url']})" for r in results if r.get("content")]
        return {"synthesized_facts": facts or [NO_RESULTS_FACT]}

    # An empty list is an answer, not a failure: nothing relevant was found. Passing the raw
    # snippets on here made the writer present unrelated pages as the answer.
    facts = [f.strip() for f in parsed.facts if f.strip()]
    return {"synthesized_facts": facts or [NO_ANSWER_FACT]}
