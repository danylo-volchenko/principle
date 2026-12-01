"""Token/byte/file benchmark: graph context pack versus naive file baseline."""

from __future__ import annotations

from typing import Any

from .query import QueryEngine, estimate_tokens


def _pack_sizes(files: list[dict[str, Any]], snippets: list[dict[str, Any]]) -> dict[str, Any]:
    text = "\n".join(snippet["text"] for snippet in snippets)
    return {
        "tokens": sum(item["tokens"] for item in files),
        "bytes": len(text.encode("utf-8")),
        "files": len(files),
    }


def benchmark(engine: QueryEngine, task: str, budget: int = 4000) -> dict[str, Any]:
    """Return graph and baseline cost for one task.

    The graph side is the bounded context pack; the baseline is the full text
    of keyword-matching files (capped inside :meth:`QueryEngine.context`).
    """

    context = engine.context(task=task, budget=budget)
    graph = _pack_sizes(context["files"], context["snippets"])
    baseline_tokens = context["baseline_tokens"]
    baseline_files = context["baseline_files"]
    baseline_bytes = sum(item["bytes"] for item in baseline_files)
    baseline = {
        "tokens": baseline_tokens,
        "bytes": baseline_bytes,
        "files": len(baseline_files),
    }
    reduction = 0.0
    if baseline_tokens:
        reduction = round((baseline_tokens - graph["tokens"]) / baseline_tokens * 100, 2)
    return {
        "task": task,
        "budget": budget,
        "graph": graph,
        "baseline": baseline,
        "reduction_pct": reduction,
        "files": [
            {
                "path": item["path"],
                "repo": item["repo"],
                "tokens": item["tokens"],
            }
            for item in context["files"]
        ],
        "baseline_files": [
            {
                "path": item["path"],
                "repo": item["repo"],
                "tokens": item["tokens"],
                "bytes": item["bytes"],
            }
            for item in baseline_files
        ],
        "estimated_tokens": context["estimated_tokens"],
        "baseline_token_estimate": baseline_tokens,
    }
