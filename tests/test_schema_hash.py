# tests/test_schema_hash.py
from spine.schema import content_hash_id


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
