from langchain_groq import ChatGroq

from agents.models import FAST_MODEL
from state import ResearchState

WRITER_PROMPT = """
Write a well-structured research report in Markdown about: "{query}"

Facts gathered from web searches:
{facts}

Use only these facts. Do not add findings, numbers or sources that are not in them.
If they do not answer the question, or do not mention the person, organization or document
it asks about, say so clearly in the Executive Summary and do not guess the answer.
If the question rests on something the facts contradict, correct it.

{revision_instruction}

Your report must follow this exact structure:
## Executive Summary
2-3 sentences summarizing the key finding.

## Key Findings
Bullet points covering the most important facts.

## Analysis
2-3 paragraphs with deeper interpretation.

## References
List the sources mentioned in the facts, or write "No relevant sources were found."

Write the full report now. No preamble, start directly with ## Executive Summary.
"""


def writer(state: ResearchState) -> dict:
    llm = ChatGroq(model=FAST_MODEL, temperature=0.3)

    revision_instruction = ""
    if state.get("feedback"):
        revision_instruction = (
            f"IMPORTANT — This is revision #{state['revision'] + 1}. "
            f"The previous draft was rejected. Fix these issues: {state['feedback']}"
        )

    facts_text = "\n".join(f"- {f}" for f in state["synthesized_facts"])
    response = llm.invoke(WRITER_PROMPT.format(
        query=state["query"],
        facts=facts_text,
        revision_instruction=revision_instruction,
    ))

    return {
        "draft":    response.content.strip(),
        "revision": state.get("revision", 0) + 1,
        "grade":    "",          # new draft → not graded yet
        "feedback": "",
    }
