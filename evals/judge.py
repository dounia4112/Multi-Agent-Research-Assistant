"""LLM-as-judge: one structured call per report scores every dimension, reasoning before each score.

One call rather than one per dimension keeps a full run inside Groq's free tier
(100 requests per model per day).

Dimensions (1-5)
    faithfulness  claims are supported by the search results the pipeline actually saw
    coverage      the report states the case's must_include claims (scored per claim)
    relevance     the report answers the question asked, including false premises and ambiguity
    depth         the Analysis section interprets, rather than repeats, the findings

Plus two judge-based checks: no must_not_include claim is asserted, and (optional, --pairwise)
a preference between the baseline report and the candidate report.

Calls are cached on disk by (model, prompt), so re-scoring unchanged reports is free.
"""
import hashlib
import json
import logging
import re
import time
from typing import Literal

from langchain_groq import ChatGroq
from pydantic import BaseModel, Field

from evals import config
from evals.config import JUDGE_MODEL

logger = logging.getLogger(__name__)

SOURCES_CHARS = 8000   # same budget the synthesizer gets
REPORT_CHARS  = 8000
ATTEMPTS      = 6      # tries per judge call (rate limits included)
SLEEP         = time.sleep
MAX_OUTPUT_TOKENS = 2048   # a full assessment is ~400-800 tokens

# ── Schemas ───────────────────────────────────────────────────────────

class ClaimVerdict(BaseModel):
    index: int = Field(description="Number of the claim in the list")
    verdict: Literal["yes", "partial", "no"] = Field(description="Does the report state this claim?")


class ForbiddenVerdict(BaseModel):
    index: int = Field(description="Number of the claim in the list")
    asserted: bool = Field(description="True if the report asserts this claim as true")


class Assessment(BaseModel):
    """Fields are in the order the judge should think: evidence and reasoning before each score."""
    unsupported_claims: list[str] = Field(default_factory=list,
        description="Factual claims in the report that the search results do not support or that contradict them")
    faithfulness_reasoning: str = Field(description="Short justification for the faithfulness score")
    faithfulness: int = Field(ge=1, le=5, description="Faithfulness score, 1-5, using the rubric")
    required: list[ClaimVerdict] = Field(default_factory=list, description="One verdict per required claim")
    forbidden: list[ForbiddenVerdict] = Field(default_factory=list, description="One verdict per forbidden claim")
    relevance_reasoning: str = Field(description="Short justification for the relevance score")
    relevance: int = Field(ge=1, le=5, description="Relevance score, 1-5, using the rubric")
    depth_reasoning: str = Field(description="Short justification for the depth score")
    depth: int = Field(ge=1, le=5, description="Depth score, 1-5, using the rubric")


class Preference(BaseModel):
    reasoning: str = Field(description="Short comparison, written before choosing")
    winner: Literal["A", "B", "tie"]


# ── Prompts ───────────────────────────────────────────────────────────

ASSESS_PROMPT = """You are grading a research report that was written from the web search results below.
Assess four things, writing your reasoning before each score.

1. FAITHFULNESS. List every factual claim in the report that the search results do not
   support or that contradicts them. Ignore headings, transitions and opinions clearly framed
   as interpretation. Uncontroversial background facts count as supported.
   5: every factual claim is supported by the search results
   4: one minor detail is unsupported; everything important is supported
   3: a few claims are unsupported, but the core of the report is supported
   2: several important claims are unsupported or contradict the sources
   1: the report is mostly unsupported or invented

2. CLAIMS. For each required claim, does the report state it? "yes" if clearly stated in any
   wording, "partial" if only part of it or only vaguely, "no" if absent.
   For each forbidden claim, does the report assert it as true? Mentioning a claim only to
   refute it is NOT asserting it. Give a verdict for every claim, using its number as the index.

3. RELEVANCE: how well the report answers the question asked.
   5: directly and completely answers every part of the question; corrects a false premise or
      addresses ambiguity if there is one; says so plainly if no reliable information exists
   4: answers the question well but misses a minor part or angle
   3: partly answers it, or buries the answer in loosely related material
   2: mostly about something adjacent; the actual question is barely addressed
   1: does not answer the question, or accepts a false premise and builds on it

4. DEPTH of the Analysis section.
   5: explains causes, trade-offs, implications and the limits of the evidence, and connects
      findings to each other rather than restating them
   4: real interpretation with a few shallow spots
   3: some interpretation, but much of it restates the Key Findings
   2: mostly a reworded list of findings
   1: no analysis, or analysis that is generic filler

Question: {query}

Required claims:
{required}

Forbidden claims:
{forbidden}

Search results:
{sources}

Report:
{report}
"""

PAIRWISE_PROMPT = """You are comparing two research reports that answer the same question.

Prefer the report that is more accurate and faithful to evidence, answers the question
more completely and directly, and offers more useful analysis. Do not prefer a report
for being longer. Answer "tie" if neither is clearly better.

Question: {query}

Report A:
{a}

Report B:
{b}
"""

PROMPTS = [ASSESS_PROMPT, PAIRWISE_PROMPT]


def fingerprint() -> str:
    """Changes whenever the judge model or a judge prompt changes."""
    return hashlib.sha256((JUDGE_MODEL + "".join(PROMPTS)).encode()).hexdigest()[:12]


# ── Calls ─────────────────────────────────────────────────────────────

class JudgeError(RuntimeError):
    pass


