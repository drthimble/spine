import json
from pathlib import Path

import pytest

from spine import wiring
from spine.enrich import runner as runner_module
from spine.enrich.enricher import EnrichError, Enricher
from spine.enrich.llm import Completion, OpenAIChatClient
from spine.enrich.runner import EnrichRunner, EnrichSummary
from spine.enrich.schema import ENRICH_VERSION, validate_result
from spine.enrich.store import EnrichStore, Enrichment
from spine.log import EventLog, content_fingerprint
from spine.messages import messages_of
from spine.schema import RawEvent, finalize
from spine.wiki.chatfile import chat_paths
from tests.enrich_helpers import (TAGS, DEEP_JSON, deep_json_error, masked, put_enrichment,
                                  stored_enrichments, valid_result)
from tests.fakes import FakeChatClient
from tests.helpers import ingest_copy, needs_git

FIX = Path(__file__).parent / "fixtures" / "perplexity"
BASE = "Wie kann ich aus Perplexity meine Chats exportiere.md"
GROW = "Wie kann ich aus Perplexity meine Chats exportiere-2.md"
LORA = "How Creating a LoRA for Image Generating AI Works.md"
OLD = "2026-06-01T00:00:00+00:00"        # the synthetic third chat
ING = "2026-06-06T00:00:00+00:00"        # BASE
LATER = "2026-06-08T00:00:00+00:00"      # LORA, so the newest chat
GREW = "2026-06-09T00:00:00+00:00"       # BASE grows (GROW)
NOW = "2026-11-11T00:00:00+00:00"
VALID = json.dumps(valid_result())
RESULT = validate_result(valid_result(), TAGS)


class _Clock:
    """Stands in for the `time` module of the runner: monotonic() reads `now`, which only moves
    when a test moves it. Frozen, every chat takes s=0, so progress details are exact."""

    def __init__(self):
        self.now = 100.0

    def monotonic(self) -> float:
        return self.now


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(runner_module, "time", clock)
    return clock


class _SlowClient(FakeChatClient):
    """Every call takes 7 seconds on the test clock."""

    def __init__(self, replies, clock):
        super().__init__(replies)
        self._clock = clock

    def complete(self, messages, response_format):
        self._clock.now += 7.0
        return super().complete(messages, response_format)


def _ssot(tmp_path, close_after):
    """BASE (last turn at ING) and LORA (last turn at LATER, the newest chat) in a fresh SSOT;
    returns (log, store, base, lora), both closed after the test."""
    db = tmp_path / "t.db"
    log = close_after(EventLog(db))
    ingest_copy(FIX / BASE, source="perplexity", log=log, now=ING)
    (base,) = log.document_ids()
    ingest_copy(FIX / LORA, source="perplexity", log=log, now=LATER)
    (lora,) = set(log.document_ids()) - {base}
    return log, close_after(EnrichStore(db)), base, lora


def _old_chat(log) -> str:
    """A third chat, older than BASE and LORA."""
    q = finalize(RawEvent("perplexity", "perplexity:old", "user", "Which port?", OLD, "original",
                          {"title": "Old"}), prev_id=None, ingested_at=OLD)
    a = finalize(RawEvent("perplexity", "perplexity:old", "assistant", "30009", OLD, "original",
                          {}), prev_id=q.id, ingested_at=OLD)
    log.append([q, a])
    return "perplexity:old"


def _run(log, store, replies, *, now=NOW, max_input_tokens=100_000, **kwargs):
    """One enrich run; `replies` is a list for a FakeChatClient or a client. Returns
    (summary, client, progress calls)."""
    client = FakeChatClient(replies) if isinstance(replies, list) else replies
    progress = []
    runner = EnrichRunner(log, store, Enricher(client, TAGS, max_input_tokens=max_input_tokens),
                          progress=lambda *call: progress.append(call), **kwargs)
    return runner.run(now), client, progress


def _counts(s: EnrichSummary) -> tuple[int, int, int, int, int]:
    return s.n_total, s.n_enriched, s.n_skipped, s.n_failed, s.n_left


def _statuses(progress) -> list[tuple[int, int, str, str]]:
    """The progress calls without their detail."""
    return [call[:4] for call in progress]


