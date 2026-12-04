"""spine check (spine/check.py): the configuration and what it reaches, read-only. The network
is never reached: Hindsight answers through FakeBank or a patched urlopen, the LLM through a fake
client (wiring.build_llm_client patched) or a patched urlopen, the forge through FakeForge
(FORGES patched) or a ForgejoForge with a fake transport."""
from __future__ import annotations

import io
import json
import os
import sqlite3
import urllib.error
import urllib.request
from contextlib import closing

import pytest

from spine import wiring
from spine.check import CheckResult, iter_checks
from spine.config import load_config
from spine.enrich.llm import Completion, EndpointError, OpenAIChatClient
from spine.log import EventLog
from spine.probe import Notice, ProbeError
from spine.wiki.forge import ForgeError
from spine.wiki.forges import FORGES
from spine.wiki.forges.forgejo import ForgejoForge
from tests.cli_helpers import BASE, FIX, LORA, enrich_block, fake_bank, toml
from tests.helpers import AUTHOR_LINE, FakeResponse, ingest_copy, needs_git
from tests.wiki_helpers import forgejo_stand_in

SECRET = "s3cret-K3y-value"
TOKEN = "s3cret-T0ken"
WEB_URL = "https://forge.invalid/o/wiki"


def _config(tmp_path, text):
    """The config `text`, with the author a wiki or facts sink needs (config.author_missing)."""
    return load_config(toml(tmp_path, AUTHOR_LINE + text))


def _by_subject(results: list[CheckResult]) -> dict[str, CheckResult]:
    return {result.subject: result for result in results}


def _checks(cfg, *, db: str, parts: frozenset[str] | None = None) -> list[CheckResult]:
    return list(iter_checks(cfg, db=db, parts=parts))


def _one(results: list[CheckResult]) -> CheckResult:
    (result,) = results
    return result


class _Client:
    """An LLM client whose probe returns `finding` or raises it, and whose model answers the test
    question directly."""

    def __init__(self, finding):
        self.finding = finding

    def probe(self):
        if isinstance(self.finding, Exception):
            raise self.finding
        return self.finding

    def complete(self, messages, response_format):
        return Completion("OK", "stop", 5, 1)


def _llm(monkeypatch, finding) -> list:
    """Every LLM client is built as _Client(finding); returns the list of the configs built."""
    built = []

    def build(cfg):
        built.append(cfg)
        return _Client(finding)

    monkeypatch.setattr(wiring, "build_llm_client", build)
    return built


def _ssot(path, *files):
    log = EventLog(path)
    try:
        for file in files:
            ingest_copy(file, source="perplexity", log=log, now="2026-06-06T00:00:00+00:00")
    finally:
        log.close()


# -- db ----------------------------------------------------------------------------------------

def test_a_missing_db_is_ok_and_is_not_created(tmp_path):
    db = tmp_path / "knowledge" / "spine.db"
    result = _one(_checks(_config(tmp_path, ""), db=str(db), parts=frozenset({"db"})))
    assert result == CheckResult("ok", "db", "not created yet; the first run creates it")
    assert not db.parent.exists()


def test_the_db_counts_its_chats(tmp_path):
    db = tmp_path / "spine.db"
    _ssot(db, BASE, LORA)
    result = _one(_checks(_config(tmp_path, ""), db=str(db), parts=frozenset({"db"})))
    assert result == CheckResult("ok", "db", "2 chats")


def test_a_db_that_is_no_database_fails(tmp_path):
    db = tmp_path / "spine.db"
    db.write_bytes(b"not sqlite at all, just text" * 10)
    result = _one(_checks(_config(tmp_path, ""), db=str(db), parts=frozenset({"db"})))
    assert result == CheckResult("fail", "db", "file is not a database")


def test_a_db_that_is_a_folder_fails(tmp_path):
    db = tmp_path / "spine.db"
    db.mkdir()
    result = _one(_checks(_config(tmp_path, ""), db=str(db), parts=frozenset({"db"})))
    assert result == CheckResult("fail", "db", "is a folder")


# -- sources -----------------------------------------------------------------------------------

def test_a_source_folder_counts_the_files_of_its_format(tmp_path, monkeypatch):
    inbox = tmp_path / "inbox"
    (inbox / "sub").mkdir(parents=True)
    for name in ("a.md", "b.md", "sub/c.md", "notes.txt"):
        (inbox / name).write_text("x", encoding="utf-8")
    monkeypatch.chdir(tmp_path)                 # relative to the current folder, as ingest
    cfg = _config(tmp_path, '[[sources]]\npath = "inbox"\nformat = "perplexity"\n'
                            '[[sources]]\npath = "inbox"\nformat = "claude-code"\n')
    results = _checks(cfg, db=str(tmp_path / "d.db"), parts=frozenset({"sources"}))
    # perplexity: *.md, flat; claude-code: **/*.jsonl, recursive
    assert results == [CheckResult("ok", "source perplexity inbox", "2 files"),
                       CheckResult("ok", "source claude-code inbox", "0 files")]


def test_a_source_is_named_by_its_name(tmp_path):
    cfg = _config(tmp_path, f'[[sources]]\npath = "{BASE}"\nformat = "perplexity"\n'
                            'name = "notes"\n')
    result = _one(_checks(cfg, db=str(tmp_path / "d.db"), parts=frozenset({"sources"})))
    assert result == CheckResult("ok", f"source notes {BASE}", "1 file")


def test_a_source_file_is_one_file(tmp_path):
    cfg = _config(tmp_path, f'[[sources]]\npath = "{BASE}"\nformat = "perplexity"\n')
    result = _one(_checks(cfg, db=str(tmp_path / "d.db"), parts=frozenset({"sources"})))
    assert result == CheckResult("ok", f"source perplexity {BASE}", "1 file")


@pytest.mark.skipif(os.name != "posix" or os.geteuid() == 0,
                    reason="needs POSIX file modes and a user other than root")
def test_an_unreadable_source_file_fails(tmp_path):
    source = tmp_path / "chat.md"
    source.write_text("x", encoding="utf-8")
    source.chmod(0)
    try:
        cfg = _config(tmp_path, f'[[sources]]\npath = "{source}"\nformat = "perplexity"\n')
        result = _one(_checks(cfg, db=str(tmp_path / "d.db"), parts=frozenset({"sources"})))
    finally:
        source.chmod(0o600)
    assert result == CheckResult("fail", f"source perplexity {source}",
                                 "cannot be read (Permission denied)")