def _retry_delay(exc: Exception, attempt: int) -> float:
    """Seconds to wait before the next attempt. A rate limit (429, e.g. Groq's output-tokens-
    per-minute cap) needs a real pause; a malformed tool call can be retried at once."""
    text = str(exc)
    if "429" not in text and "rate_limit" not in text:
        return 0.0
    if m := re.search(r"try again in (?:(\d+)m)?([\d.]+)s", text):
        return int(m.group(1) or 0) * 60 + float(m.group(2)) + 1
    return min(60.0, 10.0 * attempt)


def _call(schema: type[BaseModel], prompt: str, use_cache: bool = True, validate=None) -> BaseModel:
    """One judge call. `validate(result)` may raise ValueError to reject an incomplete answer,
    which is then retried like a failed call and never cached."""
    key = hashlib.sha256(f"{JUDGE_MODEL}\n{schema.__name__}\n{prompt}".encode()).hexdigest()
    path = config.CACHE_DIR / "judge" / f"{key}.json"
    if use_cache and path.exists():
        cached = schema.model_validate_json(path.read_text(encoding="utf-8"))
        try:
            if validate:
                validate(cached)
            return cached
        except ValueError:
            pass        # an incomplete answer cached before validation existed: ask again

    # Without max_tokens, Groq counts the model's whole output allowance against the
    # tokens-per-minute limit and rejects the call as "Request too large".
    llm = ChatGroq(model=JUDGE_MODEL, temperature=0, max_retries=2, max_tokens=MAX_OUTPUT_TOKENS)
    for attempt in range(1, ATTEMPTS + 1):
        try:
            result = llm.with_structured_output(schema).invoke(prompt)
            if validate:
                validate(result)
            break
        except Exception as exc:
            if attempt == ATTEMPTS:
                raise JudgeError(f"{schema.__name__} judge failed after {ATTEMPTS} attempts: {exc}") from exc
            delay = _retry_delay(exc, attempt)
            logger.warning("%s judge attempt %d failed, retrying in %.0fs: %s",
                           schema.__name__, attempt, delay, str(exc)[:160])
            SLEEP(delay)

    if use_cache:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(result.model_dump_json(), encoding="utf-8")
    return result


def format_sources(search_results: list[dict]) -> str:
    text = "\n\n".join(f"[{r.get('title')}] ({r.get('url')})\n{r.get('content')}" for r in search_results)
    return text[:SOURCES_CHARS] or "(no search results)"


def _numbered(claims: list[str]) -> str:
    return "\n".join(f"{i}. {c}" for i, c in enumerate(claims)) or "(none)"


def _check_complete(r: Assessment, must_include, must_not_include) -> None:
    """A verdict missing for some claim would silently count as "no": ask again instead."""
    if {v.index for v in r.required} < set(range(len(must_include))) or \
       {v.index for v in r.forbidden} < set(range(len(must_not_include))):
        raise ValueError("assessment is missing verdicts for some claims")


def coverage_from(r: Assessment, must_include: list[str], must_not_include: list[str]) -> dict:
    """Coverage = share of required claims stated (partial counts half), mapped onto 1-5."""
    verdicts = {v.index: v.verdict for v in r.required}
    asserted = {v.index for v in r.forbidden if v.asserted}
    points = [{"yes": 1.0, "partial": 0.5}.get(verdicts.get(i, "no"), 0.0) for i in range(len(must_include))]
    share = sum(points) / len(points) if points else None
    return {
        "score":   round(1 + 4 * share) if share is not None else None,
        "share":   share,
        "missing": [c for i, c in enumerate(must_include) if verdicts.get(i, "no") == "no"],
        "forbidden_asserted": [c for i, c in enumerate(must_not_include) if i in asserted],
    }


def judge_report(query: str, report: str, search_results: list[dict],
                 must_include=(), must_not_include=(), **kw) -> dict:
    """Every dimension for one report, from a single call. If the call fails, each
    dimension gets an `error` instead of a score."""
    must_include, must_not_include = list(must_include), list(must_not_include)
    try:
        r = _call(Assessment, ASSESS_PROMPT.format(
            query=query, required=_numbered(must_include), forbidden=_numbered(must_not_include),
            sources=format_sources(search_results), report=report[:REPORT_CHARS]),
            validate=lambda r: _check_complete(r, must_include, must_not_include), **kw)
    except JudgeError as exc:
        logger.error("%s", exc)
        return {d: {"score": None, "error": str(exc)} for d in config.DIMENSIONS}
    return {
        "faithfulness": {"score": r.faithfulness, "reasoning": r.faithfulness_reasoning,
                         "unsupported_claims": r.unsupported_claims},
        "coverage":     coverage_from(r, must_include, must_not_include),
        "relevance":    {"score": r.relevance, "reasoning": r.relevance_reasoning},
        "depth":        {"score": r.depth, "reasoning": r.depth_reasoning},
    }


def judge_pairwise(query: str, baseline: str, candidate: str, **kw) -> str:
    """Ask twice with the reports swapped; only a consistent preference counts.

    Returns "candidate", "baseline" or "tie".
    """
    if baseline.strip() == candidate.strip():
        return "tie"
    first = _call(Preference, PAIRWISE_PROMPT.format(query=query, a=baseline[:REPORT_CHARS],
                                                     b=candidate[:REPORT_CHARS]), **kw).winner
    second = _call(Preference, PAIRWISE_PROMPT.format(query=query, a=candidate[:REPORT_CHARS],
                                                      b=baseline[:REPORT_CHARS]), **kw).winner
    as_candidate = {("B", "A"): "candidate", ("A", "B"): "baseline"}
    return as_candidate.get((first, second), "tie")