def test_first_run_enriches_every_chat_and_a_rerun_skips_them(tmp_path, clock, close_after):
    log, store, base, lora = _ssot(tmp_path, close_after)
    summary, client, progress = _run(log, store, _SlowClient([VALID, VALID], clock))
    assert _counts(summary) == (2, 2, 0, 0, 0) and len(client.calls) == 2
    assert (summary.n_split, summary.n_repaired, summary.failed) == (0, 0, [])
    assert (summary.input_tokens, summary.output_tokens, summary.seconds) == (200, 20, 14.0)
    assert progress == [(1, 2, lora, "enriched", "parts=1 repairs=0 in=100 out=10 s=7"),
                        (2, 2, base, "enriched", "parts=1 repairs=0 in=100 out=10 s=7")]
    assert store.get(lora) == Enrichment(
        document_id=lora, content_fp=content_fingerprint(log.event_ids_for_document(lora)),
        enrich_version=ENRICH_VERSION, chat_date=LATER, model="fake-model", enriched_at=NOW,
        parts=1, input_tokens=100, output_tokens=10, seconds=7.0, result=RESULT)
    assert store.get(base).chat_date == ING

    summary, client, progress = _run(log, store, [])
    assert _counts(summary) == (2, 0, 2, 0, 0) and client.calls == []
    assert (summary.input_tokens, summary.output_tokens, summary.seconds) == (0, 0, 0.0)
    assert progress == []                    # a current chat reports no progress


def test_grown_chat_is_reenriched(tmp_path, close_after):
    log, store, base, lora = _ssot(tmp_path, close_after)
    _run(log, store, [VALID, VALID])
    ingest_copy(FIX / GROW, source="perplexity", log=log, now=GREW)
    summary, client, progress = _run(log, store, [VALID], now="2026-11-12T00:00:00+00:00")
    assert _counts(summary) == (2, 1, 1, 0, 0) and len(client.calls) == 1
    assert _statuses(progress) == [(1, 1, base, "enriched")]
    grown = store.get(base)
    assert grown.content_fp == content_fingerprint(log.event_ids_for_document(base))
    assert grown.chat_date == GREW and grown.enriched_at == "2026-11-12T00:00:00+00:00"
    assert store.get(lora).enriched_at == NOW


def test_an_older_enrich_version_is_stale(tmp_path, close_after):
    log, store, base, lora = _ssot(tmp_path, close_after)
    db = tmp_path / "t.db"                     # the file of _ssot
    for d in (base, lora):
        put_enrichment(db, log, d, version=ENRICH_VERSION - 1)
    summary, client, _ = _run(log, store, [VALID, VALID])
    assert _counts(summary) == (2, 2, 0, 0, 0) and len(client.calls) == 2
    # Stored with the current version, so the next run skips both.
    assert [e.enrich_version for e in stored_enrichments(tmp_path / "t.db")] == [ENRICH_VERSION] * 2
    summary, client, _ = _run(log, store, [])
    assert _counts(summary) == (2, 0, 2, 0, 0) and client.calls == []


def test_force_reenriches_current_chats(tmp_path, close_after):
    log, store, base, lora = _ssot(tmp_path, close_after)
    _run(log, store, [VALID, VALID])
    summary, client, progress = _run(log, store, [VALID, VALID], now="2026-11-12", force=True)
    assert _counts(summary) == (2, 2, 0, 0, 0) and len(client.calls) == 2
    assert [e.enriched_at for e in stored_enrichments(tmp_path / "t.db")] == ["2026-11-12"] * 2
    # Only among the candidates: with IDs or since, just those chats.
    summary, _, _ = _run(log, store, [VALID], now="2026-11-13", force=True, document_ids=[base])
    assert _counts(summary) == (1, 1, 0, 0, 0)
    assert (store.get(base).enriched_at, store.get(lora).enriched_at) == ("2026-11-13",
                                                                          "2026-11-12")
    summary, _, _ = _run(log, store, [VALID], now="2026-11-14", force=True, since="2026-06-07")
    assert _counts(summary) == (1, 1, 0, 0, 0)
    assert (store.get(base).enriched_at, store.get(lora).enriched_at) == ("2026-11-13",
                                                                          "2026-11-14")