def test_a_missing_source_fails(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cfg = _config(tmp_path, '[[sources]]\npath = "nope"\nformat = "perplexity"\n'
                            f'[[sources]]\npath = "{FIX}"\nformat = "perplexity"\n'
                            'name = "fixtures"\n')
    results = _checks(cfg, db=str(tmp_path / "d.db"), parts=frozenset({"sources"}))
    n = len(list(FIX.glob("*.md")))
    assert results == [CheckResult("fail", "source perplexity nope", "missing"),
                       CheckResult("ok", f"source fixtures {FIX}", f"{n} files")]


def test_no_source_is_a_skip(tmp_path):
    result = _one(_checks(_config(tmp_path, ""), db=str(tmp_path / "d.db"),
                             parts=frozenset({"sources"})))
    assert result == CheckResult("skip", "sources", "no [[sources]] in spine.toml")


# -- enrich ------------------------------------------------------------------------------------

def _enrich_checks(tmp_path, cfg) -> list[CheckResult]:
    """The results of the enrich part of `cfg` but its tags line (the tag list's own tests
    check that)."""
    results = _checks(cfg, db=str(tmp_path / "d.db"), parts=frozenset({"enrich"}))
    return [result for result in results if result.subject != "tags"]


def _enrich(tmp_path, monkeypatch, finding, extra=""):
    built = _llm(monkeypatch, finding)
    cfg = _config(tmp_path, enrich_block(tmp_path) + extra)
    return _enrich_checks(tmp_path, cfg), built


def test_no_enrich_is_a_skip(tmp_path):
    # Without [enrich] there is no tag list: no tags line either.
    result = _one(_checks(_config(tmp_path, ""), db=str(tmp_path / "d.db"),
                             parts=frozenset({"enrich"})))
    assert result == CheckResult("skip", "[enrich]", "no [enrich] (non-LLM mode)")


def _wiki(tmp_path, name, tags=None, *, home=False):
    """A wiki sink `name` whose working copy (a plain folder: the tag list needs no git)
    holds `tags` as its _meta/tags.txt, or no such file."""
    repo = tmp_path / name
    repo.mkdir()
    if tags is not None:
        (repo / "_meta").mkdir()
        (repo / "_meta" / "tags.txt").write_text(tags, encoding="utf-8")
    return (f'[sinks.{name}]\nprovider = "wiki"\nrepo = "{repo}"\n'
            + ("home = true\n" if home else ""))


def _tags(tmp_path, monkeypatch, text, tags="ai\nhomelab\nmedical\ngarden\nfood\n"):
    """The results of the enrich part of the config `text` after an [enrich] whose own list
    holds `tags`; the LLM is a stand-in."""
    _llm(monkeypatch, "reachable; model m listed")
    cfg = _config(tmp_path, enrich_block(tmp_path, tags) + text)
    return _checks(cfg, db=str(tmp_path / "d.db"), parts=frozenset({"enrich"}))


def test_check_tags_counts_own_and_wikis(tmp_path, monkeypatch):
    # The effective list (a tag once, at its first place), then each list that contributes:
    # the home wiki without _meta/tags.txt contributes nothing and is not named.
    results = _tags(tmp_path, monkeypatch,
                    _wiki(tmp_path, "wiki", home=True)
                    + _wiki(tmp_path, "team", "ai\nkunden\nnetzwerk\n"))
    assert results[0] == CheckResult("ok", "tags", "7 tags (own 5, wiki 'team' 3)")
    assert [result.subject for result in results] == ["tags", "[enrich]"]
    assert results[1].status == "ok"


def test_check_tags_with_the_own_list_alone(tmp_path, monkeypatch):
    results = _tags(tmp_path, monkeypatch, "", tags="ai\n")
    assert results[0] == CheckResult("ok", "tags", "1 tag (own 1)")


def test_check_tags_warns_on_side_wiki_and_stale_tags(tmp_path, monkeypatch):
    # A side wiki's invalid list is left out with a warning; a tags filter naming a tag in no
    # list is a warning too (the sink still runs), never an error.
    results = _tags(tmp_path, monkeypatch,
                    _HINDSIGHT + 'tags = ["ai", "nope"]\n'
                    + _wiki(tmp_path, "wiki", "kunden\n", home=True)
                    + _wiki(tmp_path, "team", "Kunden\n"))
    tag_file = tmp_path / "team" / "_meta" / "tags.txt"
    assert results[0] == CheckResult(
        "warn", "tags",
        f"6 tags (own 5, wiki 'wiki' 1); sink 'team': its tag list _meta/tags.txt is "
        f"invalid: {tag_file}:1: tag 'Kunden' is not a lowercase slug (a-z, 0-9, '-'); its "
        f"tags are left out; sink 'main': tags filter names tag(s) in no tag list: nope")
    assert results[1].subject == "[enrich]" and results[1].status == "ok"


def test_check_tags_fails_on_the_own_list(tmp_path, monkeypatch):
    built = _llm(monkeypatch, "fine")
    cfg = _config(tmp_path, '[enrich]\nbase_url = "http://x"\nmodel = "m"\n'
                            'tags = "nope.txt"\n' + _HINDSIGHT + 'tags = ["ai"]\n')
    results = _checks(cfg, db=str(tmp_path / "d.db"), parts=frozenset({"enrich"}))
    error = (f"the [enrich] tag list {str(tmp_path / 'nope.txt')!r} cannot be read (No such "
             f"file or directory)")
    assert results == [CheckResult("fail", "tags", error),
                       CheckResult("fail", "[enrich]", error)]
    assert built == []


def test_enrich_is_ok_with_the_finding_of_the_probe(tmp_path, monkeypatch):
    results, built = _enrich(tmp_path, monkeypatch, "reachable; model m listed")
    assert _one(results) == CheckResult("ok", "[enrich]",
                                        "reachable; model m listed; answers directly")
    assert len(built) == 2                       # the client of the GET, one test question


def test_a_notice_of_the_llm_probe_is_a_warn_without_a_test_question(tmp_path, monkeypatch):
    results, built = _enrich(tmp_path, monkeypatch, Notice("reachable; model m not listed"))
    assert _one(results) == CheckResult("warn", "[enrich]", "reachable; model m not listed")
    assert len(built) == 1


def test_a_failing_llm_probe_fails(tmp_path, monkeypatch):
    results, built = _enrich(tmp_path, monkeypatch, ProbeError("the endpoint answered HTTP 500"))
    assert _one(results) == CheckResult("fail", "[enrich]", "the endpoint answered HTTP 500")
    assert len(built) == 1                       # no test question


OFF = {"chat_template_kwargs": {"enable_thinking": False}}
OK = {"choices": [{"message": {"content": "OK"}, "finish_reason": "stop"}]}
THINKS = {"choices": [{"message": {"content": None}, "finish_reason": "length"}]}


def _thinking(tmp_path, monkeypatch, answer, extra="") -> tuple[CheckResult, list]:
    """The [enrich] check of a model behind an OpenAIChatClient whose GET finds it listed and
    whose transport hands each test question's payload to `answer`, returning its reply or
    raising it when it is an exception. Returns the result and the payloads sent."""
    sent = []

    def build(cfg):
        def transport(payload):
            sent.append(payload)
            reply = answer(payload)
            if isinstance(reply, Exception):
                raise reply
            return reply
        client = OpenAIChatClient(cfg.base_url, cfg.model, api_key=cfg.api_key,
                                  timeout=cfg.timeout, max_output_tokens=cfg.max_output_tokens,
                                  sampling=cfg.sampling, extra_body=cfg.extra_body,
                                  transport=transport)
        client.probe = lambda: "reachable; model m listed"
        return client

    monkeypatch.setattr(wiring, "build_llm_client", build)
    cfg = _config(tmp_path, enrich_block(tmp_path) + extra)
    return _one(_enrich_checks(tmp_path, cfg)), sent


def _thinks_unless_off(payload):
    return OK if payload.get("chat_template_kwargs", {}).get("enable_thinking") is False \
        else THINKS


def test_a_model_that_answers_directly_is_ok(tmp_path, monkeypatch):
    result, sent = _thinking(tmp_path, monkeypatch, _thinks_unless_off,
                             "extra_body = { chat_template_kwargs = { enable_thinking = false } }"
                             "\n")
    assert result == CheckResult("ok", "[enrich]", "reachable; model m listed; answers directly")
    assert len(sent) == 1


def test_a_thinking_model_gets_the_way_to_turn_it_off(tmp_path, monkeypatch):
    result, sent = _thinking(tmp_path, monkeypatch, _thinks_unless_off,
                             "extra_body = { top_k = 5 }\n")
    assert result == CheckResult(
        "warn", "[enrich]",
        "reachable; model m listed; thinks first; turn it off with [enrich] extra_body = "
        "{ top_k = 5, chat_template_kwargs = { enable_thinking = false } }",
        data={"model": "m", "way": "chat_template_kwargs.enable_thinking", "extra_body": OFF})
    assert len(sent) == 2


def test_a_way_of_your_own_list_is_found(tmp_path, monkeypatch):
    ways = tmp_path / "ways.json"
    ways.write_text(json.dumps([{"name": "think", "extra_body": {"think": False}}]),
                    encoding="utf-8")
    result, _ = _thinking(tmp_path, monkeypatch,
                          lambda payload: OK if payload.get("think") is False else THINKS,
                          'thinking_off = "ways.json"\n')
    assert result.status == "warn"
    assert result.detail.endswith("; turn it off with [enrich] extra_body = { think = false }")
    assert result.data == {"model": "m", "way": "think", "extra_body": {"think": False}}


def test_nothing_works_recommends_16384(tmp_path, monkeypatch):
    result, sent = _thinking(tmp_path, monkeypatch, lambda payload: THINKS)
    assert result == CheckResult(
        "warn", "[enrich]",
        "reachable; model m listed; thinks first, no known way turns it off; set [enrich] "
        "max_output_tokens = 16384",
        data={"model": "m", "max_output_tokens": 16384})
    assert len(sent) == 5                        # the first, then the four shipped ways


def test_nothing_works_with_16384_is_stuck(tmp_path, monkeypatch):
    result, _ = _thinking(tmp_path, monkeypatch, lambda payload: THINKS,
                          "max_output_tokens = 16384\n")
    assert result == CheckResult(
        "warn", "[enrich]",
        "reachable; model m listed; thinks first and no known way turns it off")


def test_a_failing_test_question_fails(tmp_path, monkeypatch):
    result, sent = _thinking(tmp_path, monkeypatch, lambda payload: EndpointError(503, "busy"))
    assert result == CheckResult("fail", "[enrich]",
                                 "the endpoint answered a test request with HTTP 503")
    assert len(sent) == 1


def test_a_refused_test_question_fails(tmp_path, monkeypatch):
    result, _ = _thinking(tmp_path, monkeypatch, lambda payload: EndpointError(400, "bad"),
                          'extra_body = { bogus = 1 }\n')
    assert result == CheckResult("fail", "[enrich]",
                                 "the endpoint refused a test request (HTTP 400)")


@pytest.mark.parametrize("answer, reason", [
    ([1], "LLM response is not an object"),
    ({"choices": [1]}, "LLM response has no message"),
    ({"choices": "abc"}, "LLM response has no choices"),
    ({"choices": {"a": 1}}, "LLM response has no choices"),
])
def test_a_malformed_answer_fails_the_test_question(tmp_path, monkeypatch, answer, reason):
    # A 200 whose JSON has not the shape of an answer: a fail line, not a traceback.
    result, sent = _thinking(tmp_path, monkeypatch, lambda payload: answer)
    assert result == CheckResult("fail", "[enrich]", f"a test request failed: {reason}")
    assert len(sent) == 1


def test_a_foreign_error_of_the_test_question_fails_with_its_type(tmp_path, monkeypatch):
    # A client of another provider raises its own exceptions: the check names the type only, for
    # the message may repeat the endpoint's answer (and the key it echoes).
    class SDKError(Exception):
        pass

    class Client:
        def probe(self):
            return "reachable; model m listed"

        def complete(self, messages, response_format):
            raise SDKError(f"Authorization: Bearer {SECRET}")

    monkeypatch.setattr(wiring, "build_llm_client", lambda cfg: Client())
    cfg = _config(tmp_path, enrich_block(tmp_path))
    result = _one(_enrich_checks(tmp_path, cfg))
    assert result == CheckResult("fail", "[enrich]", "a test request failed: SDKError")


def test_check_texts_hold_no_cut_off_code(tmp_path, monkeypatch):
    # The app tells a run's cut-off answers by the code enrich.answer_cut: no check line has it.
    from spine.messages import messages_of
    details = [_thinking(tmp_path, monkeypatch, answer, extra)[0].detail for answer, extra in (
        (_thinks_unless_off, ""), (_thinks_unless_off, "extra_body = { a = 1 }\n"),
        (lambda payload: THINKS, ""), (lambda payload: THINKS, "max_output_tokens = 16384\n"),
        (lambda payload: EndpointError(503, "x"), ""),
        (lambda payload: EndpointError(400, "x"), ""))]
    assert len(set(details)) == 6
    for detail in details:
        assert "enrich.answer_cut" not in [m.code for m in messages_of(detail)], detail


def test_an_unreadable_list_of_ways_fails_before_the_client_is_built(tmp_path, monkeypatch):
    results, built = _enrich(tmp_path, monkeypatch, "fine", 'thinking_off = "nope.json"\n')
    path = tmp_path / "nope.json"
    assert _one(results) == CheckResult(
        "fail", "[enrich]", f"{path}: cannot read: No such file or directory")
    assert built == []


def test_an_invalid_prompt_fails(tmp_path, monkeypatch):
    prompt = tmp_path / "prompt.md"
    prompt.write_text("no placeholders at all", encoding="utf-8")
    results, built = _enrich(tmp_path, monkeypatch, "fine", f'prompt = "{prompt}"\n')
    result = _one(results)
    assert result.status == "fail"
    assert result.detail.startswith("the [enrich] prompt is invalid: ")
    assert built == []


def test_a_missing_llm_key_source_fails(tmp_path, monkeypatch):
    monkeypatch.delenv("SPINE_TEST_LLM_KEY", raising=False)
    results, built = _enrich(tmp_path, monkeypatch, "fine",
                             'api_key_env = "SPINE_TEST_LLM_KEY"\n')
    result = _one(results)
    assert result.status == "fail"
    assert "SPINE_TEST_LLM_KEY" in result.detail
    assert built == []


# -- sinks -------------------------------------------------------------------------------------

def _hindsight(name: str = "main", bank: str = "knowledge", conn: str = "") -> str:
    """The Hindsight sink `name` on `bank` with a connection [hindsight.<name>] of its own
    (`conn`: more keys of it), the sink's table last."""
    return (f'[hindsight.{name}]\nurl = "http://x"\n{conn}'
            f'[sinks.{name}]\nprovider = "hindsight"\nhindsight = "{name}"\nbank = "{bank}"\n')


_HINDSIGHT = _hindsight()
# The keys of a wiki connection besides web_url and forge (_forge_wiki).
_CONNECTION_KEYS = ("branch", "token_env", "token_file")


def _forge_wiki(repo, keys: str = "") -> str:
    """The wiki sink 'wiki' on `repo` with its connection [wikis.wiki] on Forgejo's WEB_URL
    (cloning WEB_URL.git, unless the test says otherwise: clone_from): the lines of `keys` that
    are connection keys (_CONNECTION_KEYS) go there, the others to the sink, whose table comes
    last."""
    lines = keys.splitlines(keepends=True)
    conn = "".join(line for line in lines if line.split(" =")[0] in _CONNECTION_KEYS)
    sink = "".join(line for line in lines if line.split(" =")[0] not in _CONNECTION_KEYS)
    return (f'[wikis.wiki]\nweb_url = "{WEB_URL}"\nforge = "forgejo"\n'
            f'{conn}[sinks.wiki]\nprovider = "wiki"\nrepo = "{repo}"\nwiki = "wiki"\n{sink}')


def _sinks(tmp_path, text, *names):
    parts = frozenset(f"sink:{name}" for name in names)
    return _checks(_config(tmp_path, text), db=str(tmp_path / "d.db"), parts=parts)


def test_a_reachable_hindsight_bank_is_ok(tmp_path, monkeypatch):
    bank = fake_bank(monkeypatch)
    bank.docs["knowledge"] = {"a": "x", "b": "y"}
    assert _one(_sinks(tmp_path, _HINDSIGHT, "main")) == CheckResult(
        "ok", "sink 'main'", "bank reachable (2 documents)")


def test_a_hindsight_bank_not_created_yet_is_a_warn(tmp_path, monkeypatch):
    fake_bank(monkeypatch)
    assert _one(_sinks(tmp_path, _HINDSIGHT, "main")) == CheckResult(
        "warn", "sink 'main'",
        "bank knowledge does not exist yet: the first delivery creates it with Hindsight's "
        "default settings (no missions, entity labels or directives); import its template "
        "first, or set create_bank = false")


def test_a_missing_bank_fails_when_the_sink_may_not_create_it(tmp_path, monkeypatch):
    fake_bank(monkeypatch)
    assert _one(_sinks(tmp_path, _HINDSIGHT + "create_bank = false\n", "main")) == CheckResult(
        "fail", "sink 'main'",
        "bank knowledge does not exist (create_bank = false): every sync skips this sink until "
        "it is created")


def test_an_unreachable_hindsight_fails(tmp_path, monkeypatch):
    def refuse(req, timeout):
        raise urllib.error.URLError("Connection refused")

    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    assert _one(_sinks(tmp_path, _HINDSIGHT, "main")) == CheckResult(
        "fail", "sink 'main'", "Connection refused")


def test_a_sink_that_cannot_be_built_fails_with_the_reason(tmp_path, monkeypatch):
    monkeypatch.delenv("SPINE_TEST_SINK_KEY", raising=False)
    result = _one(_sinks(tmp_path, _hindsight(conn='token_env = "SPINE_TEST_SINK_KEY"\n'), "main"))
    assert result.status == "fail"
    assert result.subject == "sink 'main'"
    assert "SPINE_TEST_SINK_KEY" in result.detail
    assert not result.detail.startswith("sink 'main'")      # the subject names it once


def test_a_radar_sink_is_a_skip(tmp_path):
    text = '[sinks.radar]\nprovider = "radar"\nbase_url = "http://x"\nbank = "b"\n'
    assert _one(_sinks(tmp_path, text, "radar")) == CheckResult(
        "skip", "sink 'radar'", "no reachability check for radar")


def test_an_unknown_sink_fails(tmp_path):
    assert _one(_sinks(tmp_path, _HINDSIGHT, "nope")) == CheckResult(
        "fail", "sink 'nope'", "no such sink in spine.toml; defined: main")


def test_no_sink_is_a_skip(tmp_path):
    results = _checks(_config(tmp_path, ""), db=str(tmp_path / "d.db"))
    assert results[-1] == CheckResult("skip", "sinks", "no sink in spine.toml")


@needs_git
def test_a_local_wiki_is_ok(tmp_path):
    from tests.wiki_helpers import init_repo, write_wiki_settings
    repo = write_wiki_settings(init_repo(tmp_path / "wiki"))
    text = f'[sinks.wiki]\nprovider = "wiki"\nrepo = "{repo}"\n'
    assert _one(_sinks(tmp_path, text, "wiki")) == CheckResult("ok", "sink 'wiki'", "local repo")


@needs_git
def test_a_wiki_has_a_line_for_its_settings(tmp_path):
    """A wiki's working copy has its _meta/wiki.toml checked, a second line after the sink's:
    none while this instance builds its pages, an ok line when another instance does (`pages
    built by <maintainer>`) or nobody (pages = false), a fail line for a missing file (coded
    wiki.settings_missing: the wiki does not run) or one it cannot use. A wiki without a
    working copy yet has its sink line only."""
    from spine.messages import messages_of
    from tests.wiki_helpers import init_repo, write_wiki_settings
    repo = init_repo(tmp_path / "wiki")
    text = f'[sinks.wiki]\nprovider = "wiki"\nrepo = "{repo}"\n'
    local = CheckResult("ok", "sink 'wiki'", "local repo")
    missing = _sinks(tmp_path, text, "wiki")
    assert missing[0] == local and len(missing) == 2
    assert (missing[1].status, missing[1].detail) == (
        "fail", f"{repo}: no _meta/wiki.toml; run `spine wiki init`")
    assert [m.code for m in messages_of(missing[1].detail)] == ["wiki.settings_missing"]
    for kw, line in (({"maintainer": "Bea"}, CheckResult("ok", "sink 'wiki'",
                                                          "pages built by Bea")),
                     ({"pages": False}, CheckResult("ok", "sink 'wiki'",
                                                    "no topic pages (pages = false)"))):
        write_wiki_settings(repo, **kw)
        assert _sinks(tmp_path, text, "wiki") == [local, line]
    write_wiki_settings(repo)
    assert _sinks(tmp_path, text, "wiki") == [local]
    (repo / "_meta" / "wiki.toml").write_text("pages = true\n", encoding="utf-8")
    assert _sinks(tmp_path, text, "wiki")[1] == CheckResult(
        "fail", "sink 'wiki'", "_meta/wiki.toml: maintainer is missing")
    text = f'[sinks.wiki]\nprovider = "wiki"\nrepo = "{tmp_path / "none"}"\n'
    assert len(_sinks(tmp_path, text, "wiki")) == 1


@needs_git
def test_a_wiki_whose_repo_is_no_work_tree_fails(tmp_path):
    (tmp_path / "wiki").mkdir()
    text = f'[sinks.wiki]\nprovider = "wiki"\nrepo = "{tmp_path / "wiki"}"\n'
    result = _one(_sinks(tmp_path, text, "wiki"))
    assert result.status == "fail"
    assert result.subject == "sink 'wiki'"


class _ForgeWiki:
    """A wiki sink with a forge: the repo has the bare repository o/wiki.git as its origin (what its
    connection clones, clone_from), FORGES["forgejo"] builds `forge` (a FakeForge), the token is in
    SPINE_TEST_TOKEN."""

    def __init__(self, tmp_path, monkeypatch, keys="", token=True):
        from tests.wiki_helpers import FakeForge, clone_from, git, init_repo, write_wiki_settings
        self.repo = write_wiki_settings(init_repo(tmp_path / "wiki"))
        origin = tmp_path / "o" / "wiki.git"
        clone_from(monkeypatch, origin)
        git(tmp_path, "init", "-q", "--bare", "--initial-branch=main", str(origin))
        git(self.repo, "remote", "add", "origin", origin.as_uri())
        self.forge = FakeForge()
        self.built = []

        def build(web_url, token):
            self.built.append((web_url, token))
            return self.forge

        monkeypatch.setitem(FORGES, "forgejo", forgejo_stand_in(build))
        monkeypatch.setenv("SPINE_TEST_TOKEN", TOKEN)
        token_key = 'token_env = "SPINE_TEST_TOKEN"\n' if token else ""
        self.text = _forge_wiki(self.repo, token_key + keys)


@needs_git
@pytest.mark.parametrize("protected", [False, True])
def test_a_forge_wiki_that_can_push_is_ok(tmp_path, monkeypatch, protected):
    wiki = _ForgeWiki(tmp_path, monkeypatch)
    wiki.forge.rights = (protected, True)
    assert _one(_sinks(tmp_path, wiki.text, "wiki")) == CheckResult(
        "ok", "sink 'wiki'", "can push to main")
    assert wiki.forge.calls == [("branch_rights", "main")]
    assert wiki.built == [(WEB_URL, TOKEN)]                 # built once, by sink_for


@needs_git
def test_a_forge_wiki_in_mode_pr_only_goes_by_pull_requests(tmp_path, monkeypatch):
    """pr_only pushes nothing to the branch (its rights are not asked), but spine's own branch
    spine/<name> into the repository: the token (pr_only needs one) must be allowed to push
    there."""
    wiki = _ForgeWiki(tmp_path, monkeypatch, 'mode = "pr_only"\n')
    wiki.forge.rights = (False, False)
    assert _one(_sinks(tmp_path, wiki.text, "wiki")) == CheckResult(
        "ok", "sink 'wiki'", "changes go as pull requests (mode pr_only)")
    assert wiki.forge.calls == [("repository",)]


@needs_git
def test_a_forge_wiki_in_mode_pr_only_whose_token_cannot_push_fails(tmp_path, monkeypatch):
    wiki = _ForgeWiki(tmp_path, monkeypatch, 'mode = "pr_only"\n')
    wiki.forge.repo = (False, False)
    assert _one(_sinks(tmp_path, wiki.text, "wiki")) == CheckResult(
        "fail", "sink 'wiki'", "the token cannot push to o/wiki: it needs write access to this "
                               "repository (check the token in token_env SPINE_TEST_TOKEN)")
    assert wiki.forge.calls == [("repository",)]


@needs_git
def test_a_forge_wiki_whose_token_cannot_push_fails(tmp_path, monkeypatch):
    wiki = _ForgeWiki(tmp_path, monkeypatch)
    wiki.forge.rights = (False, False)
    assert _one(_sinks(tmp_path, wiki.text, "wiki")) == CheckResult(
        "fail", "sink 'wiki'", "the token cannot push to main")


@needs_git
@pytest.mark.parametrize("rights", [(False, False), (False, True)])
def test_a_forge_wiki_without_a_token_pushes_with_your_own_credentials(tmp_path, monkeypatch,
                                                                       rights):
    # Anonymous, the forge answers (False, False) for an existing branch of a public repository,
    # and a 404, (False, True), for a missing one or any of a repository it does not show.
    wiki = _ForgeWiki(tmp_path, monkeypatch, token=False)
    wiki.forge.rights = rights
    assert _one(_sinks(tmp_path, wiki.text, "wiki")) == CheckResult(
        "ok", "sink 'wiki'", "no token: pushes go with your own git credentials (not checked)")
    assert wiki.built == [(WEB_URL, None)]


@needs_git
def test_a_forge_wiki_on_a_protected_branch_goes_by_pull_requests(tmp_path, monkeypatch):
    wiki = _ForgeWiki(tmp_path, monkeypatch, 'branch = "dev"\n')
    wiki.forge.rights = (True, False)
    assert _one(_sinks(tmp_path, wiki.text, "wiki")) == CheckResult(
        "ok", "sink 'wiki'", "dev is protected: changes go as pull requests")
    assert wiki.forge.calls == [("branch_rights", "dev")]


@needs_git
def test_a_forge_error_fails(tmp_path, monkeypatch):
    wiki = _ForgeWiki(tmp_path, monkeypatch)
    wiki.forge.fail["branch_rights"] = ForgeError("Forgejo API GET /x: HTTP 500")
    assert _one(_sinks(tmp_path, wiki.text, "wiki")) == CheckResult(
        "fail", "sink 'wiki'", "Forgejo API GET /x: HTTP 500")


@needs_git
def test_a_forge_wiki_whose_origin_is_not_its_clone_url_fails(tmp_path, monkeypatch):
    from tests.wiki_helpers import git
    wiki = _ForgeWiki(tmp_path, monkeypatch)
    git(wiki.repo, "remote", "set-url", "origin", (tmp_path / "o" / "other.git").as_uri())
    result = _one(_sinks(tmp_path, wiki.text, "wiki"))
    assert result.status == "fail"
    assert f"origin is not {(tmp_path / 'o' / 'wiki.git').as_uri()}, the clone URL of its wiki " \
           "connection" in result.detail
    assert wiki.forge.calls == []


@needs_git
def test_a_forge_wiki_without_origin_fails(tmp_path, monkeypatch):
    from tests.wiki_helpers import git
    wiki = _ForgeWiki(tmp_path, monkeypatch)
    git(wiki.repo, "remote", "remove", "origin")
    result = _one(_sinks(tmp_path, wiki.text, "wiki"))
    assert result == CheckResult("fail", "sink 'wiki'",
                                 f"wiki repo {wiki.repo} has no remote 'origin' (forge needs one)")


API = "https://forge.invalid/api/v1/repos/o/wiki"


def _not_found(calls):
    """A forge transport that notes each URL and answers 404 to all."""
    def transport(method, url, body):
        calls.append(url)
        return 404, {"message": "Not Found"}
    return transport


@needs_git
def test_a_forge_wiki_whose_repository_the_token_cannot_see_fails(tmp_path, monkeypatch):
    """Forgejo answers 404 for the branch of a repository the token cannot see, too: that is no
    missing branch the token could push to."""
    wiki = _ForgeWiki(tmp_path, monkeypatch)
    calls = []
    monkeypatch.setitem(FORGES, "forgejo", forgejo_stand_in(lambda web_url, token: ForgejoForge(
        web_url, token, transport=_not_found(calls))))
    assert _one(_sinks(tmp_path, wiki.text, "wiki")) == CheckResult(
        "fail", "sink 'wiki'", "the forge shows no repository o/wiki to this token (HTTP 404: it "
                               "does not exist, or the token has no access) (check the token in "
                               "token_env SPINE_TEST_TOKEN)")
    assert calls == [f"{API}/branches/main", API]


@needs_git
@pytest.mark.parametrize("push, expected", [
    (True, CheckResult("ok", "sink 'wiki'", "can push to main")),
    (False, CheckResult("fail", "sink 'wiki'", "the token cannot push to main")),
])
def test_a_forge_wiki_whose_branch_is_not_there_yet_asks_the_push_right(tmp_path, monkeypatch,
                                                                        push, expected):
    """spine wiki init of an empty repository pushes nothing: until the first run the branch is
    missing (404). Whether the token may push to it is then its right on the repository."""
    wiki = _ForgeWiki(tmp_path, monkeypatch)
    answers = {f"{API}/branches/main": (404, {"message": "branch does not exist"}),
               API: (200, {"empty": True, "permissions": {"push": push, "pull": True}})}
    calls = []

    def transport(method, url, body):
        calls.append(url)
        return answers[url]

    monkeypatch.setitem(FORGES, "forgejo", forgejo_stand_in(
        lambda web_url, token: ForgejoForge(web_url, token, transport=transport)))
    assert _one(_sinks(tmp_path, wiki.text, "wiki")) == expected
    assert calls == [f"{API}/branches/main", API]


@needs_git
@pytest.mark.parametrize("answers, expected", [
    ({"branches/main": (200, {"protected": True})},
     CheckResult("ok", "sink 'wiki'", "main is protected: changes go as pull requests")),
    ({"branches/main": (200, {"protected": False}), "": (200, {"permissions": {"push": True}})},
     CheckResult("ok", "sink 'wiki'", "can push to main")),
    ({"branches/main": (200, {"protected": False}), "": (200, {"permissions": {"push": False}})},
     CheckResult("fail", "sink 'wiki'", "the token cannot push to main")),
])
def test_check_github_branch(tmp_path, monkeypatch, answers, expected):
    """On GitHub a protected branch is one the token cannot push to: changes go as pull
    requests; an unprotected one takes the user's right to push to the repository."""
    from spine.wiki.forges.github import GitHubForge
    wiki = _ForgeWiki(tmp_path, monkeypatch)
    api = "https://forge.invalid/api/v3/repos/o/wiki"
    calls = []

    def transport(method, url, body):
        calls.append(url)
        return answers[url.removeprefix(api).lstrip("/")]

    monkeypatch.setitem(FORGES, "forgejo", forgejo_stand_in(
        lambda web_url, token: GitHubForge(web_url, token, transport=transport)))
    assert _one(_sinks(tmp_path, wiki.text, "wiki")) == expected
    assert calls[0] == f"{api}/branches/main"


@needs_git
def test_a_forge_wiki_without_a_token_whose_repository_the_forge_does_not_show_is_ok(
        tmp_path, monkeypatch):
    """Without a token git clones and pushes with your own credentials: a private repository
    the API does not show to an anonymous user is no failure."""
    wiki = _ForgeWiki(tmp_path, monkeypatch, token=False)
    calls = []
    monkeypatch.setitem(FORGES, "forgejo", forgejo_stand_in(lambda web_url, token: ForgejoForge(
        web_url, token, transport=_not_found(calls))))
    assert _one(_sinks(tmp_path, wiki.text, "wiki")) == CheckResult(
        "ok", "sink 'wiki'", "no token: pushes go with your own git credentials (not checked)")
    assert calls == [f"{API}/branches/main"]


class _ForgeAhead:
    """A wiki sink with a forge whose repo is not there yet (spine wiki init clones it):
    FORGES["forgejo"] builds `forge` (a FakeForge), or a ForgejoForge with `transport` when one
    is given; the token is in SPINE_TEST_TOKEN. `missing` is what the check says first while
    cloning is the next step."""

    def __init__(self, tmp_path, monkeypatch, keys="", token=True, transport=None):
        from tests.wiki_helpers import FakeForge
        self.repo = tmp_path / "wiki"
        self.forge = FakeForge()
        self.built = []

        def build(web_url, token):
            self.built.append((web_url, token))
            if transport is not None:
                return ForgejoForge(web_url, token, transport=transport)
            return self.forge

        monkeypatch.setitem(FORGES, "forgejo", forgejo_stand_in(build))
        monkeypatch.setenv("SPINE_TEST_TOKEN", TOKEN)
        token_key = 'token_env = "SPINE_TEST_TOKEN"\n' if token else ""
        self.text = _forge_wiki(self.repo, token_key + keys)
        self.missing = f"wiki repo {self.repo} does not exist (run spine wiki init)"


@pytest.mark.parametrize("empty, calls, state", [
    (True, [("repository",)], "o/wiki empty"),
    (False, [("repository",), ("has_branch", "main")], "o/wiki has branch 'main'"),
])
def test_a_forge_wiki_without_repo_asks_the_forge_and_still_fails(tmp_path, monkeypatch, empty,
                                                                  calls, state):
    """Before spine wiki init the forge is asked what the clone and the first push need; with
    all in place the check fails all the same, as spine run would without the repo."""
    wiki = _ForgeAhead(tmp_path, monkeypatch)
    wiki.forge.repo = (empty, True)
    assert _one(_sinks(tmp_path, wiki.text, "wiki")) == CheckResult(
        "fail", "sink 'wiki'",
        f"{wiki.missing}; the forge is ready: {state}, the token can push")
    assert wiki.forge.calls == calls
    assert wiki.built == [(WEB_URL, TOKEN)]
    assert not wiki.repo.exists()


@pytest.mark.parametrize("keys, token, repo, tail", [
    ('mode = "pr_only"\n', True, (False, True),
     "the token can push, changes go as pull requests (mode pr_only)"),
    ("", False, (False, False),
     "no token: pushes go with your own git credentials (not checked)"),
])
def test_a_forge_wiki_without_repo_in_mode_pr_only_or_without_a_token(tmp_path, monkeypatch,
                                                                      keys, token, repo, tail):
    """Without a token git pushes with your own credentials, which the forge's API does not see:
    the right to push is not asked. The repository and its branch count all the same."""
    wiki = _ForgeAhead(tmp_path, monkeypatch, keys, token=token)
    wiki.forge.repo = repo
    assert _one(_sinks(tmp_path, wiki.text, "wiki")) == CheckResult(
        "fail", "sink 'wiki'", f"{wiki.missing}; the forge is ready: o/wiki has branch 'main', "
                               f"{tail}")
    wiki.forge.branch_names = ["dev"]
    assert _one(_sinks(tmp_path, wiki.text, "wiki")).detail.startswith(
        "the repository has commits but no branch 'main' (its branches: dev)")


def test_a_forge_wiki_without_repo_whose_repository_has_another_branch_fails(tmp_path,
                                                                            monkeypatch):
    """spine wiki init would fail: the problem alone, without "(run spine wiki init)"."""
    wiki = _ForgeAhead(tmp_path, monkeypatch, 'branch = "testinstall"\n')
    wiki.forge.branch_names = ["team", "main"]
    assert _one(_sinks(tmp_path, wiki.text, "wiki")) == CheckResult(
        "fail", "sink 'wiki'",
        "the repository has commits but no branch 'testinstall' (its branches: main, team); set "
        "branch to one of them, create 'testinstall' in the forge, or use an empty repository")
    assert wiki.forge.calls == [("repository",), ("has_branch", "testinstall"), ("branches",)]


def test_a_forge_wiki_without_repo_asks_for_its_branch_by_name(tmp_path, monkeypatch):
    """A branch beyond the first page of the forge's listing is still found: the listing only
    names the branches when the one asked for is missing."""
    names = [f"b{i:02}" for i in range(50)]
    answers = {API: (200, {"empty": False, "permissions": {"push": True}}),
               f"{API}/branches/zz": (200, {"name": "zz", "protected": False,
                                            "user_can_push": True}),
               f"{API}/branches/main": (404, {"message": "branch does not exist"}),
               f"{API}/branches?limit=50": (200, [{"name": name} for name in names])}
    calls = []

    def transport(method, url, body):
        calls.append(url)
        return answers[url]

    wiki = _ForgeAhead(tmp_path, monkeypatch, 'branch = "zz"\n', transport=transport)
    assert _one(_sinks(tmp_path, wiki.text, "wiki")) == CheckResult(
        "fail", "sink 'wiki'", f"{wiki.missing}; the forge is ready: o/wiki has branch 'zz', "
                               f"the token can push")
    assert calls == [API, f"{API}/branches/zz"]
    calls.clear()
    wiki = _ForgeAhead(tmp_path, monkeypatch, transport=transport)
    assert _one(_sinks(tmp_path, wiki.text, "wiki")).detail == (
        f"the repository has commits but no branch 'main' (its branches: "
        f"{', '.join(names[:10])}, …); set branch to one of them, create 'main' in the forge, or "
        f"use an empty repository")
    assert calls == [API, f"{API}/branches/main", f"{API}/branches?limit=50"]


@pytest.mark.parametrize("keys", ["", 'mode = "pr_only"\n'])
def test_a_forge_wiki_without_repo_whose_token_cannot_push_fails(tmp_path, monkeypatch, keys):
    """Also in mode pr_only: spine pushes its branch spine/<name> into the repository."""
    wiki = _ForgeAhead(tmp_path, monkeypatch, keys)
    wiki.forge.repo = (False, False)
    assert _one(_sinks(tmp_path, wiki.text, "wiki")) == CheckResult(
        "fail", "sink 'wiki'",
        "the token cannot push to o/wiki: it needs write access to this repository (check the "
        "token in token_env SPINE_TEST_TOKEN)")
    assert wiki.forge.calls == [("repository",)]


@pytest.mark.parametrize("token_key, source", [
    ('token_env = "SPINE_TEST_TOKEN"\n', "token_env SPINE_TEST_TOKEN"),
    ('token_file = "{token_file}"\n', "token_file {token_file}"),
])
def test_a_forge_wiki_without_repo_whose_repository_the_token_cannot_see_fails(
        tmp_path, monkeypatch, token_key, source):
    token_file = tmp_path / "token"
    token_file.write_text(TOKEN)
    calls = []
    wiki = _ForgeAhead(tmp_path, monkeypatch, token_key.format(token_file=token_file),
                       token=False, transport=_not_found(calls))
    result = _one(_sinks(tmp_path, wiki.text, "wiki"))
    assert result == CheckResult(
        "fail", "sink 'wiki'",
        f"the forge shows no repository o/wiki to this token (HTTP 404: it does not exist, or the "
        f"token has no access) (check the token in {source.format(token_file=token_file)})")
    assert calls == [API]
    assert wiki.built == [(WEB_URL, TOKEN)]
    assert TOKEN not in result.detail


def test_a_forge_wiki_without_repo_or_token_whose_repository_the_forge_does_not_show(
        tmp_path, monkeypatch):
    """Without a token git clones with your own credentials: a repository the API does not show
    to an anonymous user may still be yours. Cloning stays the next step."""
    calls = []
    wiki = _ForgeAhead(tmp_path, monkeypatch, token=False, transport=_not_found(calls))
    assert _one(_sinks(tmp_path, wiki.text, "wiki")) == CheckResult(
        "fail", "sink 'wiki'",
        f"{wiki.missing}; the forge was not checked: it shows no repository o/wiki without a "
        f"token (git uses your own credentials)")
    assert calls == [API]
    assert wiki.built == [(WEB_URL, None)]


@pytest.mark.parametrize("status, expected", [
    (401, 'Forgejo API GET /api/v1/repos/o/wiki: HTTP 401: {"message": "token is required"} '
          '(check the token in token_env SPINE_TEST_TOKEN)'),
    (500, 'Forgejo API GET /api/v1/repos/o/wiki: HTTP 500: {"message": "token is required"}'),
])
def test_a_forge_wiki_without_repo_whose_forge_fails_says_why(tmp_path, monkeypatch, status,
                                                             expected):
    """A refused token gets the hint at its source, as a publish gives it; any other failure is
    the forge's error as it is. Either alone: the clone would fail as well."""
    def transport(method, url, body):
        return status, {"message": "token is required"}

    wiki = _ForgeAhead(tmp_path, monkeypatch, transport=transport)
    assert _one(_sinks(tmp_path, wiki.text, "wiki")) == CheckResult(
        "fail", "sink 'wiki'", expected)


def test_a_forge_wiki_without_repo_whose_token_cannot_be_read_fails(tmp_path, monkeypatch):
    wiki = _ForgeAhead(tmp_path, monkeypatch)
    monkeypatch.delenv("SPINE_TEST_TOKEN")
    assert _one(_sinks(tmp_path, wiki.text, "wiki")) == CheckResult(
        "fail", "sink 'wiki'", "token_env SPINE_TEST_TOKEN is not set")
    assert wiki.built == []


@needs_git
def test_a_forge_wiki_whose_repo_is_a_dangling_link_does_not_say_run_wiki_init(tmp_path,
                                                                               monkeypatch):
    # spine wiki init refuses a dangling link ("exists but is not a clone"): no loop between them.
    monkeypatch.setitem(FORGES, "forgejo", forgejo_stand_in(lambda web_url, token: None))
    monkeypatch.setenv("SPINE_TEST_TOKEN", TOKEN)
    repo = tmp_path / "wiki"
    repo.symlink_to(tmp_path / "gone")
    text = _forge_wiki(repo, 'token_env = "SPINE_TEST_TOKEN"\n')
    assert _one(_sinks(tmp_path, text, "wiki")) == CheckResult(
        "fail", "sink 'wiki'", f"wiki repo {repo} does not exist (git init or clone it first)")


@needs_git
def test_a_summary_sink_whose_forge_home_wiki_is_missing_says_run_wiki_init(tmp_path,
                                                                             monkeypatch):
    # As the home wiki's own line says it.
    fake_bank(monkeypatch)
    repo = tmp_path / "wiki"
    text = (_forge_wiki(repo) + _hindsight("team", "team")
            + 'content = "summary"\n')
    assert _one(_sinks(tmp_path, text, "team")) == CheckResult(
        "fail", "sink 'team'",
        f"the home wiki 'wiki': wiki repo {repo} does not exist (run spine wiki init)")


@needs_git
def test_a_summary_sink_whose_home_wiki_is_no_repo_fails(tmp_path, monkeypatch):
    fake_bank(monkeypatch)
    (tmp_path / "wiki").mkdir()
    text = (f'[sinks.wiki]\nprovider = "wiki"\nrepo = "{tmp_path / "wiki"}"\n'
            + _hindsight("team", "team") + 'content = "summary"\n')
    result = _one(_sinks(tmp_path, text, "team"))
    assert result.status == "fail"
    assert result.detail.startswith("the home wiki 'wiki': ")


# -- parts, the whole run, nothing written, no secret ------------------------------------------

def test_without_parts_every_part_is_checked_in_order(tmp_path, monkeypatch):
    fake_bank(monkeypatch)
    _llm(monkeypatch, "reachable")
    cfg = _config(tmp_path, f'[[sources]]\npath = "{FIX}"\nformat = "perplexity"\n'
                            + _HINDSIGHT + _hindsight("b", "other") + enrich_block(tmp_path))
    subjects = [r.subject for r in _checks(cfg, db=str(tmp_path / "d.db"))]
    assert subjects == ["db", f"source perplexity {FIX}", "tags", "[enrich]", "sink 'main'",
                        "sink 'b'"]


def test_iter_checks_yields_each_result_before_the_next_check_runs(tmp_path, monkeypatch):
    fake_bank(monkeypatch)
    built = _llm(monkeypatch, "reachable")
    cfg = _config(tmp_path, _HINDSIGHT + enrich_block(tmp_path))
    checks = iter_checks(cfg, db=str(tmp_path / "d.db"))
    assert next(checks).subject == "db"
    assert built == []                                     # [enrich] not checked yet
    assert [r.subject for r in checks] == ["sources", "tags", "[enrich]", "sink 'main'"]
    assert len(built) == 2                                 # the GET's client, a test question


def test_parts_select_the_checks(tmp_path, monkeypatch):
    fake_bank(monkeypatch)
    cfg = _config(tmp_path, _HINDSIGHT + _hindsight("b", "other"))
    results = _checks(cfg, db=str(tmp_path / "d.db"), parts=frozenset({"db", "sink:b"}))
    assert [r.subject for r in results] == ["db", "sink 'b'"]


@needs_git
def test_check_never_writes_the_ssot(tmp_path, monkeypatch):
    fake_bank(monkeypatch)
    _llm(monkeypatch, "reachable")
    from tests.wiki_helpers import init_repo, write_wiki_settings
    repo = write_wiki_settings(init_repo(tmp_path / "wiki"))
    text = (f'[[sources]]\npath = "{FIX}"\nformat = "perplexity"\n' + _HINDSIGHT
            + f'[sinks.wiki]\nprovider = "wiki"\nrepo = "{repo}"\n'
            + enrich_block(tmp_path))
    cfg = _config(tmp_path, text)
    db = tmp_path / "spine.db"
    _ssot(db, BASE)
    # Out of WAL mode (journal_mode=DELETE): a store that opens it for writing would switch it
    # back (and change it). In WAL mode SQLite's mode=ro open may create the -shm/-wal side
    # files; the database file itself stays byte-identical either way.
    with closing(sqlite3.connect(db)) as con:
        con.execute("PRAGMA journal_mode=DELETE")
    before = db.read_bytes()
    assert _one(_checks(cfg, db=str(db), parts=frozenset({"db"}))).detail == "1 chat"
    _checks(cfg, db=str(db))
    assert db.read_bytes() == before
    missing = tmp_path / "nowhere" / "spine.db"
    _checks(cfg, db=str(missing))
    assert not missing.parent.exists()


@needs_git
def test_check_messages_hold_no_secret(tmp_path, monkeypatch):
    """Every key and token is read (from the environment) and sent where it goes, and each
    service refuses it: no detail repeats one."""
    def refuse(req, timeout):
        assert SECRET in req.get_header("Authorization")
        raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {},
                                     io.BytesIO(json.dumps({"detail": SECRET}).encode()))

    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    monkeypatch.setenv("SPINE_TEST_KEY", SECRET)
    monkeypatch.setenv("SPINE_TEST_TOKEN", TOKEN)

    def transport(method, url, body):
        return 401, {"message": "token is required"}

    monkeypatch.setitem(FORGES, "forgejo", forgejo_stand_in(
        lambda web_url, token: ForgejoForge(web_url, token, transport=transport)))
    from tests.wiki_helpers import clone_from, git, init_repo, write_wiki_settings
    repo = write_wiki_settings(init_repo(tmp_path / "wiki"))
    git(tmp_path, "init", "-q", "--bare", str(tmp_path / "o" / "wiki.git"))
    clone_from(monkeypatch, tmp_path / "o" / "wiki.git")
    git(repo, "remote", "add", "origin", (tmp_path / "o" / "wiki.git").as_uri())
    # A base_url with a user and password load_config refuses (tests/test_config.py).
    text = (_hindsight(conn='token_env = "SPINE_TEST_KEY"\n')
            + _forge_wiki(repo, 'token_env = "SPINE_TEST_TOKEN"\n')
            + enrich_block(tmp_path) + 'api_key_env = "SPINE_TEST_KEY"\n')
    results = _checks(_config(tmp_path, text), db=str(tmp_path / "d.db"))
    by = _by_subject(results)
    assert [by[s].status for s in ("[enrich]", "sink 'main'", "sink 'wiki'")] == ["fail"] * 3
    for result in results:
        assert SECRET not in result.detail and TOKEN not in result.detail, result


