# tests/test_approvals.py
from pathlib import Path

import pytest

from spine.approvals import Approval, ApprovalGate, ApprovalStore
from spine.ingest import ingest_path
from spine.log import EventLog
from spine.tagger.store import content_fingerprint

FIX = Path("tests/fixtures/perplexity")
BASE = "Wie kann ich aus Perplexity meine Chats exportiere.md"
GROW = "Wie kann ich aus Perplexity meine Chats exportiere-2.md"
LORA = "How Creating a LoRA for Image Generating AI Works.md"
ING = "2026-06-06T00:00:00+00:00"
LATER = "2026-11-12T00:00:00+00:00"


def _one_chat(tmp_path):
    """A fresh SSOT holding BASE: one chat, not yet decided anywhere."""
    db = tmp_path / "t.db"
    log = EventLog(db)
    ingest_path(FIX / BASE, source="perplexity", log=log, now=ING)
    (doc,) = log.document_ids()
    return log, db, doc


def test_status_new_approved_then_changed_when_the_chat_grows(tmp_path):
    log, db, doc = _one_chat(tmp_path)
    store = ApprovalStore(db)
    gate = ApprovalGate(log, store, "team")
    assert gate.status(doc) == "new" and not gate.approved(doc)
    assert gate.decide(doc, "approved", ING) is None
    assert gate.status(doc) == "approved" and gate.approved(doc)
    ingest_path(FIX / GROW, source="perplexity", log=log, now=ING)
    assert gate.status(doc) == "changed" and not gate.approved(doc)
    store.close()
    log.close()


def test_rejected_stays_rejected_until_the_chat_changes(tmp_path):
    log, db, doc = _one_chat(tmp_path)
    store = ApprovalStore(db)
    gate = ApprovalGate(log, store, "team")
    gate.decide(doc, "rejected", ING)
    assert gate.status(doc) == "rejected" and not gate.approved(doc)
    ingest_path(FIX / BASE, source="perplexity", log=log, now=ING)      # same content again
    assert gate.status(doc) == "rejected"
    ingest_path(FIX / GROW, source="perplexity", log=log, now=ING)
    assert gate.status(doc) == "changed" and not gate.approved(doc)
    store.close()
    log.close()


def test_decide_returns_the_previous_decision(tmp_path):
    log, db, doc = _one_chat(tmp_path)
    store = ApprovalStore(db)
    gate = ApprovalGate(log, store, "team")
    fp = content_fingerprint(log.event_ids_for_document(doc))
    gate.decide(doc, "approved", ING)
    previous = gate.decide(doc, "rejected", LATER)
    assert previous == Approval("team", doc, "approved", fp, ING)
    assert store.get("team", doc) == Approval("team", doc, "rejected", fp, LATER)
    store.close()
    log.close()


def test_unknown_decision_raises_value_error(tmp_path):
    log, db, doc = _one_chat(tmp_path)
    store = ApprovalStore(db)
    gate = ApprovalGate(log, store, "team")
    with pytest.raises(ValueError, match="'maybe'"):
        gate.decide(doc, "maybe", ING)
    assert store.get("team", doc) is None and gate.status(doc) == "new"
    gate.decide(doc, "approved", ING)
    with pytest.raises(ValueError):
        store.set(Approval("team", doc, "Approved", "fp", LATER))
    assert gate.status(doc) == "approved"                    # the earlier decision is kept
    store.close()
    log.close()


def test_decisions_are_per_sink(tmp_path):
    log, db, doc = _one_chat(tmp_path)
    store = ApprovalStore(db)
    team, team2 = ApprovalGate(log, store, "team"), ApprovalGate(log, store, "team2")
    team.decide(doc, "approved", ING)
    assert team2.status(doc) == "new" and not team2.approved(doc)
    team2.decide(doc, "rejected", ING)
    assert team.status(doc) == "approved" and team2.status(doc) == "rejected"
    store.close()
    log.close()


def test_forget_drops_the_rows_of_every_sink(tmp_path):
    log, db, doc = _one_chat(tmp_path)
    ingest_path(FIX / LORA, source="perplexity", log=log, now=ING)
    (other,) = set(log.document_ids()) - {doc}
    store = ApprovalStore(db)
    team, team2 = ApprovalGate(log, store, "team"), ApprovalGate(log, store, "team2")
    for gate in (team, team2):
        gate.decide(doc, "approved", ING)
    team.decide(other, "approved", ING)
    assert store.forget(doc) == 2
    assert team.status(doc) == "new" and team2.status(doc) == "new"
    assert team.status(other) == "approved"                  # other chats keep theirs
    assert store.forget(doc) == 0
    store.close()
    log.close()
