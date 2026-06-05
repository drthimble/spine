# tests/test_schema_document_id.py
from spine.schema import normalize_anchor, compute_document_id

def test_normalize_strips_nonalphanumeric_and_casefolds():
    assert normalize_anchor("  Was ist X?  ") == normalize_anchor("was ist x")
    assert normalize_anchor("Top 5!") == "top5"

def test_normalize_keeps_unicode_letters():
    assert normalize_anchor("Übung") == "übung"

def test_document_id_is_prefixed_and_32_hex():
    did = compute_document_id("perplexity", "Wie exportiere ich Chats?")
    assert did.startswith("perplexity:")
    assert len(did.split(":", 1)[1]) == 32

def test_same_anchor_same_id_punctuation_insensitive():
    assert compute_document_id("perplexity", "Frage?") == compute_document_id("perplexity", "frage")