def test_limit_takes_the_newest_stale_chats_and_counts_the_rest(tmp_path, close_after):
    log, store, base, lora = _ssot(tmp_path, close_after)
    old = _old_chat(log)
    summary, client, progress = _run(log, store, [VALID], limit=1)
    assert _counts(summary) == (3, 1, 0, 0, 2) and len(client.calls) == 1
    assert _statuses(progress) == [(1, 1, lora, "enriched")]      # no line for the left ones
    assert store.get(base) is None and store.get(old) is None
    # A failed chat went to the LLM too, so it counts toward the limit.
    summary, _, progress = _run(log, store, [RuntimeError("HTTP 500")], limit=1)
    assert _counts(summary) == (3, 0, 1, 1, 1)
    assert _statuses(progress) == [(1, 1, base, "failed")]
    # Past the limit a current chat still counts as skipped, not as left.
    _run(log, store, [VALID], document_ids=[old])
    summary, _, progress = _run(log, store, [VALID], limit=1)
    assert _counts(summary) == (3, 1, 2, 0, 0)
    assert _statuses(progress) == [(1, 1, base, "enriched")]


@pytest.mark.parametrize("limit, sent", [(None, 2), (1, 1), (5, 2)])
def test_the_counter_runs_over_the_chats_this_run_sends(tmp_path, close_after, limit, sent):
    log, store, base, lora = _ssot(tmp_path, close_after)
    old = _old_chat(log)
    _run(log, store, [VALID], document_ids=[lora])       # one current, two stale
    summary, client, progress = _run(log, store, [VALID] * 2, limit=limit)
    assert [call[:2] for call in progress] == [(i, sent) for i in range(1, sent + 1)]
    assert [call[2] for call in progress] == [base, old][:sent]          # newest first
    assert len(client.calls) == sent and summary.n_left == 2 - sent
    assert (summary.n_total, summary.n_skipped, summary.n_enriched) == (3, 1, sent)


def test_no_counter_when_every_chat_is_current(tmp_path, close_after):
    log, store, base, lora = _ssot(tmp_path, close_after)
    _run(log, store, [VALID, VALID])
    summary, client, progress = _run(log, store, [], limit=1)
    assert progress == [] and client.calls == [] and summary.n_skipped == summary.n_total == 2


def test_skip_leaves_chats_out_of_the_candidates(tmp_path, close_after):
    log, store, base, lora = _ssot(tmp_path, close_after)
    summary, client, progress = _run(log, store, [VALID], skip=[lora, "perplexity:gone"])
    assert _counts(summary) == (1, 1, 0, 0, 0) and len(client.calls) == 1
    assert _statuses(progress) == [(1, 1, base, "enriched")]
    assert store.get(lora) is None
    # Before the limit too: the skipped chat neither goes to the LLM nor counts as left.
    old = _old_chat(log)
    summary, client, progress = _run(log, store, [VALID], skip=[lora], limit=1)
    assert _counts(summary) == (2, 1, 1, 0, 0) and len(client.calls) == 1
    assert _statuses(progress) == [(1, 1, old, "enriched")]
    # Explicit ids: skip wins.
    summary, client, _ = _run(log, store, [], document_ids=[lora], skip=[lora])
    assert _counts(summary) == (0, 0, 0, 0, 0) and client.calls == []


def test_since_keeps_chats_active_on_or_after_the_date(tmp_path, close_after):
    log, store, base, lora = _ssot(tmp_path, close_after)
    summary, _, progress = _run(log, store, [VALID], since="2026-06-07")
    assert _counts(summary) == (1, 1, 0, 0, 0)
    assert _statuses(progress) == [(1, 1, lora, "enriched")]
    assert store.get(base) is None
    # A chat whose last turn falls on the date itself is kept.
    summary, _, progress = _run(log, store, [VALID], since=ING[:10])
    assert _counts(summary) == (2, 1, 1, 0, 0)
    assert _statuses(progress) == [(1, 1, base, "enriched")]
    summary, client, progress = _run(log, store, [], since="2026-06-09")
    assert _counts(summary) == (0, 0, 0, 0, 0) and progress == [] and client.calls == []


