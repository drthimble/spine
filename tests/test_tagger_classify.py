from spine.schema import finalize, RawEvent
from spine.tagger.classify import FakeClassifier, LLMClassifier, build_classify_text
from spine.tagger.taxonomy import load_taxonomy


def _tax(tmp_path):
    p = tmp_path / "tags.txt"
    p.write_text("IT\nGardening\nMedical\nAI\n", encoding="utf-8")
    return load_taxonomy(p)


def _ev(content, role="user", title=None):
    meta = {"title": title} if title else {}
    return finalize(RawEvent(source="s", document_id="s:x", role=role, content=content,
                             ts="2026-01-01T00:00:00+00:00", ts_source="original", meta=meta),
                    None, "2026-01-01T00:00:00+00:00")


def test_build_classify_text_prefixes_title_and_truncates():
    evs = [_ev("first question", "user", title="My Chat"), _ev("an answer", "assistant")]
    text = build_classify_text(evs, max_chars=10_000)
    assert text.startswith("Title: My Chat")
    assert "first question" in text and "an answer" in text
    short = build_classify_text(evs, max_chars=20)
    assert len(short) <= 20


def test_fake_classifier_counts_calls(tmp_path):
    fake = FakeClassifier(lambda text, tax: [("IT", 0.9)])
    assert fake.classify("x", _tax(tmp_path)) == [("IT", 0.9)]
    assert fake.calls == 1


def test_llm_classifier_parses_and_filters(tmp_path):
    tax = _tax(tmp_path)

    def transport(payload):   # pretend-LLM: returns a fenced JSON array, incl. a bogus tag
        return '```json\n[{"tag":"IT","confidence":0.9},' \
               '{"tag":"AI","confidence":1.4},{"tag":"Bogus","confidence":0.8}]\n```'

    clf = LLMClassifier("http://local", "small", transport=transport)
    out = clf.classify("some text", tax)
    assert ("IT", 0.9) in out
    assert ("AI", 1.0) in out          # confidence clamped to [0,1]
    assert all(tag in tax.tags for tag, _ in out)   # "Bogus" dropped (not in taxonomy)


def test_llm_classifier_retries_once_then_empty(tmp_path):
    tax = _tax(tmp_path)
    calls = {"n": 0}

    def transport(payload):
        calls["n"] += 1
        if calls["n"] == 1:
            return "not json at all"        # first attempt unparseable -> retry
        return "still not json"             # second attempt also bad -> give up, []

    clf = LLMClassifier("http://local", "small", transport=transport)
    assert clf.classify("x", tax) == []
    assert calls["n"] == 2                  # exactly one retry
