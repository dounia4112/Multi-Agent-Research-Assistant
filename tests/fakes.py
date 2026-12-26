"""Fakes for ChatGroq and TavilyClient, shared by the offline tests."""
from types import SimpleNamespace


class FakeLLM:
    """Stands in for ChatGroq. `structured` maps a schema class name to a result (or an Exception)."""

    def __init__(self, structured=None, text="## Executive Summary\nok"):
        self.structured = structured or {}
        self.text = text

    def __call__(self, *args, **kwargs):   # used as the ChatGroq constructor
        return self

    def with_structured_output(self, schema, **kwargs):
        result = self.structured[schema.__name__]
        if callable(result) and not isinstance(result, Exception):
            return SimpleNamespace(invoke=lambda prompt: result())

        def invoke(prompt):
            if isinstance(result, Exception):
                raise result
            return result
        return SimpleNamespace(invoke=invoke)

    def invoke(self, prompt):
        return SimpleNamespace(content=self.text)


class FakeTavily:
    def __init__(self, api_key=None):
        pass

    def search(self, query, max_results=2):
        return {"results": [{"url": f"https://example.com/{query}", "title": query, "content": f"About {query}"}]}
