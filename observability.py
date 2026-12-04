"""Optional Langfuse tracing.

Each pipeline run becomes one Langfuse trace: a span per agent step and per
supervisor decision, a generation (with token usage) per LLM call, and the
grader's verdict attached as scores. Without Langfuse keys everything here is
a no-op, so the app runs the same with or without it.
"""
import logging
import os

from langfuse import get_client

logger = logging.getLogger(__name__)

TRACE_NAME = "research"


def is_enabled() -> bool:
    return bool(os.environ.get("LANGFUSE_PUBLIC_KEY") and os.environ.get("LANGFUSE_SECRET_KEY"))


class RunTrace:
    """One pipeline run. Callers never need to check whether Langfuse is configured."""

    def __init__(self, source: str):
        self.source = source            # "api", "streamlit" or "cli", shown as a trace tag
        self.trace_id = None
        self.callbacks = []

        if not is_enabled():
            return
        try:
            # Imported here so a missing integration package disables tracing instead of crashing the app
            from langfuse.langchain import CallbackHandler

            # Choosing the trace id up front lets us attach scores once the run is over
            self.trace_id = get_client().create_trace_id()
            # Naming the key stops Langfuse from skipping spans when several clients exist
            self.callbacks = [CallbackHandler(public_key=os.environ["LANGFUSE_PUBLIC_KEY"],
                                              trace_context={"trace_id": self.trace_id})]
        except Exception:
            logger.exception("Langfuse unavailable, this run is not traced")
            self.trace_id, self.callbacks = None, []

    def config(self) -> dict:
        """LangGraph config: the handler is inherited by every node and LLM call."""
        if not self.callbacks:
            return {}
        return {
            "callbacks": self.callbacks,
            "run_name":  TRACE_NAME,
            "metadata":  {"langfuse_trace_name": TRACE_NAME, "langfuse_tags": [self.source]},
        }

    def finish(self, state) -> None:
        """Record the grader's verdict as scores, so quality can be charted next to cost and latency."""
        if not self.trace_id:
            return
        try:
            client = get_client()
            client.create_score(trace_id=self.trace_id, name="grade", value=state["grade"] or "none",
                                data_type="CATEGORICAL", comment=state["feedback"] or None)
            client.create_score(trace_id=self.trace_id, name="revisions", value=state["revision"],
                                data_type="NUMERIC")
            # 0 means the grader call itself failed, which would skew the average
            if state["score"] > 0:
                client.create_score(trace_id=self.trace_id, name="grader_score", value=state["score"],
                                    data_type="NUMERIC")
        except Exception:
            logger.exception("Could not send scores to Langfuse")