def test_the_test_question_holds_no_secret(tmp_path, monkeypatch):
    """The model is listed; the test question gets the key and an answer that echoes it: neither
    the line nor its data repeats it, and the test question goes with the key and its own
    timeout."""
    requests = []

    def endpoint(req, timeout):
        requests.append((req.get_method(), req.get_header("Authorization"), timeout))
        if req.get_method() == "GET":
            return FakeResponse(200, json.dumps({"data": [{"id": "m"}]}).encode())
        body = json.loads(req.data)
        if body.get("chat_template_kwargs", {}).get("enable_thinking") is False:
            raise urllib.error.HTTPError(req.full_url, 503, "busy", {},
                                         io.BytesIO(f"no {SECRET} today".encode()))
        reply = {"choices": [{"message": {"content": f"<think>{SECRET}"},
                              "finish_reason": "length"}]}
        return FakeResponse(200, json.dumps(reply).encode())

    monkeypatch.setattr(urllib.request, "urlopen", endpoint)
    monkeypatch.setenv("SPINE_TEST_KEY", SECRET)
    cfg = _config(tmp_path, enrich_block(tmp_path) + 'api_key_env = "SPINE_TEST_KEY"\n')
    result = _one(_enrich_checks(tmp_path, cfg))
    assert result == CheckResult("fail", "[enrich]",
                                 "the endpoint answered a test request with HTTP 503")
    assert [(method, auth == f"Bearer {SECRET}", timeout) for method, auth, timeout in requests] \
        == [("GET", True, 10.0), ("POST", True, 60.0), ("POST", True, 60.0)]


