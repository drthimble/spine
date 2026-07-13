from spine.tagger.store import TagStore, content_fingerprint


def test_content_fingerprint_order_sensitive_and_stable():
    assert content_fingerprint(["a", "b"]) == content_fingerprint(["a", "b"])
    assert content_fingerprint(["a", "b"]) != content_fingerprint(["b", "a"])
    assert content_fingerprint([]) == content_fingerprint([])


def test_never_tagged_returns_none(tmp_path):
    s = TagStore(tmp_path / "t.db")
    assert s.get_state("s:x") is None
    assert s.get_tags("s:x") == ()
    s.close()


def test_set_and_get_tags_with_state(tmp_path):
    s = TagStore(tmp_path / "t.db")
    s.set_tags("s:x", [("IT", 0.9), ("AI", 0.7)], "cfp1", "tfp1", "2026-06-18T00:00:00+00:00")
    assert s.get_state("s:x") == ("cfp1", "tfp1")
    assert set(s.get_tags("s:x")) == {"IT", "AI"}
    s.close()


def test_tagged_empty_is_distinct_from_never_tagged(tmp_path):
    s = TagStore(tmp_path / "t.db")
    s.set_tags("s:x", [], "cfp1", "tfp1", "2026-06-18T00:00:00+00:00")
    assert s.get_state("s:x") == ("cfp1", "tfp1")   # state recorded
    assert s.get_tags("s:x") == ()                  # but no tags
    s.close()


def test_set_tags_replaces_prior_tags(tmp_path):
    s = TagStore(tmp_path / "t.db")
    s.set_tags("s:x", [("IT", 0.9)], "cfp1", "tfp1", "2026-06-18T00:00:00+00:00")
    s.set_tags("s:x", [("Medical", 0.8)], "cfp2", "tfp1", "2026-06-18T01:00:00+00:00")
    assert s.get_state("s:x") == ("cfp2", "tfp1")
    assert s.get_tags("s:x") == ("Medical",)        # old IT row gone
    s.close()


def test_get_tags_read_time_filter(tmp_path):
    s = TagStore(tmp_path / "t.db")
    s.set_tags("s:x", [("IT", 0.9), ("AI", 0.55), ("Medical", 0.3)],
               "cfp1", "tfp1", "2026-06-18T00:00:00+00:00")
    assert s.get_tags("s:x", min_confidence=0.5) == ("IT", "AI")   # Medical dropped, conf desc
    assert s.get_tags("s:x", min_confidence=0.5, max_tags=1) == ("IT",)
    s.close()


def test_set_tags_dedupes_duplicate_tags(tmp_path):
    s = TagStore(tmp_path / "t.db")
    # a Classifier returning the same tag twice must not violate the (document_id, tag) PK
    s.set_tags("s:x", [("IT", 0.3), ("IT", 0.9)], "cfp", "tfp", "2026-06-18T00:00:00+00:00")
    assert s.get_tags("s:x") == ("IT",)
    assert s.get_tags("s:x", min_confidence=0.5) == ("IT",)   # kept the max (0.9), not the 0.3
    s.close()


def test_set_tags_drops_zero_confidence(tmp_path):
    s = TagStore(tmp_path / "t.db")
    s.set_tags("s:x", [("IT", 0.9), ("AI", 0.0)], "cfp", "tfp", "2026-06-19T00:00:00+00:00")
    assert s.get_tags("s:x") == ("IT",)                      # AI@0 is noise -> not stored
    # an all-zero result is still a settled tagging, just with no tag rows
    s.set_tags("s:y", [("IT", 0.0), ("AI", 0.0)], "cfp", "tfp", "2026-06-19T00:00:00+00:00")
    assert s.is_settled("s:y", "cfp", "tfp") is True
    assert s.get_tags("s:y") == ()
    s.close()


def test_is_settled_matches_both_fingerprints(tmp_path):
    s = TagStore(tmp_path / "t.db")
    assert s.is_settled("s:x", "cfp", "tfp") is False          # never tagged -> not settled
    s.set_tags("s:x", [("IT", 0.9)], "cfp", "tfp", "2026-06-18T00:00:00+00:00")
    assert s.is_settled("s:x", "cfp", "tfp") is True           # both fingerprints match
    assert s.is_settled("s:x", "OTHER", "tfp") is False        # content drift
    assert s.is_settled("s:x", "cfp", "OTHER") is False        # taxonomy drift
    s.close()


def test_is_settled_true_for_legitimately_empty_tagging(tmp_path):
    s = TagStore(tmp_path / "t.db")
    s.set_tags("s:x", [], "cfp", "tfp", "2026-06-18T00:00:00+00:00")   # tagged, zero tags
    assert s.is_settled("s:x", "cfp", "tfp") is True           # settled even with no tags
    s.close()


def test_prune_orphans_removes_only_absent_documents(tmp_path):
    s = TagStore(tmp_path / "t.db")
    s.set_tags("s:a", [("IT", 0.9)], "cfp", "tfp", "2026-06-18T00:00:00+00:00")
    s.set_tags("s:b", [("AI", 0.8)], "cfp", "tfp", "2026-06-18T00:00:00+00:00")
    s.set_tags("s:c", [], "cfp", "tfp", "2026-06-18T00:00:00+00:00")   # tagged-empty orphan
    removed = s.prune_orphans({"s:a", "s:b"})
    assert removed == 1                                    # only s:c pruned
    assert s.get_state("s:c") is None and s.get_tags("s:c") == ()
    assert s.get_state("s:a") == ("cfp", "tfp")           # kept
    assert set(s.get_tags("s:b")) == {"AI"}               # kept
    s.close()
