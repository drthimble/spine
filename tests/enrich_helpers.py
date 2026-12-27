# tests/enrich_helpers.py
"""Shared fixtures for the enrichment tests."""
from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from spine.enrich.schema import ENRICH_VERSION
from spine.enrich.store import EnrichStore, Enrichment
from spine.enrich.tags import TagList
from spine.log import EventLog, content_fingerprint

TAGS = TagList(("ai", "homelab"), "- ai\n- homelab")
# Nesting json.loads refuses with a RecursionError: how deep it goes depends on the stack, and
# 100,000 levels fit into that of GitHub's Linux and macOS machines.
DEEP_JSON = "[" * 2_000_000 + "]" * 2_000_000


def masked(text: str) -> str:
    """`text` with each number as N."""
    return re.sub(r"\d+", "N", text)


def deep_json_error() -> str:
    """What json.loads says about DEEP_JSON, masked: the wording is the interpreter's and differs
    between versions (3.14 reports the C stack it used, in kB, where 3.13 named the recursion
    limit)."""
    try:
        json.loads(DEEP_JSON)
    except RecursionError as exc:
        return masked(str(exc))
    raise AssertionError("json.loads took DEEP_JSON")


def stored_enrichments(db: str | Path) -> list[Enrichment]:
    """Every enrichment stored in the SSOT file `db`, ordered by document id ([] without the
    enrichments table)."""
    with closing(sqlite3.connect(db)) as con:
        if con.execute("SELECT 1 FROM sqlite_master WHERE name = 'enrichments'").fetchone() is None:
            return []
        ids = [r[0] for r in con.execute("SELECT document_id FROM enrichments ORDER BY document_id")]
    with closing(EnrichStore(db, readonly=True)) as store:
        return [store.get(document_id) for document_id in ids]


def valid_result(**overrides) -> dict:
    """A valid LLM answer for one enrichment call: the spec's §5.2 example with tags ["ai"],
    without `known` (set by code, not the LLM) and without `schema_version` (set by
    validate_result). Keyword arguments replace or add top-level keys. When `topics` is replaced
    but a list of records is not, the `topic` of each of its entries becomes the first `raw` of
    the new topics ("" without topics), so the result stays valid. Every call returns a fresh
    dict, so a test may change it in place."""
    result = {
        "title": "Topic layer for the knowledge-pipeline",
        "tags": ["ai"],
        "topics": [
            {"raw": "ai/topic-layer", "role": "primary"},
            {"raw": "ai/hindsight", "role": "secondary"},
        ],
        "summary": "Prose, 150-400 words, chronological within the chat.",
        "user_questions": ["Where should the summaries live?"],
        "decisions": [{"topic": "ai/topic-layer", "text": "Summaries live in git, no own database",
                       "supersedes": None}],
        "state_changes": [{"topic": "ai/hindsight", "before": "Knowledge Pages planned",
                           "after": "replaced by the wiki"}],
        "rejected": [{"topic": "ai/topic-layer", "option": "Trust level 2",
                      "reason": "violates never-better-than-source"}],
        "open_questions": ["How stable is topic normalisation?"],
        "hard_facts": [{"topic": "ai/hindsight", "kind": "port", "key": "llama.cpp reranker",
                        "value": "30009", "scope": "mini", "status": "confirmed",
                        "origin": "observed"}],
    }
    result.update(overrides)
    topics = overrides.get("topics")
    if isinstance(topics, list):     # malformed topics (error tests) fail before the records
        raws = [t["raw"] for t in topics if isinstance(t, dict) and "raw" in t]
        for key in ("decisions", "state_changes", "rejected", "hard_facts"):
            if key not in overrides:
                for record in result[key]:
                    record["topic"] = raws[0] if raws else ""
    return result


def put_enrichment(db: str | Path, log: EventLog, document_id: str, *,
                   tags: tuple[str, ...] = ("ai",), title: str = "T",
                   version: int = ENRICH_VERSION, content_fp: str | None = None,
                   topics: tuple[str, ...] = (),
                   chat_date: str = "2026-06-06T00:00:00+00:00",
                   hard_facts: list[dict] | None = None) -> Enrichment:
    """Store an enrichment of `document_id` in the SSOT file `db` as `spine enrich` would, current
    unless told otherwise: the chat's content fingerprint of today (or `content_fp`) and
    `version`. Its result has exactly `tags` and `topics` (raw labels, the first one primary,
    none known; the records file under the first one, "" without topics), and `hard_facts` when
    given (else valid_result's); it is not run through validate_result, which would add the
    tags of the topics."""
    if content_fp is None:
        content_fp = content_fingerprint(log.event_ids_for_document(document_id))
    raws = [{"raw": raw, "role": "primary" if i == 0 else "secondary", "known": False}
            for i, raw in enumerate(topics)]
    enrichment = Enrichment(
        document_id=document_id, content_fp=content_fp, enrich_version=version,
        chat_date=chat_date, model="fake-model",
        enriched_at="2026-11-11T00:00:00+00:00", parts=1, input_tokens=100, output_tokens=10,
        seconds=1.0, result=valid_result(tags=list(tags), title=title, topics=raws,
                                         **({} if hard_facts is None
                                            else {"hard_facts": hard_facts})))
    store = EnrichStore(db)
    try:
        store.put(enrichment)
    finally:
        store.close()
    return enrichment
