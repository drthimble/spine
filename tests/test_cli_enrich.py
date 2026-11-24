# tests/test_cli_enrich.py
"""`spine enrich` and `--enrich` on ingest, import and run. Every LLM client the CLI builds is a
FakeChatClient (wiring.build_llm_client is patched); the runner's clock stands still, so the
seconds in the output are exactly 0."""
import json
import re
import shutil
from dataclasses import fields
from pathlib import Path

import pytest

from spine import wiring
from spine.cli import main
from spine.enrich import runner as runner_module
from spine.enrich.runner import EnrichSummary
from spine.enrich.store import EnrichStore
from spine.log import EventLog
from spine.runlog import RunLog
from spine.schema import RawEvent, finalize
from tests.cli_helpers import WIKI, assert_said, hindsight_posts
from tests.enrich_helpers import stored_enrichments, valid_result
from tests.fakes import FakeChatClient, FakeSink
from tests.helpers import copy_to, dir_with_a_latin1_file, ingest_copy, needs_git

FIX = Path(__file__).parent / "fixtures" / "perplexity"
BASE = FIX / "Wie kann ich aus Perplexity meine Chats exportiere.md"
GROW = FIX / "Wie kann ich aus Perplexity meine Chats exportiere-2.md"   # BASE, grown
LORA = FIX / "How Creating a LoRA for Image Generating AI Works.md"
ING = "2026-06-06T00:00:00+00:00"        # BASE
LATER = "2026-06-08T00:00:00+00:00"      # LORA, so the newest chat
OLD = "2026-06-01T00:00:00+00:00"        # a synthetic third chat, the oldest
AI = json.dumps(valid_result())                                    # tags ["ai"]
HOMELAB = json.dumps(valid_result(tags=["homelab"], topics=[]))    # tags ["homelab"]
NON_LLM = "no [enrich] in spine.toml (non-LLM mode)"
SECTION = "--- enrich ---"                # spine enrich heads its lines with it

_HINDSIGHT = """
[hindsight.main]
url = "http://x"
[sinks.main]
provider = "hindsight"
hindsight = "main"
bank = "knowledge"
"""


class _FrozenClock:
    def monotonic(self) -> float:
        return 100.0


@pytest.fixture(autouse=True)
def frozen_clock(monkeypatch):
    monkeypatch.setattr(runner_module, "time", _FrozenClock())


def _config(tmp_path, text: str, tags: str | None = "ai\nhomelab\n",
            name: str = "spine.toml") -> Path:
    """A spine.toml of `text` plus an [enrich] block whose tag list `tags.txt` (next to it)
    holds `tags`; tags=None leaves the file out."""
    if tags is not None:
        (tmp_path / "tags.txt").write_text(tags, encoding="utf-8")
    p = tmp_path / name
    p.write_text(text + '\n[enrich]\nbase_url = "http://llm"\nmodel = "m"\ntags = "tags.txt"\n',
                 encoding="utf-8")
    return p


def _ssot(tmp_path):
    """BASE (last turn at ING) and LORA (at LATER, the newest chat) in a fresh SSOT, and a
    spine.toml with [enrich] (tags ai, homelab) for it; returns (db, cfg, base, lora)."""
    db = tmp_path / "t.db"
    log = EventLog(db)
    ingest_copy(BASE, source="perplexity", log=log, now=ING)
    (base,) = log.document_ids()
    ingest_copy(LORA, source="perplexity", log=log, now=LATER)
    (lora,) = set(log.document_ids()) - {base}
    log.close()
    return db, _config(tmp_path, f'db = "{db}"\n'), base, lora


def _client(monkeypatch, client):
    """Every LLM client the CLI builds is `client` (a list of replies makes a FakeChatClient)."""
    if isinstance(client, list):
        client = FakeChatClient(client)
    monkeypatch.setattr(wiring, "build_llm_client", lambda cfg: client)
    return client


class _PerChat(FakeChatClient):
    """Answers each chat by what its request contains: the reply of the first key found."""

    def __init__(self, replies_by_key: dict):
        super().__init__([])
        self.replies_by_key = replies_by_key

    def complete(self, messages, response_format):
        user = messages[1]["content"]
        self._replies = [next(r for key, r in self.replies_by_key.items() if key in user)]
        return super().complete(messages, response_format)


def _stored(db) -> dict[str, tuple[str, ...]]:
    """document_id -> tags of every stored enrichment."""
    return {e.document_id: e.tags for e in stored_enrichments(db)}


def _last_run(db):
    runlog = RunLog(db)
    try:
        return runlog.last()[0]
    finally:
        runlog.close()


def _n_events(db) -> int:
    log = EventLog(db)
    try:
        return log.stats()["count"]
    finally:
        log.close()


def _summary(**counts) -> str:
    values = {"total": 0, "enriched": 0, "skipped": 0, "failed": 0, "left": 0, "split": 0,
              "repaired": 0, "input_tokens": 0, "output_tokens": 0, "seconds": 0}
    values.update(counts)
    return " ".join(f"{k}={v}" for k, v in values.items())


def _enriched(i: int, n: int, doc: str) -> str:
    return f"[{i}/{n}] {doc} -> enriched parts=1 repairs=0 in=100 out=10 s=0"


# --- spine enrich ---------------------------------------------------------------------------

