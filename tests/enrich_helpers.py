# tests/enrich_helpers.py
"""Shared fixtures for the enrichment tests."""
from __future__ import annotations

from spine.enrich.areas import AreaList

AREAS = AreaList(("ai", "homelab"), "- ai\n- homelab")


def valid_result(**overrides) -> dict:
    """A valid LLM answer for one enrichment call: the spec's §5.2 example with areas ["ai"],
    without `known` (set by code, not the LLM) and without `schema_version` (set by
    validate_result). Keyword arguments replace or add top-level keys. Every call returns a fresh
    dict, so a test may change it in place."""
    result = {
        "title": "Topic layer for the knowledge-pipeline",
        "areas": ["ai"],
        "topics": [
            {"raw": "ai/topic-layer", "role": "primary"},
            {"raw": "ai/hindsight", "role": "secondary"},
        ],
        "summary": "Prose, 150-400 words, chronological within the chat.",
        "decisions": [{"topic": "ai/topic-layer", "text": "Summaries live in git, no own database",
                       "supersedes": None}],
        "state_changes": [{"topic": "ai/hindsight", "before": "Knowledge Pages planned",
                           "after": "replaced by the wiki"}],
        "rejected": [{"topic": "ai/topic-layer", "option": "Trust level 2",
                      "reason": "violates never-better-than-source"}],
        "open_questions": ["How stable is topic normalisation?"],
        "hard_facts": [{"topic": "homelab/reranker", "kind": "port", "key": "llama.cpp reranker",
                        "value": "30009"}],
    }
    result.update(overrides)
    return result