# --- the facts sink: its clone, origin, token and the right to push to the branch directly ---

class _ForgeFacts:
    """A facts sink on the connection [wikis.facts] (Forgejo's WEB_URL, the token in
    SPINE_TEST_TOKEN) with [enrich]: its repo, unless `clone` is false, has the bare repository
    o/wiki.git as its origin (what the connection clones, clone_from) and, with `settings`, its
    _meta/wiki.toml (accepts = ["facts"]); FORGES["forgejo"] builds `forge` (a FakeForge). Its
    `text` has a wiki sink `pages` of the same connection (it builds the pages), `alone` not."""

    def __init__(self, tmp_path, monkeypatch, *, clone=True, settings=True):
        from tests.wiki_helpers import FakeForge, clone_from, git, init_repo, write_wiki_settings
        self.repo = tmp_path / "facts"
        origin = tmp_path / "o" / "wiki.git"
        clone_from(monkeypatch, origin)
        if clone:
            init_repo(self.repo)
            if settings:
                write_wiki_settings(self.repo, accepts=["facts"])
            git(tmp_path, "init", "-q", "--bare", "--initial-branch=main", str(origin))
            git(self.repo, "remote", "add", "origin", origin.as_uri())
        self.forge = FakeForge()
        self.built = []

        def build(web_url, token):
            self.built.append((web_url, token))
            return self.forge

        monkeypatch.setitem(FORGES, "forgejo", forgejo_stand_in(build))
        monkeypatch.setenv("SPINE_TEST_TOKEN", TOKEN)
        # `alone` without, `text` with the wiki sink that builds the facts wiki's pages.
        self.alone = (f'[wikis.facts]\nweb_url = "{WEB_URL}"\nforge = "forgejo"\n'
                      f'token_env = "SPINE_TEST_TOKEN"\n'
                      f'[sinks.facts]\nprovider = "facts"\nwiki = "facts"\nrepo = "{self.repo}"\n'
                      + enrich_block(tmp_path))
        self.text = (self.alone + f'[sinks.pages]\nprovider = "wiki"\nwiki = "facts"\n'
                                  f'repo = "{tmp_path / "pages"}"\n')


