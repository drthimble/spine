from __future__ import annotations

from spine.facts.store import Fact

_ORIGINS = ("observed", "user")


def candidates_of(result: dict, *, document_id: str, chat_date: str) -> list[Fact]:
    """The hard facts of an enrichment `result` that may go to the facts wiki: status
    `confirmed`, a non-empty scope, origin `observed` or `user`. The age of the chat is not
    checked here; the sink does that."""
    facts = result.get("hard_facts")
    if not isinstance(facts, list):
        return []
    out: list[Fact] = []
    for fact in facts:
        if not isinstance(fact, dict):
            continue
        try:
            topic, kind, key, value, scope, status, origin = (
                fact[name] for name in
                ("topic", "kind", "key", "value", "scope", "status", "origin"))
        except KeyError:
            continue
        if not all(isinstance(v, str) for v in (topic, kind, key, value, scope, status, origin)):
            continue
        if status != "confirmed" or not scope.strip() or origin not in _ORIGINS:
            continue
        out.append(Fact(document_id, chat_date, topic, kind, key, value, scope, status, origin))
    return out
