# tests/test_schema_hash.py
from spine.schema import content_hash_id, nfc


def test_hash_is_deterministic_and_64_hex():
    a = content_hash_id("perplexity", "perplexity:abc", "user", "Hallo", None)
    b = content_hash_id("perplexity", "perplexity:abc", "user", "Hallo", None)
    assert a == b and len(a) == 64


def test_hash_changes_with_content():
    a = content_hash_id("perplexity", "perplexity:abc", "user", "Hallo", None)
    b = content_hash_id("perplexity", "perplexity:abc", "user", "Hallo!", None)
    assert a != b


def test_hash_changes_with_ancestry_diamond_case():
    # SAME content/role/document_id, DIFFERENT prev_id -> different id.
    # This is the every-fork-wins correctness guarantee (no tree corruption).
    a = content_hash_id("perplexity", "perplexity:abc", "user", "Danke", "parentA")
    b = content_hash_id("perplexity", "perplexity:abc", "user", "Danke", "parentB")
    assert a != b


def test_root_prev_id_none_is_stable():
    a = content_hash_id("perplexity", "perplexity:abc", "user", "Q1", None)
    b = content_hash_id("perplexity", "perplexity:abc", "user", "Q1", None)
    assert a == b


def test_nfc_unifies_precomposed_and_decomposed():
    precomposed = "Lösung"      # ö = U+00F6
    decomposed = "Lösung"      # o + combining diaeresis U+0308
    assert precomposed != decomposed
    assert nfc(precomposed) == nfc(decomposed)