def test_explicit_ids_enrich_only_those(tmp_path, close_after):
    log, store, base, lora = _ssot(tmp_path, close_after)
    old = _old_chat(log)
    summary, _, progress = _run(log, store, [VALID, VALID], document_ids=[base, old])
    assert _counts(summary) == (2, 2, 0, 0, 0)
    # In the given order, not newest first.
    assert _statuses(progress) == [(1, 2, base, "enriched"), (2, 2, old, "enriched")]
    assert store.get(lora) is None
    summary, _, progress = _run(log, store, [VALID], document_ids=[lora, base])
    assert _counts(summary) == (2, 1, 1, 0, 0)
    assert _statuses(progress) == [(1, 1, lora, "enriched")]
    # since narrows the IDs further: OLD's last turn is before it.
    summary, _, progress = _run(log, store, [], document_ids=[old, base], since=ING[:10])
    assert _counts(summary) == (1, 0, 1, 0, 0)
    assert progress == []


def test_failed_chat_is_reported_the_others_continue_and_a_rerun_retries(tmp_path, close_after):
    log, store, base, lora = _ssot(tmp_path, close_after)
    summary, client, progress = _run(log, store, ["not json", "still not json", VALID])
    assert _counts(summary) == (2, 1, 0, 1, 0) and len(client.calls) == 3
    ((doc, reason),) = summary.failed
    assert doc == lora and reason.startswith("invalid result after 2 attempts: ")
    assert progress[0] == (1, 2, lora, "failed", reason)
    assert _statuses(progress)[1] == (2, 2, base, "enriched")
    # The failed chat's two attempts cost tokens too.
    assert (summary.input_tokens, summary.output_tokens) == (300, 30)
    assert summary.n_repaired == 0                       # repaired, but it failed in the end
    assert store.get(lora) is None and store.get(base) is not None

    summary, _, progress = _run(log, store, [VALID])
    assert _counts(summary) == (2, 1, 1, 0, 0) and summary.failed == []
    assert _statuses(progress) == [(1, 1, lora, "enriched")]

    # An endpoint error reports no tokens; a failed re-enrichment keeps the stored row.
    kept = store.get(lora)
    no_usage = Completion(VALID, "stop", None, None)
    summary, _, progress = _run(log, store, [RuntimeError("HTTP 500"), no_usage],
                                now="2026-11-12", force=True)
    assert _counts(summary) == (2, 1, 0, 1, 0) and summary.failed == [(lora, "HTTP 500")]
    assert progress == [(1, 2, lora, "failed", "HTTP 500"),
                        (2, 2, base, "enriched", "parts=1 repairs=0 in=None out=None s=0")]
    assert (summary.input_tokens, summary.output_tokens) == (0, 0)
    assert store.get(lora) == kept
    assert (store.get(base).input_tokens, store.get(base).output_tokens) == (None, None)


