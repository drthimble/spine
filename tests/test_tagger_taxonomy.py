from spine.tagger.taxonomy import load_taxonomy


def _write(tmp_path, text):
    p = tmp_path / "tags.txt"
    p.write_text(text, encoding="utf-8")
    return p


def test_parses_tags_comments_and_hints(tmp_path):
    p = _write(tmp_path, "# domains\nIT: software, programming\nGardening\n\n  Medical  \n")
    tax = load_taxonomy(p)
    assert tax.tags == ("IT", "Gardening", "Medical")
    # prompt block carries the hint for steering
    assert "IT: software, programming" in tax.prompt_block
    assert "Gardening" in tax.prompt_block


def test_fingerprint_stable_and_sensitive(tmp_path):
    a = load_taxonomy(_write(tmp_path, "IT\nGardening\n")).fingerprint
    # order does not matter (normalized)
    b = load_taxonomy(_write(tmp_path, "Gardening\nIT\n")).fingerprint
    assert a == b
    # adding a tag changes it
    c = load_taxonomy(_write(tmp_path, "IT\nGardening\nAI\n")).fingerprint
    assert c != a
    # changing only a hint changes it (hints steer the model)
    d = load_taxonomy(_write(tmp_path, "IT: software\nGardening\n")).fingerprint
    assert d != a