@needs_git
@pytest.mark.parametrize("protected", [False, True])
def test_check_facts_that_can_push_is_ok(tmp_path, monkeypatch, protected):
    facts = _ForgeFacts(tmp_path, monkeypatch)
    facts.forge.rights = (protected, True)
    assert _one(_sinks(tmp_path, facts.text, "facts")) == CheckResult(
        "ok", "sink 'facts'", "can push to main")
    assert facts.forge.calls == [("branch_rights", "main")]
    assert facts.built == [(WEB_URL, TOKEN)]


@needs_git
@pytest.mark.parametrize("protected, why", [(True, "main is protected"),
                                            (False, "the token cannot push to main")])
def test_check_facts_requires_direct_push(tmp_path, monkeypatch, protected, why):
    facts = _ForgeFacts(tmp_path, monkeypatch)
    facts.forge.rights = (protected, False)
    assert _one(_sinks(tmp_path, facts.text, "facts")) == CheckResult(
        "fail", "sink 'facts'",
        f"{why}: Spine writes confirmed facts directly, without a pull request; give the "
        f"token's user the right to push to main (check the token in token_env "
        f"SPINE_TEST_TOKEN)")


@needs_git
def test_check_facts_has_a_line_for_its_settings(tmp_path, monkeypatch):
    """A facts wiki's clone has its _meta/wiki.toml checked as a wiki's: a fail line for a
    missing file (coded wiki.settings_missing: the sink does not run) or one it cannot use, an
    ok line for pages another instance builds, none while this instance builds them."""
    from spine.messages import messages_of
    from tests.wiki_helpers import write_wiki_settings
    facts = _ForgeFacts(tmp_path, monkeypatch, settings=False)
    facts.forge.rights = (False, True)
    ok = CheckResult("ok", "sink 'facts'", "can push to main")
    sink, missing = _sinks(tmp_path, facts.text, "facts")
    assert sink == ok
    assert (missing.status, missing.detail) == (
        "fail", f"{facts.repo}: no _meta/wiki.toml; run `spine wiki init`")
    assert [m.code for m in messages_of(missing.detail)] == ["wiki.settings_missing"]
    (facts.repo / "_meta").mkdir()
    (facts.repo / "_meta" / "wiki.toml").write_text('maintainer = "a:b"\n', encoding="utf-8")
    invalid = _sinks(tmp_path, facts.text, "facts")[1]
    assert invalid.status == "fail" and invalid.detail.startswith("_meta/wiki.toml: maintainer")
    write_wiki_settings(facts.repo, accepts=["facts"], maintainer="Bea")
    assert _sinks(tmp_path, facts.text, "facts") == [
        ok, CheckResult("ok", "sink 'facts'", "pages built by Bea")]
    # This instance maintains the facts wiki with pages on: a wiki sink of the same connection
    # builds them; without one, a line says nobody here does.
    write_wiki_settings(facts.repo, accepts=["facts"])
    assert _sinks(tmp_path, facts.alone, "facts") == [
        ok, CheckResult("ok", "sink 'facts'", "pages = true, but no wiki sink of this instance "
                                              "builds them; add one for this wiki to build them")]
    assert _sinks(tmp_path, facts.text, "facts") == [ok]