def test_odd_replies_fail_only_their_chat(tmp_path, close_after):
    """Replies that once escaped the per-chat isolation and aborted the run: content that is a
    list of parts, an integer above Python's digit limit, nesting deeper than the recursion
    limit. Each fails its own chat; the next chat is still enriched."""
    log, store, base, lora = _ssot(tmp_path, close_after)
    old = _old_chat(log)

    def response(content):
        return {"choices": [{"message": {"content": content}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 10}}

    responses = [response([{"type": "text", "text": VALID}]),               # lora
                 response('{"title": ' + "1" * 5000 + "}"),                 # base
                 response(DEEP_JSON),                                       # base, repair
                 response(VALID)]                                           # old
    client = OpenAIChatClient("http://llm/v1", "m", transport=lambda p: responses.pop(0))
    summary, _, progress = _run(log, store, client)
    assert _counts(summary) == (3, 1, 0, 2, 0) and responses == []
    assert _statuses(progress) == [(1, 3, lora, "failed"), (2, 3, base, "failed"),
                                   (3, 3, old, "enriched")]
    (lora_reason, base_reason) = (reason for _, reason in summary.failed)
    assert lora_reason == "LLM response content is not text (list)"
    assert base_reason.startswith("invalid result after 2 attempts: ")
    assert masked(base_reason).startswith(masked("invalid result after 2 attempts: ")
                                          + deep_json_error())
    assert (" (repaired: Exceeds the limit (4300 digits) for integer string conversion"
            in base_reason)
    assert store.get(lora) is None and store.get(base) is None
    assert store.get(old).result == RESULT


def test_deleted_chat_is_never_enriched(tmp_path, close_after):
    log, store, base, lora = _ssot(tmp_path, close_after)
    log.mark_deleted(lora, [lora], ING)      # on the delete list, its events still there
    assert log.events_for_document(lora)
    summary, _, progress = _run(log, store, [VALID])
    assert _counts(summary) == (1, 1, 0, 0, 0)
    assert _statuses(progress) == [(1, 1, base, "enriched")]
    summary, client, _ = _run(log, store, [], document_ids=[lora], force=True)
    assert _counts(summary) == (0, 0, 0, 0, 0) and client.calls == []
    assert store.get(lora) is None


def test_split_and_repaired_chats_are_counted(tmp_path, close_after):
    log, store, base, lora = _ssot(tmp_path, close_after)
    # At 2000 tokens (6000 characters) LORA splits into two parts, BASE fits in one.
    summary, client, progress = _run(log, store, [VALID, VALID, VALID, "not json", VALID],
                                     max_input_tokens=2000)
    assert _counts(summary) == (2, 2, 0, 0, 0) and len(client.calls) == 5
    assert (summary.n_split, summary.n_repaired) == (1, 1)
    assert (summary.input_tokens, summary.output_tokens) == (500, 50)
    assert progress == [
        (1, 2, lora, "enriched", "parts=2 repairs=0 in=300 out=30 s=0"),
        (2, 2, base, "enriched", "parts=1 repairs=1 in=200 out=20 s=0; "
                                 "repaired: Expecting value: line 1 column 1 (char 0)"),
    ]
    assert (store.get(lora).parts, store.get(base).parts) == (2, 1)


def test_enriched_detail_lists_every_repair_error(tmp_path, close_after):
    log, store, base, lora = _ssot(tmp_path, close_after)
    cooking = json.dumps(valid_result(tags=["cooking"]))
    # LORA splits into two parts at 2000 tokens; each part needs a repair round.
    summary, _, progress = _run(log, store, ["not json", VALID, cooking, VALID, VALID, VALID],
                                max_input_tokens=2000)
    assert _counts(summary) == (2, 2, 0, 0, 0) and summary.n_repaired == 1
    assert progress[0] == (1, 2, lora, "enriched",
                           "parts=2 repairs=2 in=500 out=50 s=0; repaired: Expecting value: "
                           "line 1 column 1 (char 0) | tags[0]: unknown tag 'cooking'")
    assert progress[1] == (2, 2, base, "enriched", "parts=1 repairs=0 in=100 out=10 s=0")


def test_enriched_detail_lists_every_warning(tmp_path, close_after):
    log, store, base, lora = _ssot(tmp_path, close_after)
    misfiled = valid_result()
    misfiled["rejected"][0]["topic"] = ""
    summary, _, progress = _run(log, store, [VALID, json.dumps(misfiled)])
    assert _counts(summary) == (2, 2, 0, 0, 0) and summary.n_repaired == 0
    assert progress[0][4] == "parts=1 repairs=0 in=100 out=10 s=0"
    assert progress[1][4] == ("parts=1 repairs=0 in=100 out=10 s=0; warned: rejected[0].topic: "
                              "'' is not one of this chat's topics, filed under 'ai/topic-layer'")
    assert store.get(progress[1][2]).result["rejected"][0]["topic"] == "ai/topic-layer"


# --- the previous summary ---------------------------------------------------------------------

def test_runner_hands_previous_to_the_enricher(tmp_path, close_after):
    """previous_of gets each chat sent (its id and its events) and its answer goes into the
    chat's call; a None goes in as no previous summary."""
    log, store, base, lora = _ssot(tmp_path, close_after)
    asked = []

    def previous_of(document_id, events):
        asked.append((document_id, [e.id for e in events]))
        return "Corrected by hand." if document_id == lora else None

    summary, client, _ = _run(log, store, [VALID, VALID], previous_of=previous_of)
    assert _counts(summary) == (2, 2, 0, 0, 0)
    assert asked == [(lora, log.event_ids_for_document(lora)),
                     (base, log.event_ids_for_document(base))]
    lora_message, base_message = (messages[1]["content"] for messages, _ in client.calls)
    assert "<previous_summary>\nCorrected by hand.\n</previous_summary>" in lora_message
    assert "<previous_summary>" not in base_message


def test_previous_error_fails_only_that_chat(tmp_path, close_after):
    log, store, base, lora = _ssot(tmp_path, close_after)

    def previous_of(document_id, events):
        if document_id == lora:
            raise EnrichError("no previous", input_tokens=None, output_tokens=None)
        return None

    summary, client, progress = _run(log, store, [VALID], previous_of=previous_of)
    assert _counts(summary) == (2, 1, 0, 1, 0) and len(client.calls) == 1
    assert summary.failed == [(lora, "no previous")]
    assert _statuses(progress) == [(1, 2, lora, "failed"), (2, 2, base, "enriched")]
    assert store.get(lora) is None and store.get(base) is not None


def _chat_file(repo: Path, log, document_id: str, body: str, *, front: str | None = None) -> Path:
    """A chat file of `document_id` under its first name in the wiki `repo`, its front matter
    (`front`, else one of another content fingerprint than the chat's: an older state) and a
    blank line before `body`."""
    first_ts = min(e.ts for e in log.events_for_document(document_id))
    path = repo / chat_paths(document_id, first_ts)[0]
    path.parent.mkdir(parents=True, exist_ok=True)
    if front is None:
        front = (f'---\nchat_id: "{document_id}"\nchat_date: "{ING}"\n'
                 'content_fingerprint: "older"\ntopics: []\n---\n')
    path.write_text(front + "\n" + body, encoding="utf-8")
    return path


def _previous(home, store, log, document_id):
    return wiring.previous_summary(home, store)(document_id, log.events_for_document(document_id))


@needs_git
def test_previous_is_the_home_file_as_it_is_now(tmp_path, close_after):
    """The body of the home wiki's chat file in the working copy, edits not yet committed
    included, even when the file is of an older state of the chat; not the stored summary."""
    from tests.wiki_helpers import git, init_repo
    log, store, base, lora = _ssot(tmp_path, close_after)
    _run(log, store, [VALID, VALID])
    home = init_repo(tmp_path / "wiki")
    path = _chat_file(home, log, base, "# Summary\n\nAs the run wrote it.\n")
    git(home, "add", "-A")
    git(home, "commit", "-q", "-m", "spine: run")
    path.write_text(path.read_text(encoding="utf-8").replace("As the run wrote it.",
                                                             "Corrected by hand."),
                    encoding="utf-8")
    assert _previous(home, store, log, base) == "# Summary\n\nCorrected by hand.\n"


def test_previous_falls_back_to_the_stored_summary(tmp_path, close_after):
    """Without a home wiki, and with one that has no chat file for the chat (yet)."""
    log, store, base, lora = _ssot(tmp_path, close_after)
    _run(log, store, [VALID, VALID])
    home = tmp_path / "wiki"
    home.mkdir()
    _chat_file(home, log, lora, "LORA's own file.\n")
    assert _previous(None, store, log, base) == RESULT["summary"]
    assert _previous(home, store, log, base) == RESULT["summary"]


def test_no_previous_without_file_or_enrichment(tmp_path, close_after):
    log, store, base, lora = _ssot(tmp_path, close_after)
    home = tmp_path / "wiki"
    home.mkdir()
    assert _previous(None, store, log, base) is None
    assert _previous(home, store, log, base) is None


def test_unreadable_home_file_raises_enrich_error(tmp_path, close_after):
    """A file under the chat's name that cannot be read fails the chat (no fallback to the
    stored summary): the coded chat_file.unreadable, no tokens spent."""
    log, store, base, lora = _ssot(tmp_path, close_after)
    _run(log, store, [VALID, VALID])
    home = tmp_path / "wiki"
    _chat_file(home, log, base, "Body.\n", front="no front matter\n")
    with pytest.raises(EnrichError) as caught:
        _previous(home, store, log, base)
    exc = caught.value
    assert [m.code for m in messages_of(exc)] == ["chat_file.unreadable"]
    assert str(exc).startswith("the home wiki's chat file cannot be read (")
    assert (exc.input_tokens, exc.output_tokens) == (None, None)
