# tests/test_schema_document_id.py
from spine.schema import compute_document_id, normalize_anchor


def test_operators_are_preserved():
    # the old alnum-strip collapsed 2+3 == 2-3; the new NFC-only must NOT.
    assert compute_document_id("perplexity", "2+3") != compute_document_id("perplexity", "2-3")


def test_case_is_preserved():
    assert compute_document_id("perplexity", "Wandern") != compute_document_id("perplexity", "wandern")


def test_whitespace_is_preserved():
    assert compute_document_id("perplexity", "2 + 3") != compute_document_id("perplexity", "2+3")


def test_nfc_unifies_umlaut_representations():
    a = compute_document_id("perplexity", "Lösung")        # precomposed ö (U+00F6)
    b = compute_document_id("perplexity", "Lösung")       # decomposed o + U+0308
    assert a == b


def test_transliteration_is_not_unified():
    assert compute_document_id("perplexity", "Lösung") != compute_document_id("perplexity", "Loesung")


def test_document_id_shape():
    did = compute_document_id("perplexity", "Was ist X?")
    assert did.startswith("perplexity:") and len(did) == len("perplexity:") + 32


def test_normalize_anchor_is_nfc_only():
    assert normalize_anchor("Lösung") == "Lösung"
    assert normalize_anchor("2+3") == "2+3"        # nothing stripped
