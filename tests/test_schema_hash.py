# tests/test_schema_hash.py
from spine.schema import content_hash_id

def test_hash_is_deterministic_and_excludes_nothing_extra():
    a = content_hash_id("perplexity", "perplexity:abc", 0, "user", "Hallo")
    b = content_hash_id("perplexity", "perplexity:abc", 0, "user", "Hallo")
    assert a == b
    assert len(a) == 64  # sha256 hex

def test_hash_changes_with_any_identity_field():
    base = content_hash_id("perplexity", "perplexity:abc", 0, "user", "Hallo")
    assert content_hash_id("perplexity", "perplexity:abc", 0, "user", "Hallo!") != base  # content
    assert content_hash_id("perplexity", "perplexity:abc", 1, "user", "Hallo") != base   # seq
    assert content_hash_id("perplexity", "perplexity:abc", 0, "assistant", "Hallo") != base  # role
    assert content_hash_id("perplexity", "perplexity:xyz", 0, "user", "Hallo") != base   # document_id
    assert content_hash_id("openai", "perplexity:abc", 0, "user", "Hallo") != base  # source

def test_hash_handles_none_role():
    h = content_hash_id("perplexity", "perplexity:abc", 0, None, "Body")
    assert len(h) == 64