def test_enrich_without_enrich_block_is_the_non_llm_error(tmp_path, capsys):
    db = tmp_path / "t.db"
    cfg = tmp_path / "spine.toml"
    cfg.write_text(f'db = "{db}"\n', encoding="utf-8")
    assert main(["enrich", "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines() == [f"enrich: {NON_LLM}"]
    r = _last_run(db)
    assert (r.command, r.rc, r.details) == ("enrich", 2, {"error": f"enrich: {NON_LLM}"})


def test_enrich_with_an_unknown_llm_provider_is_rc2(tmp_path, capsys):
    db = tmp_path / "t.db"
    cfg = _config(tmp_path, f'db = "{db}"\n')
    cfg.write_text(cfg.read_text(encoding="utf-8") + 'provider = "bogus"\n', encoding="utf-8")
    assert main(["enrich", "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines() == [
        "enrich: unknown LLM provider 'bogus'; valid: openai"]


def test_enrich_names_a_missing_llm_key_file(tmp_path, monkeypatch, capsys):
    db = tmp_path / "t.db"
    cfg = _config(tmp_path, f'db = "{db}"\n')
    cfg.write_text(cfg.read_text(encoding="utf-8") + 'api_key_file = "secrets/llm.key"\n',
                   encoding="utf-8")
    built = []
    monkeypatch.setattr(wiring, "build_llm_client", lambda enrich: built.append(enrich))
    assert main(["enrich", "--config", str(cfg)]) == 2
    key = tmp_path / "secrets" / "llm.key"
    assert capsys.readouterr().out.splitlines() == [
        f"enrich: the api_key file {str(key)!r} cannot be read (No such file or directory)"]
    assert built == []


def test_enrich_hands_the_llm_client_the_key_from_its_environment_variable(tmp_path, monkeypatch):
    db = tmp_path / "t.db"
    cfg = _config(tmp_path, f'db = "{db}"\n')
    cfg.write_text(cfg.read_text(encoding="utf-8") + 'api_key_env = "SPINE_TEST_LLM_KEY"\n',
                   encoding="utf-8")
    monkeypatch.setenv("SPINE_TEST_LLM_KEY", " s3cr3t\n")
    built = []
    monkeypatch.setattr(wiring, "build_llm_client",
                        lambda enrich: built.append(enrich) or FakeChatClient([]))
    assert main(["enrich", "--config", str(cfg)]) == 0
    assert [enrich.api_key for enrich in built] == ["s3cr3t"]


def test_enrich_with_a_missing_tag_list_is_rc2_without_traceback(tmp_path, monkeypatch,
                                                                 capsys):
    """Review Focus 5: a missing, then an invalid tag list stops `spine enrich` and
    `run --enrich` with a message and rc 2 before anything is read in or sent."""
    knowledge = tmp_path / "ppx"
    knowledge.mkdir()
    shutil.copy(BASE, knowledge)
    db = tmp_path / "t.db"
    cfg = _config(tmp_path, f'db = "{db}"\n[[knowledge]]\npath = "{knowledge}"\n'
                            f'format = "perplexity"\n' + _HINDSIGHT, tags=None)
    tags = tmp_path / "tags.txt"
    missing = f"the [enrich] tag list {str(tags)!r} cannot be read (No such file or directory)"
    assert main(["enrich", "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines() == [f"enrich: {missing}"]
    assert main(["run", "--enrich", "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines() == [f"run: {missing}"]
    error = f"run: {missing}"
    assert _last_run(db).details == {"error": error, "messages": {error: [  # its code kept
        {"code": "tags.own.unreadable",
         "params": {"file": str(tags), "why": "No such file or directory"}}]}}
    assert _n_events(db) == 0                              # nothing was ingested

    tags.write_text("Medical\n", encoding="utf-8")        # readable, but not a tag list
    invalid = (f"the [enrich] tag list is invalid: {tags}:1: tag 'Medical' is not a "
               f"lowercase slug (a-z, 0-9, '-')")
    assert main(["enrich", "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines() == [f"enrich: {invalid}"]
    assert main(["ingest", "--enrich", "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines() == [f"ingest: {invalid}"]
    assert _n_events(db) == 0
    # The app (SPINE_MESSAGES=json) gets the error's code just before it.
    from spine.messages import MESSAGES_ENV
    monkeypatch.setenv(MESSAGES_ENV, "json")
    assert main(["run", "--enrich", "--config", str(cfg)]) == 2
    assert_said(capsys.readouterr().out, "tags.own.invalid", f"run: {invalid}")
    tags.unlink()
    assert main(["enrich", "--config", str(cfg)]) == 2
    assert_said(capsys.readouterr().out, "tags.own.unreadable", f"enrich: {missing}")


def _enrich_keys(cfg: Path, keys: str) -> None:
    """Append `keys` (TOML lines) to the [enrich] block that ends `cfg`."""
    cfg.write_text(cfg.read_text(encoding="utf-8") + keys, encoding="utf-8")


@pytest.mark.parametrize("key", ["prompt", "merge_prompt"])
def test_an_unreadable_or_invalid_prompt_is_rc2_before_anything_is_sent(tmp_path, monkeypatch,
                                                                        capsys, key):
    """A prompt file that cannot be read or whose placeholders are wrong stops `spine enrich`
    and `--enrich` with a message and rc 2: no LLM call, nothing read in, nothing stored."""
    knowledge = tmp_path / "ppx"
    knowledge.mkdir()
    shutil.copy(BASE, knowledge)
    db = tmp_path / "t.db"
    cfg = _config(tmp_path, f'db = "{db}"\n[[knowledge]]\npath = "{knowledge}"\n'
                            f'format = "perplexity"\n' + _HINDSIGHT)
    _enrich_keys(cfg, f'{key} = "my-prompt.md"\n')          # next to the config file
    prompt = tmp_path / "my-prompt.md"
    client = _client(monkeypatch, [AI] * 4)
    invalid = "the [enrich] prompt is invalid: " + str(prompt)
    for content, error in [
            (None, f"the [enrich] prompt {str(prompt)!r} cannot be read "
                   f"(No such file or directory)"),
            ("Gr\u00fc\u00dfe $tags".encode("latin-1"),
             f"the [enrich] prompt {str(prompt)!r} cannot be read ('utf-8' codec can't decode "
             f"byte 0xfc in position 2: invalid start byte)"),
            (b"Tags: $tags, cost $5",
             f"{invalid}: invalid placeholder (use $language, $tags, $topics; "
             f"$$ for a literal $)"),
            (b"Tags: $tags for $customer",
             f"{invalid}: unknown placeholder(s): $customer; allowed: $tags, $language, "
             f"$topics"),
            (b"Write in $language.",
             f"{invalid}: $tags is missing (the model must see the tag list)")]:
        if content is not None:
            prompt.write_bytes(content)
        for argv in (["enrich"], ["run", "--enrich"], ["ingest", "--enrich"]):
            assert main([*argv, "--config", str(cfg)]) == 2
            assert capsys.readouterr().out.splitlines() == [f"{argv[0]}: {error}"]
            assert _last_run(db).details == {"error": f"{argv[0]}: {error}"}
    assert client.calls == []
    assert _n_events(db) == 0 and _stored(db) == {}


def test_custom_prompt_without_topics_is_rc2_before_any_call(tmp_path, monkeypatch, capsys):
    """$topics is required in `prompt`, not in `merge_prompt`."""
    knowledge = tmp_path / "ppx"
    knowledge.mkdir()
    shutil.copy(BASE, knowledge)
    db = tmp_path / "t.db"
    cfg = _config(tmp_path, f'db = "{db}"\n[[knowledge]]\npath = "{knowledge}"\n'
                            f'format = "perplexity"\n' + _HINDSIGHT)
    _enrich_keys(cfg, 'prompt = "my-prompt.md"\n')
    prompt = tmp_path / "my-prompt.md"
    prompt.write_text("Tags: $tags, in $language", encoding="utf-8")
    client = _client(monkeypatch, [AI])
    error = (f"the [enrich] prompt is invalid: {prompt}: $topics is missing "
             f"(the model must see the known topics)")
    for argv in (["enrich"], ["run", "--enrich"], ["ingest", "--enrich"]):
        assert main([*argv, "--config", str(cfg)]) == 2
        assert capsys.readouterr().out.splitlines() == [f"{argv[0]}: {error}"]
        assert _last_run(db).details == {"error": f"{argv[0]}: {error}"}
    assert client.calls == []
    assert _n_events(db) == 0 and _stored(db) == {}

    # The same text as merge_prompt is fine.
    cfg.write_text(cfg.read_text(encoding="utf-8").replace("prompt = ", "merge_prompt = "),
                   encoding="utf-8")
    assert main(["ingest", "--enrich", "--config", str(cfg)]) == 0
    assert len(client.calls) == 1 and len(_stored(db)) == 1


def test_enrich_sends_the_configured_prompts_and_sizes_by_chars_per_token(tmp_path, monkeypatch,
                                                                          capsys):
    db = tmp_path / "t.db"
    log = EventLog(db)
    ingest_copy(BASE, source="perplexity", log=log, now=ING)
    (doc,) = log.document_ids()
    log.close()
    cfg = _config(tmp_path, f'db = "{db}"\n')
    (tmp_path / "prompts").mkdir()
    (tmp_path / "prompts" / "enrich.md").write_text(
        "Per chat, in $language:\n$tags\nKnown topics:\n$topics\n", encoding="utf-8")
    (tmp_path / "prompts" / "merge.md").write_text('Merge like {"title": "..."}, $$0:\n$tags\n',
                                                   encoding="utf-8")
    # 600 tokens at the default 3 characters each: BASE (4119 characters) takes three parts.
    _enrich_keys(cfg, 'prompt = "prompts/enrich.md"\nmerge_prompt = "prompts/merge.md"\n'
                      'max_input_tokens = 600\n')
    parts = [json.dumps(valid_result(title=t)) for t in ("One", "Two", "Three")]
    client = _client(monkeypatch, parts + [AI])
    assert main(["enrich", "--config", str(cfg)]) == 0
    assert [messages[0]["content"] for messages, _ in client.calls] == (
        ["Per chat, in German:\n- ai\n- homelab\nKnown topics:\n(none yet)\n"] * 3
        + ['Merge like {"title": "..."}, $0:\n- ai\n- homelab\n'])
    assert capsys.readouterr().out.splitlines()[1] == (
        f"[1/1] {doc} -> enriched parts=3 repairs=0 in=400 out=40 s=0")

    # At 7 characters per token the same 600 tokens hold the whole chat: one call.
    _enrich_keys(cfg, "chars_per_token = 7.0\n")
    client = _client(monkeypatch, [AI])
    assert main(["enrich", "--all", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines()[1] == _enriched(1, 1, doc)
    assert len(client.calls) == 1


def test_enrich_prompts_in_the_packs_llm_language(tmp_path, monkeypatch):
    # [enrich] language = "en": the system prompt says "in English", not "en".
    db, cfg, _, _ = _ssot(tmp_path)
    (tmp_path / "enrich.md").write_text("Per chat, in $language:\n$tags\n$topics\n",
                                        encoding="utf-8")
    _enrich_keys(cfg, 'prompt = "enrich.md"\nlanguage = "en"\n')
    llm = _client(monkeypatch, [AI, AI])
    assert main(["enrich", "--config", str(cfg)]) == 0
    assert "Per chat, in English:" in llm.calls[0][0][0]["content"]


def test_enrich_refuses_a_pack_it_cannot_use(tmp_path, monkeypatch, capsys):
    """A pack that is no longer there or broken (load_config checked it, but the folder can
    change before enrich reads it) stops `spine enrich` before anything is sent."""
    from spine import cli
    from spine.wiki.language import UnknownPack
    db, cfg, _, _ = _ssot(tmp_path)

    def gone(pack_id, own):
        raise UnknownPack(pack_id, ("en",))

    monkeypatch.setattr(cli, "find_pack", gone)
    llm = _client(monkeypatch, [])
    assert main(["enrich", "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines() == [
        "enrich: no language pack 'de'; available: en"]
    assert llm.calls == []


def test_enrich_reports_tokens_and_records_the_run(tmp_path, monkeypatch, capsys):
    db, cfg, base, lora = _ssot(tmp_path)
    client = _client(monkeypatch, [AI, HOMELAB])
    assert main(["enrich", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines() == [SECTION,
        _enriched(1, 2, lora),                             # newest chat first
        _enriched(2, 2, base),
        _summary(total=2, enriched=2, input_tokens=200, output_tokens=20)]
    assert len(client.calls) == 2
    assert _stored(db) == {lora: ("ai",), base: ("homelab",)}
    r = _last_run(db)
    assert (r.command, r.rc) == ("enrich", 0)
    assert r.details == {"enrich": {
        "n_total": 2, "n_enriched": 2, "n_skipped": 0, "n_failed": 0, "n_left": 0,
        "n_split": 0, "n_repaired": 0, "input_tokens": 200, "output_tokens": 20,
        "seconds": 0.0, "failed": []}}
    assert set(r.details["enrich"]) == {f.name for f in fields(EnrichSummary)}

    # Both are current now: no LLM call, and a skipped chat prints no line.
    assert main(["enrich", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines() == [SECTION, _summary(total=2, skipped=2)]
    assert len(client.calls) == 2
    assert _last_run(db).details["enrich"]["n_skipped"] == 2


def test_enrich_failed_chat_is_rc2_and_the_other_is_stored(tmp_path, monkeypatch, capsys):
    db, cfg, base, lora = _ssot(tmp_path)
    _client(monkeypatch, [AI, RuntimeError("HTTP 500")])
    assert main(["enrich", "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines() == [SECTION,
        _enriched(1, 2, lora),
        f"[2/2] {base} -> FAILED: HTTP 500",
        _summary(total=2, enriched=1, failed=1, input_tokens=100, output_tokens=10),
        f"  FAILED {base}: HTTP 500"]
    assert _stored(db) == {lora: ("ai",)}                  # nothing stored for the failed chat
    r = _last_run(db)
    assert (r.command, r.rc) == ("enrich", 2)
    assert (r.details["enrich"]["n_failed"], r.details["enrich"]["failed"]) == (
        1, [[base, "HTTP 500"]])

    _client(monkeypatch, [HOMELAB])                        # the next run retries only that one
    assert main(["enrich", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines() == [SECTION,
        _enriched(1, 1, base), _summary(total=2, enriched=1, skipped=1, input_tokens=100,
                                        output_tokens=10)]
    assert _stored(db) == {lora: ("ai",), base: ("homelab",)}


def test_enrich_ids_since_and_limit(tmp_path, monkeypatch, capsys):
    db, cfg, base, lora = _ssot(tmp_path)
    client = _client(monkeypatch, _PerChat({"LoRA": AI, "Perplexity": HOMELAB}))

    # --limit caps the chats sent to the LLM; the stale one after it is left for the next run.
    assert main(["enrich", "--limit", "1", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines() == [SECTION,
        _enriched(1, 1, lora), _summary(total=2, enriched=1, left=1, input_tokens=100,
                                        output_tokens=10)]
    assert _stored(db) == {lora: ("ai",)}

    # --since drops the chats whose last turn is older: BASE (ING) is out, LORA (LATER) current.
    assert main(["enrich", "--since", "2026-06-07", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines() == [SECTION, _summary(total=1, skipped=1)]
    assert main(["enrich", "--since", "20260607", "--config", str(cfg)]) == 0   # ISO basic form
    assert capsys.readouterr().out.splitlines() == [SECTION, _summary(total=1, skipped=1)]

    # --all re-enriches every candidate, current or not; with --since only LORA.
    assert main(["enrich", "--all", "--since", "2026-06-07", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines() == [SECTION,
        _enriched(1, 1, lora), _summary(total=1, enriched=1, input_tokens=100,
                                        output_tokens=10)]
    assert _stored(db) == {lora: ("ai",)}
    assert len(client.calls) == 2

    # Explicit IDs, a duplicate included: each chat once, in the given order.
    assert main(["enrich", base, base, "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines() == [SECTION,
        _enriched(1, 1, base), _summary(total=1, enriched=1, input_tokens=100,
                                        output_tokens=10)]
    assert main(["enrich", base, lora, base, "--all", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines() == [SECTION,
        _enriched(1, 2, base), _enriched(2, 2, lora),
        _summary(total=2, enriched=2, input_tokens=200, output_tokens=20)]
    assert len(client.calls) == 5
    assert _stored(db) == {lora: ("ai",), base: ("homelab",)}

    # `spine enrich ID --all` re-enriches just that chat.
    assert main(["enrich", lora, "--all", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines() == [SECTION,
        _enriched(1, 1, lora), _summary(total=1, enriched=1, input_tokens=100,
                                        output_tokens=10)]
    assert len(client.calls) == 6


def test_enrich_unknown_id_or_bad_since_writes_nothing(tmp_path, monkeypatch, capsys):
    db, cfg, base, lora = _ssot(tmp_path)
    log = EventLog(db)
    log.mark_deleted(lora, [lora], ING)                    # on the delete list
    log.close()
    client = _client(monkeypatch, [AI, AI, AI])
    for argv, message in [
            ([base, "perplexity:nope"], "enrich: unknown document: perplexity:nope"),
            ([lora, base], f"enrich: {lora} is deleted"),
            (["--since", "2026-13-01"], "enrich: invalid --since '2026-13-01' (use YYYY-MM-DD)"),
            (["--since", "June"], "enrich: invalid --since 'June' (use YYYY-MM-DD)"),
            (["--limit", "0"], "enrich: --limit must be a positive integer"),
            (["--limit", "-3"], "enrich: --limit must be a positive integer")]:
        assert main(["enrich", *argv, "--config", str(cfg)]) == 2
        assert capsys.readouterr().out.splitlines() == [message]
        r = _last_run(db)
        assert (r.command, r.rc, r.details) == ("enrich", 2, {"error": message})
    assert client.calls == [] and _stored(db) == {}        # no LLM call, nothing stored

    assert main(["enrich", "perplexity:a", "perplexity:b", "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines() == [   # every bad id is named
        "enrich: unknown document: perplexity:a", "enrich: unknown document: perplexity:b"]


# --- --enrich on ingest, import and run -------------------------------------------------------

def test_ingest_and_import_with_enrich_enrich_every_stale_chat(tmp_path, monkeypatch, capsys):
    db = tmp_path / "t.db"
    cfg = _config(tmp_path, f'db = "{db}"\n')
    client = _client(monkeypatch, _PerChat({"LoRA": AI, "Perplexity": HOMELAB}))
    assert main(["ingest", str(copy_to(tmp_path, BASE)), "--source", "perplexity", "--enrich",
                 "--config", str(cfg)]) == 0
    out = capsys.readouterr().out.splitlines()
    (base,) = _stored(db)
    assert out[-2:] == [_enriched(1, 1, base),
                        _summary(total=1, enriched=1, input_tokens=100, output_tokens=10)]
    r = _last_run(db)
    assert (r.command, r.rc) == ("ingest", 0)
    assert list(r.details) == ["ingest", "enrich"]
    assert r.details["ingest"]["n_new"] == 4 and r.details["enrich"]["n_enriched"] == 1

    # A dump of BASE and LORA imported into a fresh SSOT with --enrich: both are enriched.
    assert main(["ingest", str(copy_to(tmp_path, LORA)), "--source", "perplexity",
                 "--config", str(cfg)]) == 0
    dump = tmp_path / "dump.jsonl"
    assert main(["export", str(dump), "--config", str(cfg)]) == 0
    db2 = tmp_path / "fresh.db"
    capsys.readouterr()
    assert main(["import", str(dump), "--db", str(db2), "--enrich", "--config", str(cfg)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == f"imported events={_n_events(db)} deleted=0 -> {db2}"
    assert out[-1] == _summary(total=2, enriched=2, input_tokens=200, output_tokens=20)
    r = _last_run(db2)
    assert (r.command, r.rc) == ("import", 0)
    assert list(r.details) == ["import", "enrich"] and r.details["enrich"]["n_enriched"] == 2
    lora = next(d for d in _stored(db2) if d != base)
    assert _stored(db2) == {base: ("homelab",), lora: ("ai",)}
    assert len(client.calls) == 3          # BASE was enriched again: a dump has no enrichment


def test_ingest_enrich_goes_on_after_a_rejected_file(tmp_path, monkeypatch):
    folder, _ = dir_with_a_latin1_file(tmp_path, BASE)
    db = tmp_path / "t.db"
    cfg = _config(tmp_path, f'db = "{db}"\n')
    _client(monkeypatch, [AI])
    assert main(["ingest", str(folder), "--source", "perplexity", "--enrich",
                 "--config", str(cfg)]) == 2
    assert list(_stored(db).values()) == [("ai",)]          # the good chat was enriched
    assert _last_run(db).rc == 2


def test_run_with_enrich_orders_ingest_enrich_sync_and_hindsight_gets_the_tags(
        tmp_path, monkeypatch, capsys):
    """Review Focus 1: `run --enrich` ingests, enriches, then syncs, so the Hindsight sink, which
    waits for a current enrichment, gets the chat in the same run, with its tags. When the chat
    grows after its delivery, the next `run --enrich` delivers it grown and with its new tags."""
    knowledge = tmp_path / "ppx"
    knowledge.mkdir()
    shutil.copy(BASE, knowledge)
    db = tmp_path / "t.db"
    cfg = _config(tmp_path, f'db = "{db}"\n[[knowledge]]\npath = "{knowledge}"\n'
                            f'format = "perplexity"\n' + _HINDSIGHT)
    posted = hindsight_posts(monkeypatch)
    _client(monkeypatch, [AI, HOMELAB])

    assert main(["run", "--enrich", "--config", str(cfg)]) == 0
    out = capsys.readouterr().out.splitlines()
    (doc,) = _stored(db)
    total = next(i for i, line in enumerate(out) if line.startswith("TOTAL "))
    assert total < out.index("--- enrich ---") < out.index(_enriched(1, 1, doc)) < out.index(
        "--- sync ---")
    assert [(p["document_id"], p["tags"]) for p in posted] == [(doc, ["ai"])]
    r = _last_run(db)
    assert (r.command, r.rc) == ("run", 0)
    assert list(r.details) == ["ingest", "enrich", "sinks"]       # one record, stage by stage
    assert (r.details["enrich"]["n_enriched"], r.details["sinks"]["main"]["n_deferred"]) == (1, 0)

    shutil.copy(GROW, knowledge)                                  # the chat goes on
    assert main(["run", "--enrich", "--config", str(cfg)]) == 0
    assert len(posted) == 2
    assert (posted[1]["document_id"], posted[1]["tags"]) == (doc, ["homelab"])
    assert "Ratelimit" in posted[1]["content"] and "Ratelimit" not in posted[0]["content"]
    assert _stored(db) == {doc: ("homelab",)}


def test_run_with_enrich_and_a_tags_filter_routes_by_tag(tmp_path, monkeypatch):
    knowledge = tmp_path / "ppx"
    knowledge.mkdir()
    shutil.copy(BASE, knowledge)
    shutil.copy(LORA, knowledge)
    db = tmp_path / "t.db"
    cfg = _config(tmp_path, f'db = "{db}"\n[[knowledge]]\npath = "{knowledge}"\n'
                            f'format = "perplexity"\n' + """
[hindsight.ai]
url = "http://x"
[sinks.ai]
provider = "hindsight"
hindsight = "ai"
bank = "ai"
tags = ["ai"]

[hindsight.homelab]
url = "http://x"
[sinks.homelab]
provider = "hindsight"
hindsight = "homelab"
bank = "homelab"
tags = ["homelab"]
""")
    sinks = {}
    monkeypatch.setattr(wiring, "build_sink", lambda resolved, prepared: (
        sinks.setdefault(resolved.config.bank, FakeSink(namespace=resolved.config.bank))))
    _client(monkeypatch, _PerChat({"LoRA": AI, "Perplexity": HOMELAB}))
    assert main(["run", "--enrich", "--config", str(cfg)]) == 0
    stored = _stored(db)
    (lora,) = [d for d, tags in stored.items() if tags == ("ai",)]
    (base,) = [d for d, tags in stored.items() if tags == ("homelab",)]
    assert sinks["ai"].tags_by_doc == {lora: ("ai",)}
    assert sinks["homelab"].tags_by_doc == {base: ("homelab",)}
    counts = _last_run(db).details["sinks"]
    assert (counts["ai"]["n_excluded"], counts["homelab"]["n_excluded"]) == (1, 1)


def test_run_with_enrich_still_syncs_when_one_chat_fails(tmp_path, monkeypatch, capsys):
    knowledge = tmp_path / "ppx"
    knowledge.mkdir()
    shutil.copy(BASE, knowledge)
    shutil.copy(LORA, knowledge)
    db = tmp_path / "t.db"
    cfg = _config(tmp_path, f'db = "{db}"\n[[knowledge]]\npath = "{knowledge}"\n'
                            f'format = "perplexity"\n' + _HINDSIGHT)
    posted = hindsight_posts(monkeypatch)
    _client(monkeypatch, _PerChat({"LoRA": AI, "Perplexity": RuntimeError("HTTP 500")}))
    assert main(["run", "--enrich", "--config", str(cfg)]) == 2
    out = capsys.readouterr().out.splitlines()
    (lora,) = _stored(db)
    log = EventLog(db)
    (base,) = set(log.document_ids()) - {lora}
    log.close()
    assert f"  FAILED {base}: HTTP 500" in out and "--- sync ---" in out
    assert [(p["document_id"], p["tags"]) for p in posted] == [(lora, ["ai"])]   # delivered
    r = _last_run(db)
    assert (r.command, r.rc) == ("run", 2)
    assert r.details["enrich"]["failed"] == [[base, "HTTP 500"]]
    main_sink = r.details["sinks"]["main"]
    assert (main_sink["n_items"], main_sink["n_deferred"]) == (1, 1)   # the failed chat waits


def _run_config(tmp_path):
    """BASE and LORA in a [[knowledge]] folder, a Hindsight sink and [enrich]; returns (db, cfg)."""
    knowledge = tmp_path / "ppx"
    knowledge.mkdir()
    shutil.copy(BASE, knowledge)
    shutil.copy(LORA, knowledge)
    db = tmp_path / "t.db"
    return db, _config(tmp_path, f'db = "{db}"\n[[knowledge]]\npath = "{knowledge}"\n'
                                 f'format = "perplexity"\n' + _HINDSIGHT)


def _enrich_counters(out: str) -> list[tuple[int, int]]:
    """The (i, n) of the counter lines in the `--- enrich ---` section of `out`, as the app reads
    them (spine_app.actions.next_progress)."""
    counters, inside = [], False
    for line in out.splitlines():
        if line.startswith("--- "):
            inside = line == "--- enrich ---"
        elif inside and (m := re.match(r"\[(\d+)/(\d+)\] ", line)):
            counters.append((int(m[1]), int(m[2])))
    return counters


def test_run_limit_enriches_at_most_n_and_records_the_rest(tmp_path, monkeypatch, capsys):
    db, cfg = _run_config(tmp_path)
    posted = hindsight_posts(monkeypatch)
    client = _client(monkeypatch, _PerChat({"LoRA": AI, "Perplexity": HOMELAB}))

    assert main(["run", "--enrich", "--limit", "1", "--config", str(cfg)]) == 0
    r = _last_run(db)
    assert (r.command, r.rc) == ("run", 0)
    assert (r.details["enrich"]["n_enriched"], r.details["enrich"]["n_left"]) == (1, 1)
    assert len(client.calls) == 1 and len(_stored(db)) == 1
    assert r.details["sinks"]["main"]["n_deferred"] == 1          # the other chat waits
    # The counter runs over the chats this run sends, so the app's bar fills.
    assert _enrich_counters(capsys.readouterr().out) == [(1, 1)]

    assert main(["run", "--enrich", "--limit", "1", "--config", str(cfg)]) == 0
    r = _last_run(db)
    assert (r.details["enrich"]["n_enriched"], r.details["enrich"]["n_left"]) == (1, 0)
    assert _enrich_counters(capsys.readouterr().out) == [(1, 1)]  # the current chat: no line
    assert len(client.calls) == 2 and len(_stored(db)) == 2
    assert len(posted) == 2                                       # now both are delivered


def test_run_limit_needs_enrich(tmp_path, monkeypatch, capsys):
    db, cfg = _run_config(tmp_path)
    client = _client(monkeypatch, [AI, AI])
    message = "run: --limit needs --enrich"
    assert main(["run", "--limit", "1", "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines() == [message]
    r = _last_run(db)
    assert (r.command, r.rc, r.details) == ("run", 2, {"error": message})
    assert _n_events(db) == 0 and client.calls == []              # nothing read in or sent


def test_run_limit_must_be_positive(tmp_path, monkeypatch, capsys):
    db, cfg = _run_config(tmp_path)
    client = _client(monkeypatch, [AI, AI])
    message = "run: --limit must be a positive integer"
    for limit in ("0", "-3"):
        assert main(["run", "--enrich", "--limit", limit, "--config", str(cfg)]) == 2
        assert capsys.readouterr().out.splitlines() == [message]
        r = _last_run(db)
        assert (r.command, r.rc, r.details) == ("run", 2, {"error": message})
    assert _n_events(db) == 0 and client.calls == []              # nothing read in or sent


def test_run_skip_needs_enrich(tmp_path, monkeypatch, capsys):
    db, cfg = _run_config(tmp_path)
    client = _client(monkeypatch, [AI, AI])
    message = "run: --skip needs --enrich"
    assert main(["run", "--skip", "perplexity:x", "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines() == [message]
    r = _last_run(db)
    assert (r.command, r.rc, r.details) == ("run", 2, {"error": message})
    assert _n_events(db) == 0 and client.calls == []              # nothing read in or sent


def test_run_skip_with_limit_takes_the_next_chat(tmp_path, monkeypatch, capsys):
    db, cfg, base, lora = _ssot(tmp_path)
    log = EventLog(db)
    q = finalize(RawEvent("perplexity", "perplexity:old", "user", "Which port?", OLD, "original",
                          {"title": "Old"}), prev_id=None, ingested_at=OLD)
    log.append([q])
    log.close()
    empty = tmp_path / "empty"
    empty.mkdir()
    cfg = _config(tmp_path, f'db = "{db}"\n[[knowledge]]\npath = "{empty}"\n'
                            f'format = "perplexity"\n' + _HINDSIGHT)
    hindsight_posts(monkeypatch)
    client = _client(monkeypatch, _PerChat({"LoRA": AI, "Perplexity": HOMELAB}))
    # Three stale chats, newest first lora, base, old: lora skipped, so --limit 1 takes base.
    assert main(["run", "--enrich", "--limit", "1", "--skip", lora, "--skip", "perplexity:gone",
                 "--config", str(cfg)]) == 0
    assert len(client.calls) == 1 and _stored(db) == {base: ("homelab",)}
    enrich = _last_run(db).details["enrich"]
    assert (enrich["n_total"], enrich["n_enriched"], enrich["n_left"]) == (2, 1, 1)
    assert _summary(total=2, enriched=1, left=1, input_tokens=100, output_tokens=10) \
        in capsys.readouterr().out


def test_enrich_skip(tmp_path, monkeypatch, capsys):
    db, cfg, base, lora = _ssot(tmp_path)
    client = _client(monkeypatch, [AI])
    assert main(["enrich", "--skip", lora, "--config", str(cfg)]) == 0
    assert len(client.calls) == 1 and list(_stored(db)) == [base]


def test_ingest_with_enrich_but_no_block_errors_before_ingesting(tmp_path, monkeypatch, capsys):
    base = copy_to(tmp_path, BASE).resolve()          # stays: nothing reads it in
    (tmp_path / "empty").mkdir()
    monkeypatch.chdir(tmp_path / "empty")                  # no ./spine.toml -> no [enrich]
    db = tmp_path / "t.db"
    assert main(["ingest", str(base), "--source", "perplexity", "--db", str(db),
                 "--enrich"]) == 2
    assert capsys.readouterr().out.splitlines() == [f"ingest: {NON_LLM}"]
    assert _n_events(db) == 0
    assert _last_run(db).details == {"error": f"ingest: {NON_LLM}"}

    dump = tmp_path / "dump.jsonl"
    src = tmp_path / "src.db"
    other = copy_to(tmp_path, BASE, "other.md")
    assert main(["ingest", str(other), "--source", "perplexity", "--db", str(src)]) == 0
    assert main(["export", str(dump), "--db", str(src)]) == 0
    capsys.readouterr()
    assert main(["import", str(dump), "--db", str(db), "--enrich"]) == 2
    assert capsys.readouterr().out.splitlines() == [f"import: {NON_LLM}"]
    assert _n_events(db) == 0

    cfg = tmp_path / "run.toml"
    cfg.write_text(f'db = "{db}"\n[[knowledge]]\npath = "{base}"\n'
                   f'format = "perplexity"\n' + _HINDSIGHT, encoding="utf-8")
    assert main(["run", "--enrich", "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines() == [f"run: {NON_LLM}"]
    assert _n_events(db) == 0


def test_a_prefix_of_a_flag_is_not_read_as_it(capsys):
    # Not read as an abbreviation of --replay: every parser has allow_abbrev=False.
    with pytest.raises(SystemExit) as exc:
        main(["run", "--repl"])
    assert exc.value.code == 2
    assert "unrecognized arguments: --repl" in capsys.readouterr().err


# --- the wiki's vocabulary -------------------------------------------------------------------

_KNOWN = "- Known topics (other names for the same topic in parentheses):\n"
_REUSE = "  Reuse a known topic only if it names what the chat is about"

_TEAM = """
[sinks.team]
provider = "wiki"
repo = "team"
"""

# The home wiki `wiki` and a team wiki `team`, each in the repo of its name next to spine.toml.
_TWO_WIKIS = WIKI + 'home = true\n' + _TEAM


def _system_messages(client) -> list[str]:
    return [messages[0]["content"] for messages, _ in client.calls]


def _known(db, document_id: str) -> list[tuple[str, bool]]:
    """(raw, known) of every topic of the stored enrichment of `document_id`."""
    store = EnrichStore(db)
    try:
        return [(t["raw"], t["known"]) for t in store.get(document_id).result["topics"]]
    finally:
        store.close()


@needs_git
def test_enrich_sends_the_wikis_vocabulary(tmp_path, monkeypatch):
    """The CLI reads the vocabulary from the wiki's working copy: the topics of topics.toml with
    their aliases, and every topic with at least the sink's vocabulary_chats chats. The system
    message lists it (topics outside the tag list left out), and a raw label among its ids and
    aliases is stored as known."""
    from tests.wiki_helpers import init_repo
    repo = init_repo(tmp_path / "wiki")
    (repo / "_meta").mkdir()
    (repo / "_meta" / "topics.toml").write_text(
        '[topics."ai/topic-layer"]\naliases = ["ai/topics"]\n\n[topics."garden/roses"]\n',
        encoding="utf-8")
    db = tmp_path / "t.db"
    log = EventLog(db)
    ingest_copy(BASE, source="perplexity", log=log, now=ING)
    (doc,) = log.document_ids()
    log.close()
    cfg = _config(tmp_path, f'db = "{db}"\n' + WIKI)
    client = _client(monkeypatch, [AI])
    assert main(["enrich", "--config", str(cfg)]) == 0
    (system,) = _system_messages(client)
    assert f"{_KNOWN}- ai/topic-layer (also: ai/topics)\n{_REUSE}" in system
    assert "garden/roses" not in system                       # garden is not a tag
    assert _known(db, doc) == [("ai/topic-layer", True), ("ai/hindsight", False)]

    # The wiki writes the chat file; ai/hindsight has one chat, below the default of 2.
    assert main(["sync", "--config", str(cfg)]) == 0
    client = _client(monkeypatch, [AI])
    assert main(["enrich", "--all", "--config", str(cfg)]) == 0
    (system,) = _system_messages(client)
    assert f"{_KNOWN}- ai/topic-layer (also: ai/topics)\n{_REUSE}" in system

    # vocabulary_chats = 1 at the sink: one chat is enough.
    cfg = _config(tmp_path, f'db = "{db}"\n' + WIKI + "vocabulary_chats = 1\n")
    client = _client(monkeypatch, [AI])
    assert main(["enrich", "--all", "--config", str(cfg)]) == 0
    (system,) = _system_messages(client)
    assert f"{_KNOWN}- ai/hindsight\n- ai/topic-layer (also: ai/topics)\n{_REUSE}" in system
    assert _known(db, doc) == [("ai/topic-layer", True), ("ai/hindsight", True)]


@needs_git
def test_enrich_gets_the_vocabulary_of_every_wiki(tmp_path, monkeypatch):
    """With several wikis the enrichment reuses the topics of every one: their vocabularies are
    merged, every topic once with the aliases of all of them. A topic only the team wiki has
    reaches $topics, and a raw label naming it is stored as known."""
    from tests.wiki_helpers import init_repo
    for name, topics in (("wiki", '[topics."ai/topic-layer"]\naliases = ["ai/topics"]\n'),
                         ("team", '[topics."ai/topic-layer"]\naliases = ["ai/layers"]\n\n'
                                  '[topics."ai/hindsight"]\n')):
        repo = init_repo(tmp_path / name)
        (repo / "_meta").mkdir()
        (repo / "_meta" / "topics.toml").write_text(topics, encoding="utf-8")
    db = tmp_path / "t.db"
    log = EventLog(db)
    ingest_copy(BASE, source="perplexity", log=log, now=ING)
    (doc,) = log.document_ids()
    log.close()
    cfg = _config(tmp_path, f'db = "{db}"\n' + _TWO_WIKIS)
    client = _client(monkeypatch, [AI])
    assert main(["enrich", "--config", str(cfg)]) == 0
    (system,) = _system_messages(client)
    assert (f"{_KNOWN}- ai/hindsight\n- ai/topic-layer (also: ai/layers, ai/topics)\n{_REUSE}"
            in system)
    assert _known(db, doc) == [("ai/topic-layer", True), ("ai/hindsight", True)]


@needs_git
@pytest.mark.parametrize("broken", ["missing repo", "invalid topics"])
def test_an_unreadable_side_wiki_leaves_out_only_its_vocabulary(tmp_path, monkeypatch, capsys,
                                                                 broken):
    """A side wiki whose vocabulary cannot be read (a missing repo, an invalid topics.toml: say
    a colleague's typo in a shared wiki) does not stop the enrichment: a WARNING names its sink
    and the reason, the vocabulary of the home wiki still reaches $topics, the side wiki's does
    not, and the command goes on (`run --enrich` reads in, enriches and syncs the home wiki) and
    ends with rc 2. The run log keeps the warning. The wikis filter by tag, so the tag list
    matters to their sync too: a side wiki whose tags are left out warns once in `run --enrich`
    (its sync does not repeat what the enrichment said) and once in a `run` without it."""
    from tests.wiki_helpers import init_repo
    home = init_repo(tmp_path / "wiki")
    (home / "_meta").mkdir()
    (home / "_meta" / "topics.toml").write_text(
        '[topics."ai/topic-layer"]\naliases = ["ai/topics"]\n', encoding="utf-8")
    wikis = WIKI + 'home = true\ntags = ["ai"]\n' + _TEAM + 'tags = ["ai"]\n'
    left_out = []                     # the warnings of the tag list, before the vocabulary's
    if broken == "missing repo":
        reason = f"wiki repo {tmp_path / 'team'} does not exist (run spine wiki init)"
        left_out = ["sink 'team': no working copy (run spine wiki init); its tags are left out"]
    else:
        team = init_repo(tmp_path / "team")
        (team / "_meta").mkdir()
        topics = team / "_meta" / "topics.toml"
        topics.write_text('[topics."ai/team-only"]\nalias = ["ai/x"]\n', encoding="utf-8")
        reason = (f"the wiki's topics are invalid: {topics}: [topics.'ai/team-only'] unknown "
                  f"key(s): alias; valid: aliases, see_also")
    knowledge = tmp_path / "ppx"
    knowledge.mkdir()
    shutil.copy(BASE, knowledge)
    db = tmp_path / "t.db"
    cfg = _config(tmp_path, f'db = "{db}"\n[[knowledge]]\npath = "{knowledge}"\n'
                            f'format = "perplexity"\n' + wikis)

    def warning(cmd: str) -> str:
        return f"{cmd}: sink 'team': {reason}; enriching without its topics"

    def warnings(cmd: str) -> list[str]:
        return [f"{cmd}: {w}" for w in left_out] + [warning(cmd)]

    client = _client(monkeypatch, [AI])
    assert main(["run", "--enrich", "--config", str(cfg)]) == 2
    out = capsys.readouterr().out.splitlines()
    assert out[:len(warnings("run"))] == [f"WARNING: {w}" for w in warnings("run")]
    assert out.count(f"WARNING: {warning('run')}") == 1
    assert not set(out) & {f"WARNING: {w}" for w in left_out}   # no repeat by the sync
    (system,) = _system_messages(client)                    # enriched all the same
    assert f"{_KNOWN}- ai/topic-layer (also: ai/topics)\n{_REUSE}" in system
    assert "ai/team-only" not in system
    (doc,) = _stored(db)
    assert _known(db, doc) == [("ai/topic-layer", True), ("ai/hindsight", False)]
    (chat_file,) = home.glob("chats/*/perplexity-*.md")      # read in, enriched and synced
    r = _last_run(db)
    assert (r.command, r.rc) == ("run", 2)
    coded = ["messages"] if left_out else []               # coded warnings: their codes
    assert list(r.details) == ["warnings", "ingest", "enrich", "sinks", *coded]
    assert r.details["warnings"] == warnings("run")         # the sync does not repeat them
    if left_out:
        assert r.details["messages"] == {
            f"run: {left_out[0]}": [{"code": "tags.sink.no_copy", "params": {"name": "team"}}],
            warning("run"): [{"code": "wiki.no_working_copy",
                              "params": {"path": str(tmp_path / "team")}}],
            f"sink 'team': {reason}": [{"code": "wiki.no_working_copy",     # its sync's error
                                        "params": {"path": str(tmp_path / "team")}}]}
    assert (r.details["ingest"]["n_new"], r.details["enrich"]["n_enriched"]) == (4, 1)
    assert r.details["sinks"]["wiki"]["n_items"] == 1

    client = _client(monkeypatch, [AI])
    assert main(["enrich", "--all", "--config", str(cfg)]) == 2
    out = capsys.readouterr().out.splitlines()
    assert out[:len(warnings("enrich"))] == [f"WARNING: {w}" for w in warnings("enrich")]
    assert out[-1] == _summary(total=1, enriched=1, input_tokens=100, output_tokens=10)
    (system,) = _system_messages(client)
    assert f"{_KNOWN}- ai/topic-layer (also: ai/topics)\n{_REUSE}" in system
    assert "ai/team-only" not in system
    r = _last_run(db)
    assert (r.command, r.rc, list(r.details)) == ("enrich", 2, ["warnings", "enrich", *coded])
    assert r.details["warnings"] == warnings("enrich")

    # Nothing new to read in, nothing stale: the warning alone makes it rc 2.
    assert main(["ingest", "--enrich", "--config", str(cfg)]) == 2
    out = capsys.readouterr().out.splitlines()
    assert out[:len(warnings("ingest"))] == [f"WARNING: {w}" for w in warnings("ingest")]
    assert out[-1] == _summary(total=1, skipped=1)
    assert _last_run(db).details["warnings"] == warnings("ingest")

    if left_out:                      # without the enrichment, the sync warns them itself
        assert main(["run", "--config", str(cfg)]) == 2
        out = capsys.readouterr().out.splitlines()
        assert [out.count(f"WARNING: {w}") for w in left_out] == [1] * len(left_out)
        assert _last_run(db).details["warnings"] == left_out


def _team_wiki_with_tags(tmp_path, tags: str):
    """The home wiki `wiki` and the team wiki `team` (its _meta/tags.txt holding `tags`, its
    topics.toml the topic kunden/projekt-x), and BASE in a fresh SSOT with a spine.toml whose own
    tag list is "ai"; returns (db, cfg, doc, the team's tag file)."""
    from tests.wiki_helpers import init_repo
    init_repo(tmp_path / "wiki")
    team = init_repo(tmp_path / "team")
    (team / "_meta").mkdir()
    (team / "_meta" / "topics.toml").write_text('[topics."kunden/projekt-x"]\n',
                                                encoding="utf-8")
    tag_file = team / "_meta" / "tags.txt"
    tag_file.write_text(tags, encoding="utf-8")
    db = tmp_path / "t.db"
    log = EventLog(db)
    ingest_copy(BASE, source="perplexity", log=log, now=ING)
    (doc,) = log.document_ids()
    log.close()
    return db, _config(tmp_path, f'db = "{db}"\n' + _TWO_WIKIS, tags="ai\n"), doc, tag_file


@needs_git
def test_enrich_offers_the_team_wikis_tags(tmp_path, monkeypatch):
    """The tags of a wiki's _meta/tags.txt join the own list: the system message offers them
    with their hints, the wiki's topics in them are no longer left out of the vocabulary, and
    a result naming one of them is valid."""
    db, cfg, doc, _ = _team_wiki_with_tags(tmp_path, "kunden: customers\n")
    kunden = json.dumps(valid_result(tags=["kunden"],
                                     topics=[{"raw": "kunden/projekt-x", "role": "primary"}]))
    client = _client(monkeypatch, [kunden])
    assert main(["enrich", "--config", str(cfg)]) == 0
    (system,) = _system_messages(client)
    assert "- ai\n- kunden: customers" in system
    assert f"{_KNOWN}- kunden/projekt-x\n{_REUSE}" in system
    assert _stored(db) == {doc: ("kunden",)}


@needs_git
def test_enrich_warns_on_an_invalid_side_wiki_tag_file(tmp_path, monkeypatch, capsys):
    """A side wiki whose _meta/tags.txt is invalid (a colleague's typo) leaves out only its
    tags: a WARNING names its sink, the enrichment runs with the other lists, rc 2."""
    db, cfg, doc, tag_file = _team_wiki_with_tags(tmp_path, "Kunden\n")
    client = _client(monkeypatch, [AI])
    assert main(["enrich", "--config", str(cfg)]) == 2
    out = capsys.readouterr().out.splitlines()
    warning = (f"enrich: sink 'team': its tag list _meta/tags.txt is invalid: {tag_file}:1: "
               f"tag 'Kunden' is not a lowercase slug (a-z, 0-9, '-'); its tags are left out")
    assert out[0] == f"WARNING: {warning}"
    (system,) = _system_messages(client)
    assert "kunden" not in system.lower()
    assert _stored(db) == {doc: ("ai",)}
    r = _last_run(db)
    assert (r.command, r.rc, r.details["warnings"]) == ("enrich", 2, [warning])
    # The app (SPINE_MESSAGES=json) gets the warning's code just before it.
    from spine.messages import MESSAGES_ENV
    monkeypatch.setenv(MESSAGES_ENV, "json")
    assert main(["enrich", "--config", str(cfg)]) == 2
    assert_said(capsys.readouterr().out, "tags.side.invalid", f"WARNING: {warning}")


@needs_git
def test_an_unreadable_home_wiki_still_stops_before_anything(tmp_path, monkeypatch, capsys):
    """The home wiki's vocabulary is a must: when it cannot be read (a missing repo, an invalid
    topics.toml), `spine enrich` and `--enrich` stop with rc 2 and name it, though the side wiki
    (declared first here) reads fine; nothing is read in or sent to the LLM."""
    from tests.wiki_helpers import init_repo
    init_repo(tmp_path / "team")
    knowledge = tmp_path / "ppx"
    knowledge.mkdir()
    shutil.copy(BASE, knowledge)
    db = tmp_path / "t.db"
    head = f'db = "{db}"\n[[knowledge]]\npath = "{knowledge}"\nformat = "perplexity"\n'
    side_first = _TEAM + WIKI + "home = true\n"
    client = _client(monkeypatch, [AI] * 9)
    topics = tmp_path / "wiki" / "_meta" / "topics.toml"
    cases = [
        (side_first, f"wiki repo {tmp_path / 'wiki'} does not exist (run spine wiki init)"),
        (side_first, f"the wiki's topics are invalid: {topics}: [topics.'ai/a'] unknown key(s): "
                     f"alias; valid: aliases, see_also")]
    for wikis, reason in cases:
        if reason.startswith("the wiki's topics"):
            init_repo(tmp_path / "wiki")
            topics.parent.mkdir()
            topics.write_text('[topics."ai/a"]\nalias = ["ai/x"]\n', encoding="utf-8")
        cfg = _config(tmp_path, head + wikis)
        for argv in (["enrich"], ["run", "--enrich"], ["ingest", "--enrich"]):
            assert main([*argv, "--config", str(cfg)]) == 2
            error = f"{argv[0]}: sink 'wiki': {reason}"
            assert capsys.readouterr().out.splitlines() == [error]
            details = _last_run(db).details
            assert details["error"] == error
            if reason.startswith("wiki repo"):              # a coded reason: its code kept
                assert details["messages"] == {error: [{"code": "wiki.no_working_copy",
                                                        "params": {"path": str(tmp_path / "wiki")}}]}
            else:
                assert set(details) == {"error"}
    assert client.calls == []
    assert _n_events(db) == 0 and _stored(db) == {}


def test_enrich_without_wiki_says_none_yet(tmp_path, monkeypatch):
    """Without a wiki sink (a Hindsight sink does not count) the shipped prompt shows `(none yet)`
    under the known topics, and no topic is known."""
    db, _, base, lora = _ssot(tmp_path)
    cfg = _config(tmp_path, f'db = "{db}"\n' + _HINDSIGHT)
    client = _client(monkeypatch, [AI, AI])
    assert main(["enrich", "--config", str(cfg)]) == 0
    systems = _system_messages(client)
    assert len(systems) == 2
    for system in systems:
        assert f"{_KNOWN}(none yet)\n{_REUSE}" in system
    assert _known(db, base) == _known(db, lora) == [("ai/topic-layer", False),
                                                    ("ai/hindsight", False)]


@needs_git
def test_enrich_with_broken_topics_toml_is_rc2_before_any_call(tmp_path, monkeypatch, capsys):
    """Review Focus 3: a broken topics.toml (invalid TOML, an alias at two topics, an unknown
    key) stops `spine enrich` and `--enrich` with the file and the reason, rc 2, before anything
    is read in or sent to the LLM."""
    from tests.wiki_helpers import init_repo
    knowledge = tmp_path / "ppx"
    knowledge.mkdir()
    shutil.copy(BASE, knowledge)
    db = tmp_path / "t.db"
    repo = init_repo(tmp_path / "wiki")
    (repo / "_meta").mkdir()
    topics = repo / "_meta" / "topics.toml"
    cfg = _config(tmp_path, f'db = "{db}"\n[[knowledge]]\npath = "{knowledge}"\n'
                            f'format = "perplexity"\n' + WIKI)
    client = _client(monkeypatch, [AI] * 9)
    invalid = f"sink 'wiki': the wiki's topics are invalid: {topics}: "
    for content, reason in [
            ('[topics."ai/a"\n', "invalid TOML: "),
            ('[topics."ai/a"]\naliases = ["ai/x"]\n[topics."ai/b"]\naliases = ["ai/x"]\n',
             "'ai/x' names both 'ai/a' and 'ai/b'"),
            ('[topics."ai/a"]\nalias = ["ai/x"]\n',
             "[topics.'ai/a'] unknown key(s): alias; valid: aliases, see_also")]:
        topics.write_text(content, encoding="utf-8")
        for argv in (["enrich"], ["run", "--enrich"], ["ingest", "--enrich"]):
            assert main([*argv, "--config", str(cfg)]) == 2
            (line,) = capsys.readouterr().out.splitlines()
            assert line.startswith(f"{argv[0]}: {invalid}{reason}")
            if not reason.endswith(": "):
                assert line == f"{argv[0]}: {invalid}{reason}"
            assert _last_run(db).details == {"error": line}

    # A topics.toml that cannot be read at all (here a directory of that name): no traceback.
    topics.unlink()
    topics.mkdir()
    for argv in (["enrich"], ["run", "--enrich"], ["ingest", "--enrich"]):
        assert main([*argv, "--config", str(cfg)]) == 2
        assert capsys.readouterr().out.splitlines() == [
            f"{argv[0]}: {invalid}cannot be read (Is a directory)"]
    assert client.calls == []
    assert _n_events(db) == 0 and _stored(db) == {}


def _coded(out: str) -> list[str]:
    """The lines of `out` with each coded message's JSON line (SPINE_MESSAGES=json) as its code
    in brackets: `[code]`."""
    from spine.messages import parse_line
    return [f"[{message.code}]" if (message := parse_line(line)) else line
            for line in out.splitlines()]


def test_a_cut_off_answer_has_its_code_before_its_lines(tmp_path, monkeypatch, capsys):
    # For the app (SPINE_MESSAGES=json) the code of a cut-off answer stands before each line
    # that names it; without the variable the lines are as they were (the test above).
    from spine.enrich.llm import Completion
    from spine.messages import MESSAGES_ENV
    db, cfg, base, lora = _ssot(tmp_path)
    _client(monkeypatch, [AI, Completion("{", "length", 100, 10)])
    monkeypatch.setenv(MESSAGES_ENV, "json")
    assert main(["enrich", "--config", str(cfg)]) == 2
    cut = ("output cut off at max_output_tokens: run spine check --enrich (it finds what turns "
           "the model's thinking off, or says what is left), or raise [enrich] max_output_tokens")
    assert _coded(capsys.readouterr().out) == [
        SECTION, _enriched(1, 2, lora),
        "[enrich.answer_cut]", f"[2/2] {base} -> FAILED: {cut}",
        _summary(total=2, enriched=1, failed=1, input_tokens=200, output_tokens=20),
        "[enrich.answer_cut]", f"  FAILED {base}: {cut}"]
    assert _last_run(db).details["enrich"]["failed"] == [[base, cut]]


def test_a_missing_wiki_repo_has_its_code_before_its_line(tmp_path, monkeypatch, capsys):
    from spine.messages import MESSAGES_ENV
    db, _, _, _ = _ssot(tmp_path)
    _client(monkeypatch, [AI] * 4)
    monkeypatch.setenv(MESSAGES_ENV, "json")
    error = f"sink 'wiki': wiki repo {tmp_path / 'wiki'} does not exist (run spine wiki init)"
    # The home wiki's vocabulary stops the enrichment; the sync refuses the sink.
    cfg = _config(tmp_path, f'db = "{db}"\n' + WIKI)
    assert main(["enrich", "--config", str(cfg)]) == 2
    assert _coded(capsys.readouterr().out) == ["[wiki.no_working_copy]", f"enrich: {error}"]
    assert main(["sync", "--config", str(cfg)]) == 2
    out = _coded(capsys.readouterr().out)
    assert out[out.index(error) - 1] == "[wiki.no_working_copy]"


def test_enrich_with_a_missing_wiki_repo_is_rc2(tmp_path, monkeypatch, capsys):
    """A wiki repo that does not exist stops `spine enrich` and `--enrich` with rc 2 before any
    LLM call: without it the vocabulary would silently be empty. A wiki sink without repo is an
    error of spine.toml."""
    db, _, _, _ = _ssot(tmp_path)
    client = _client(monkeypatch, [AI] * 4)
    cfg = _config(tmp_path, f'db = "{db}"\n' + WIKI)
    error = f"sink 'wiki': wiki repo {tmp_path / 'wiki'} does not exist (run spine wiki init)"
    for argv in (["enrich"], ["run", "--enrich"]):
        assert main([*argv, "--config", str(cfg)]) == 2
        assert capsys.readouterr().out.splitlines() == [f"{argv[0]}: {error}"]
        assert _last_run(db).details == {"error": f"{argv[0]}: {error}", "messages": {
            f"{argv[0]}: {error}": [{"code": "wiki.no_working_copy",
                                     "params": {"path": str(tmp_path / "wiki")}}]}}

    # A wiki with a forge gets its working copy from `spine wiki init`, so the hint names that.
    forge = ('[wikis.wiki]\nweb_url = "https://forgejo.example/me/wiki"\n'
             'repo_url = "https://forgejo.example/me/wiki.git"\nforge = "forgejo"\n'
             + WIKI + 'wiki = "wiki"\n')
    cfg = _config(tmp_path, f'db = "{db}"\n' + forge)
    error = (f"sink 'wiki': wiki repo {tmp_path / 'wiki'} does not exist "
             f"(run spine wiki init)")
    for argv in (["enrich"], ["run", "--enrich"]):
        assert main([*argv, "--config", str(cfg)]) == 2
        assert capsys.readouterr().out.splitlines() == [f"{argv[0]}: {error}"]

    cfg = _config(tmp_path, f'db = "{db}"\n' + WIKI.replace('repo = "wiki"\n', ""))
    for argv in (["enrich"], ["run", "--enrich"]):
        assert main([*argv, "--config", str(cfg)]) == 2
        assert capsys.readouterr().out.splitlines() == [
            "config error: [sinks.wiki]: provider 'wiki' needs repo"]
    assert client.calls == [] and _stored(db) == {}


@needs_git
def test_enrich_with_a_bad_chat_date_in_the_wiki_runs(tmp_path, monkeypatch, capsys):
    """A chat file whose chat_date was broken by hand is unreadable: it does not count for the
    vocabulary, and `spine enrich` runs instead of ending in a traceback (with three chats the
    topic model compares their dates for the promotion)."""
    from tests.wiki_helpers import init_repo
    repo = init_repo(tmp_path / "wiki")
    (repo / "chats" / "2026").mkdir(parents=True)
    for name, chat_date in (("perplexity-aaaaaaaa.md", "06.06.2026"),
                            ("perplexity-bbbbbbbb.md", "2026-06-07"),
                            ("perplexity-cccccccc.md", "2026-06-08")):
        (repo / "chats" / "2026" / name).write_text(
            f'---\nchat_id: "perplexity:{name[11:19]}"\nchat_date: "{chat_date}"\n'
            f'content_fingerprint: "fp"\ntopics: ["ai/hindsight"]\n---\n', encoding="utf-8")
    db, _, base, lora = _ssot(tmp_path)
    cfg = _config(tmp_path, f'db = "{db}"\n' + WIKI)
    client = _client(monkeypatch, [AI, AI])
    assert main(["enrich", "--config", str(cfg)]) == 0
    systems = _system_messages(client)
    assert len(systems) == 2
    assert f"{_KNOWN}- ai/hindsight\n{_REUSE}" in systems[0]   # the two readable chats
    assert set(_stored(db)) == {base, lora}


@needs_git
def test_enrich_sends_the_corrected_summary_of_a_grown_chat(tmp_path, monkeypatch):
    """A summary corrected by hand (`spine wiki edit`) goes into the next enrichment of the chat
    once it grew, though the chat file is now of an older state of the chat."""
    from tests.wiki_helpers import init_repo, user_messages
    init_repo(tmp_path / "wiki")
    db = tmp_path / "t.db"
    log = EventLog(db)
    ingest_copy(BASE, source="perplexity", log=log, now=ING)
    (doc,) = log.document_ids()
    log.close()
    cfg = _config(tmp_path, f'db = "{db}"\n' + WIKI + "maintain_pages = false\n")
    _client(monkeypatch, [AI])
    assert main(["enrich", "--config", str(cfg)]) == 0
    assert main(["sync", "--config", str(cfg)]) == 0
    body = tmp_path / "body.md"
    body.write_text("# Summary\n\nCorrected by hand: the export runs weekly.\n", encoding="utf-8")
    assert main(["wiki", "edit", doc, "--file", str(body), "--config", str(cfg)]) == 0
    log = EventLog(db)
    ingest_copy(GROW, source="perplexity", log=log, now="2026-06-09T00:00:00+00:00")
    log.close()
    client = _client(monkeypatch, [AI])
    assert main(["enrich", "--config", str(cfg)]) == 0
    (message,) = user_messages(client)
    assert ("<previous_summary>\n# Summary\n\nCorrected by hand: the export runs weekly.\n"
            "</previous_summary>") in message


@needs_git
def test_enrich_fresh_sends_no_previous_summary(tmp_path, monkeypatch):
    """--fresh writes each summary from the chat alone: a corrected home-wiki file does not go
    along; without it, it does."""
    from tests.wiki_helpers import init_repo, user_messages
    init_repo(tmp_path / "wiki")
    db = tmp_path / "t.db"
    log = EventLog(db)
    ingest_copy(BASE, source="perplexity", log=log, now=ING)
    (doc,) = log.document_ids()
    log.close()
    cfg = _config(tmp_path, f'db = "{db}"\n' + WIKI + "maintain_pages = false\n")
    _client(monkeypatch, [AI])
    assert main(["enrich", "--config", str(cfg)]) == 0
    assert main(["sync", "--config", str(cfg)]) == 0
    body = tmp_path / "body.md"
    body.write_text("# Summary\n\nCorrected by hand: the export runs weekly.\n", encoding="utf-8")
    assert main(["wiki", "edit", doc, "--file", str(body), "--config", str(cfg)]) == 0
    client = _client(monkeypatch, [AI])
    assert main(["enrich", "--all", "--fresh", "--config", str(cfg)]) == 0
    (message,) = user_messages(client)
    assert "<previous_summary>" not in message
    client = _client(monkeypatch, [AI])
    assert main(["enrich", "--all", "--config", str(cfg)]) == 0
    (message,) = user_messages(client)
    assert "<previous_summary>\n# Summary\n\nCorrected by hand: the export runs weekly.\n" in message


def test_enrich_prints_its_section(tmp_path, monkeypatch, capsys):
    """`spine enrich` heads its counter lines with `--- enrich ---` as `run --enrich` does, so
    the app's run panel names the section; once."""
    db, cfg, base, lora = _ssot(tmp_path)
    _client(monkeypatch, [AI, AI])
    assert main(["enrich", "--config", str(cfg)]) == 0
    out = capsys.readouterr().out
    assert out.count("--- enrich ---") == 1
    assert out.index("--- enrich ---") < out.index(_enriched(1, 2, lora))
    assert _enrich_counters(out) == [(1, 2), (2, 2)]
