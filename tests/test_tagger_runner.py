from spine.log import EventLog
from spine.schema import finalize, RawEvent
from spine.tagger import TagRunner, TagStore, load_taxonomy
from spine.tagger.classify import FakeClassifier

NOW = "2026-06-18T00:00:00+00:00"


def _tax(tmp_path):
    p = tmp_path / "tags.txt"
    p.write_text("IT\nGardening\nMedical\nAI\n", encoding="utf-8")
    return load_taxonomy(p)


def _seed(log, doc, contents):
    prev = None
    evs = []
    for i, c in enumerate(contents):
        e = finalize(RawEvent(source="s", document_id=doc,
                              role="user" if i % 2 == 0 else "assistant",
                              content=c, ts=NOW, ts_source="original"), prev, NOW)
        evs.append(e)
        prev = e.id
    log.append(evs)


def test_first_run_tags_everything(tmp_path):
    log = EventLog(tmp_path / "t.db")
    _seed(log, "s:a", ["gardening tips"])
    _seed(log, "s:b", ["python bug"])
    store = TagStore(tmp_path / "t.db")
    fake = FakeClassifier(lambda text, tax: [("Gardening", 0.9)] if "gardening" in text
                          else [("IT", 0.8)])
    summary = TagRunner(log, store, fake, _tax(tmp_path)).run(now=NOW)
    assert summary.n_total == 2 and summary.n_tagged == 2 and summary.n_skipped == 0
    assert store.get_tags("s:a") == ("Gardening",)
    assert store.get_tags("s:b") == ("IT",)
    log.close(); store.close()


def test_unchanged_is_skipped_no_llm_call(tmp_path):
    log = EventLog(tmp_path / "t.db")
    _seed(log, "s:a", ["python bug"])
    store = TagStore(tmp_path / "t.db")
    tax = _tax(tmp_path)
    fake = FakeClassifier(lambda text, tax: [("IT", 0.8)])
    TagRunner(log, store, fake, tax).run(now=NOW)
    assert fake.calls == 1
    # second run, nothing changed -> skipped, classifier NOT called again
    summary = TagRunner(log, store, fake, tax).run(now=NOW)
    assert fake.calls == 1
    assert summary.n_skipped == 1 and summary.n_tagged == 0
    log.close(); store.close()


def test_content_change_retags(tmp_path):
    log = EventLog(tmp_path / "t.db")
    _seed(log, "s:a", ["python bug"])
    store = TagStore(tmp_path / "t.db")
    tax = _tax(tmp_path)
    fake = FakeClassifier(lambda text, tax: [("IT", 0.8)])
    TagRunner(log, store, fake, tax).run(now=NOW)
    _seed(log, "s:a", ["python bug", "now about tomatoes"])   # grows -> new event id
    fake2 = FakeClassifier(lambda text, tax: [("Gardening", 0.7)])
    summary = TagRunner(log, store, fake2, tax).run(now=NOW)
    assert summary.n_tagged == 1
    assert store.get_tags("s:a") == ("Gardening",)
    log.close(); store.close()


def test_taxonomy_change_retags(tmp_path):
    log = EventLog(tmp_path / "t.db")
    _seed(log, "s:a", ["python bug"])
    store = TagStore(tmp_path / "t.db")
    fake = FakeClassifier(lambda text, tax: [("IT", 0.8)])
    TagRunner(log, store, fake, _tax(tmp_path)).run(now=NOW)
    p2 = tmp_path / "tags2.txt"
    p2.write_text("IT\nGardening\nMedical\nAI\nFinance\n", encoding="utf-8")
    tax2 = load_taxonomy(p2)
    summary = TagRunner(log, store, fake, tax2).run(now=NOW)
    assert summary.n_tagged == 1            # taxonomy_fp changed -> stale -> re-tagged
    log.close(); store.close()


def test_force_retags_unchanged(tmp_path):
    log = EventLog(tmp_path / "t.db")
    _seed(log, "s:a", ["python bug"])
    store = TagStore(tmp_path / "t.db")
    tax = _tax(tmp_path)
    fake = FakeClassifier(lambda text, tax: [("IT", 0.8)])
    TagRunner(log, store, fake, tax).run(now=NOW)
    summary = TagRunner(log, store, fake, tax, force=True).run(now=NOW)
    assert summary.n_tagged == 1            # force ignores fingerprints
    log.close(); store.close()


def test_progress_reports_status_per_document(tmp_path):
    log = EventLog(tmp_path / "t.db")
    _seed(log, "s:a", ["python bug"])
    store = TagStore(tmp_path / "t.db")
    tax = _tax(tmp_path)
    fake = FakeClassifier(lambda text, tax: [("IT", 0.8)])
    TagRunner(log, store, fake, tax).run(now=NOW)        # s:a now tagged & current

    _seed(log, "s:b", ["gardening tips"])                # a brand-new conversation
    events = []
    progress = lambda i, n, doc, n_tags, status: events.append((doc, n_tags, status))
    summary = TagRunner(log, store, fake, tax, progress=progress).run(now=NOW)

    by_doc = {doc: (n_tags, status) for doc, n_tags, status in events}
    assert by_doc["s:a"] == (0, "skipped")               # not stale -> no LLM call
    assert by_doc["s:b"] == (1, "tagged")                # new -> classified this run
    assert summary.n_skipped == 1 and summary.n_tagged == 1
    log.close(); store.close()


def test_progress_reports_failed_status(tmp_path):
    log = EventLog(tmp_path / "t.db")
    _seed(log, "s:a", ["python bug"])
    store = TagStore(tmp_path / "t.db")
    tax = _tax(tmp_path)

    def boom(text, tax):
        raise RuntimeError("network down")

    events = []
    progress = lambda i, n, doc, n_tags, status: events.append((doc, status))
    TagRunner(log, store, FakeClassifier(boom), tax, progress=progress).run(now=NOW)
    assert events == [("s:a", "failed")]
    log.close(); store.close()


def test_classifier_failure_isolated_and_retried(tmp_path):
    log = EventLog(tmp_path / "t.db")
    _seed(log, "s:a", ["python bug"])
    store = TagStore(tmp_path / "t.db")
    tax = _tax(tmp_path)

    def boom(text, tax):
        raise RuntimeError("network down")

    summary = TagRunner(log, store, FakeClassifier(boom), tax).run(now=NOW)
    assert summary.n_failed == 1 and summary.n_tagged == 0
    assert store.get_state("s:a") is None   # no state written -> still stale
    # a later healthy run picks it up again
    ok = FakeClassifier(lambda text, tax: [("IT", 0.8)])
    summary2 = TagRunner(log, store, ok, tax).run(now=NOW)
    assert summary2.n_tagged == 1
    log.close(); store.close()