@needs_git
def test_check_facts_whose_origin_is_not_its_clone_url_fails(tmp_path, monkeypatch):
    from tests.wiki_helpers import git
    facts = _ForgeFacts(tmp_path, monkeypatch)
    git(facts.repo, "remote", "set-url", "origin", (tmp_path / "o" / "other.git").as_uri())
    result = _one(_sinks(tmp_path, facts.text, "facts"))
    assert result.status == "fail" and "origin is not" in result.detail
    assert facts.forge.calls == []


@needs_git
def test_check_facts_without_its_clone_asks_the_forge(tmp_path, monkeypatch):
    facts = _ForgeFacts(tmp_path, monkeypatch, clone=False)
    assert _one(_sinks(tmp_path, facts.text, "facts")) == CheckResult(
        "fail", "sink 'facts'",
        f"wiki repo {facts.repo} does not exist (run spine wiki init); the forge is ready: "
        f"o/wiki has branch 'main', the token can push")


def test_check_facts_whose_token_is_missing_fails(tmp_path, monkeypatch):
    facts = _ForgeFacts(tmp_path, monkeypatch, clone=False)
    facts.repo.mkdir()
    monkeypatch.delenv("SPINE_TEST_TOKEN")
    result = _one(_sinks(tmp_path, facts.text, "facts"))
    assert result.status == "fail" and "SPINE_TEST_TOKEN" in result.detail
    assert not result.detail.startswith("sink 'facts'")
