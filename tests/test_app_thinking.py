"""spine_app.thinking: after "Prüfen" of the language model the job writes the setting the core's
check found (its THINKING_LINE) into [enrich] of spine.toml, through config_edit (comments kept),
while the base_url and model checked are still the ones there, and notes what it did as a line of
its output."""
import json
import logging
import sys
import time
from pathlib import Path

import pytest

pytest.importorskip("tomlkit")

from spine.config import load_config                    # noqa: E402
from spine_app.actions import Runner                    # noqa: E402
from spine_app.thinking import (NOTE_HELD, NOTE_MODEL_CHANGED, NOTE_NOT_WRITTEN,  # noqa: E402
                                NOTE_OFF, NOTE_RAISED, apply_thinking, check_enrich_plan)

FAKE = Path(__file__).parent / "app_fake_spine.py"
TIMEOUT = 20.0

LINE = 'thinking-setting: {"model":"m","way":"chat_template_kwargs.enable_thinking",' \
       '"extra_body":{"chat_template_kwargs":{"enable_thinking":false}}}'
RAISE = 'thinking-setting: {"model":"m","max_output_tokens":16384}'
CHECKED = "warn  [enrich]: reachable; model m listed; thinks first; turn it off with [enrich] " \
          "extra_body = { chat_template_kwargs = { enable_thinking = false } }"
ENRICH = '[enrich]\nbase_url = "http://llm:4000"\nmodel = "m"\nareas = "areas.txt"\n'
ENDPOINT = ("http://llm:4000", "m")      # [enrich] base_url and model as checked


def _config(tmp_path, text: str) -> Path:
    path = tmp_path / "spine.toml"
    path.write_text(text, encoding="utf-8")
    return path


def _enrich(path: Path):
    return load_config(path).enrich


def test_the_way_is_merged_into_spine_toml(tmp_path):
    cfg = _config(tmp_path, '# my instance\ndb = "spine.db"\n\n' + ENRICH
                  + 'extra_body = { top_k = 5 }  # set by hand\n# the end\n')
    lines = ["$ spine check --enrich", CHECKED, LINE, "rc=0"]
    assert apply_thinking(cfg, lines, ENDPOINT) == NOTE_OFF
    assert _enrich(cfg).extra_body == {"top_k": 5,
                                       "chat_template_kwargs": {"enable_thinking": False}}
    text = cfg.read_text(encoding="utf-8")
    assert "# my instance" in text and "# set by hand" in text and "# the end" in text


def test_the_way_joins_a_table_written_by_hand(tmp_path):
    # Laid over deep: the way's leaf joins chat_template_kwargs, whose other key stays, and the
    # table stays a table of its own, with its comment.
    cfg = _config(tmp_path, ENRICH + '\n[enrich.extra_body.chat_template_kwargs]\n'
                                     'enable_thinking = true  # mine\nother = 1\n')
    assert apply_thinking(cfg, [LINE], ENDPOINT) == NOTE_OFF
    assert _enrich(cfg).extra_body == {"chat_template_kwargs": {"enable_thinking": False,
                                                                "other": 1}}
    text = cfg.read_text(encoding="utf-8")
    assert "[enrich.extra_body.chat_template_kwargs]" in text and "other = 1" in text
    assert "enable_thinking = false  # mine" in text
    cfg = _config(tmp_path, ENRICH + "extra_body.chat_template_kwargs.other = 1\n")   # dotted
    assert apply_thinking(cfg, [LINE], ENDPOINT) == NOTE_OFF
    assert _enrich(cfg).extra_body == {"chat_template_kwargs": {"enable_thinking": False,
                                                                "other": 1}}


def test_a_new_extra_body_is_an_inline_table(tmp_path):
    cfg = _config(tmp_path, ENRICH)
    assert apply_thinking(cfg, [LINE], ENDPOINT) == NOTE_OFF
    assert _enrich(cfg).extra_body == {"chat_template_kwargs": {"enable_thinking": False}}
    assert "extra_body = {" in cfg.read_text(encoding="utf-8")


def test_a_raise_only_raises(tmp_path):
    cfg = _config(tmp_path, ENRICH + "max_output_tokens = 8192  # out\n")
    assert apply_thinking(cfg, [RAISE], ENDPOINT) == NOTE_RAISED
    assert _enrich(cfg).max_output_tokens == 16384
    assert "# out" in cfg.read_text(encoding="utf-8")
    cfg = _config(tmp_path, ENRICH)                         # the default, 8192
    assert apply_thinking(cfg, [RAISE], ENDPOINT) == NOTE_RAISED
    assert _enrich(cfg).max_output_tokens == 16384
    cfg = _config(tmp_path, ENRICH + "max_output_tokens = 32768\n")
    before = cfg.read_bytes()
    assert apply_thinking(cfg, [RAISE], ENDPOINT) == NOTE_HELD
    assert cfg.read_bytes() == before


def test_held_already_writes_nothing(tmp_path):
    cfg = _config(tmp_path, ENRICH + "extra_body = { top_k = 5, chat_template_kwargs = { "
                                     "enable_thinking = false } }\n")
    before = cfg.read_bytes()
    assert apply_thinking(cfg, [LINE], ENDPOINT) == NOTE_HELD
    assert cfg.read_bytes() == before
    # Held is of the same type: 0 is not false.
    cfg = _config(tmp_path, ENRICH + "extra_body = { chat_template_kwargs = { "
                                     "enable_thinking = 0 } }\n")
    assert apply_thinking(cfg, [LINE], ENDPOINT) == NOTE_OFF
    assert _enrich(cfg).extra_body["chat_template_kwargs"]["enable_thinking"] is False


def test_a_changed_model_is_not_written(tmp_path):
    for text in (ENRICH.replace('model = "m"', 'model = "n"'), 'db = "spine.db"\n'):
        cfg = _config(tmp_path, text)
        before = cfg.read_bytes()
        assert apply_thinking(cfg, [LINE], ENDPOINT) == NOTE_MODEL_CHANGED
        assert apply_thinking(cfg, [RAISE], ENDPOINT) == NOTE_MODEL_CHANGED
        assert cfg.read_bytes() == before


@pytest.mark.parametrize("checked", [("http://other:4000", "m"), ("http://llm:4000", "n"),
                                     (None, "m"), None])
def test_a_changed_address_is_not_written(tmp_path, checked):
    # The same model behind another base_url is another endpoint: a way found for one is not
    # written into the config of the other. None: what was checked is unknown.
    cfg = _config(tmp_path, ENRICH)
    before = cfg.read_bytes()
    assert apply_thinking(cfg, [LINE], checked) == NOTE_MODEL_CHANGED
    assert apply_thinking(cfg, [RAISE], checked) == NOTE_MODEL_CHANGED
    assert cfg.read_bytes() == before


def test_no_line_writes_nothing(tmp_path):
    cfg = _config(tmp_path, ENRICH)
    before = cfg.read_bytes()
    fail = ["$ spine check --enrich",
            "fail  [enrich]: the endpoint answered a test request with HTTP 503",
            "1 problem(s)", "rc=2"]
    assert apply_thinking(cfg, fail, ENDPOINT) is None
    assert apply_thinking(cfg, [], ENDPOINT) is None
    assert apply_thinking(cfg, ["ok    [enrich]: reachable; answers directly", "rc=0"],
                          ENDPOINT) is None
    assert cfg.read_bytes() == before


def test_the_last_line_counts(tmp_path):
    cfg = _config(tmp_path, ENRICH)
    assert apply_thinking(cfg, [RAISE, "x", LINE], ENDPOINT) == NOTE_OFF
    assert _enrich(cfg).max_output_tokens == 8192


@pytest.mark.parametrize("data", ["{not json", "[]", '"x"', '{"model":"m"}',
                                  '{"model":"m","max_output_tokens":true}',
                                  '{"model":"m","max_output_tokens":99999}',
                                  '{"model":"m","max_output_tokens":"16384"}',
                                  '{"model":1,"max_output_tokens":16384}',
                                  '{"model":"m","way":"w","extra_body":[1]}',
                                  '{"model":"m","way":"w","extra_body":{}}',
                                  '{"model":"m","way":"w","extra_body":{"a":null}}',
                                  '{"model":"m","extra_body":{"a":1}}',
                                  '{"model":"m","way":"w","extra_body":{"a":1},'
                                  '"max_output_tokens":16384}'])
def test_a_line_the_app_cannot_read_is_a_warning(tmp_path, caplog, data):
    cfg = _config(tmp_path, ENRICH)
    before = cfg.read_bytes()
    with caplog.at_level(logging.WARNING, logger="spine_app.thinking"):
        assert apply_thinking(cfg, ["thinking-setting: " + data], ENDPOINT) is None
    assert cfg.read_bytes() == before
    assert [record.levelno for record in caplog.records] == [logging.WARNING]


def test_a_spine_toml_that_cannot_be_written_is_said(tmp_path):
    for text, reason in ((ENRICH + "extra_body = 5\n", "extra_body must be a table"),
                         ('enrich = 5\n', "[enrich] must be a table"),
                         (ENRICH + "[[[\n", "spine.toml")):
        cfg = _config(tmp_path, text)
        before = cfg.read_bytes()
        note = apply_thinking(cfg, [LINE], ENDPOINT)
        assert note.startswith(NOTE_NOT_WRITTEN) and reason in note
        assert cfg.read_bytes() == before


def test_a_line_separator_in_the_line_is_kept(tmp_path):
    # The core prints the JSON with ensure_ascii=False: a U+2028 in the model's name stays in the
    # line the runner split, and the app does not split it again.
    cfg = _config(tmp_path, ENRICH.replace('model = "m"', 'model = "m n"'))
    line = LINE.replace('"model":"m"', '"model":"m n"')
    assert apply_thinking(cfg, [line], ("http://llm:4000", "m\u2028n")) == NOTE_OFF
    assert _enrich(cfg).extra_body == {"chat_template_kwargs": {"enable_thinking": False}}


def test_the_plan_runs_check_then_notes(tmp_path):
    home = tmp_path / "inst"
    home.mkdir()
    cfg = _config(home, ENRICH)
    (home / "fake.json").write_text(json.dumps([{"lines": [CHECKED, LINE, "all checks passed"]}]),
                                    encoding="utf-8")
    runner = Runner(cfg, home / "logs", command=(sys.executable, str(FAKE)))
    try:
        job = runner.start("Prüfen: Sprachmodell", check_enrich_plan(cfg))
        assert job.wait(TIMEOUT)
    finally:
        runner.shutdown()
    assert [step.argv for step in job.steps] == [("check", "--enrich")]
    assert job.state == "done" and job.rc == 0
    assert job.tail(2) == ["rc=0", NOTE_OFF]
    assert job.log_path.read_text(encoding="utf-8").splitlines()[-2:] == ["rc=0", NOTE_OFF]
    assert _enrich(cfg).extra_body == {"chat_template_kwargs": {"enable_thinking": False}}


def test_the_plan_notes_nothing_without_a_line(tmp_path):
    home = tmp_path / "inst"
    home.mkdir()
    cfg = _config(home, ENRICH)
    before = cfg.read_bytes()
    (home / "fake.json").write_text(
        json.dumps([{"lines": ["fail  [enrich]: a test request failed: timed out"], "rc": 2}]),
        encoding="utf-8")
    runner = Runner(cfg, home / "logs", command=(sys.executable, str(FAKE)))
    try:
        job = runner.start("Prüfen: Sprachmodell", check_enrich_plan(cfg))
        assert job.wait(TIMEOUT)
    finally:
        runner.shutdown()
    assert job.rc == 2 and job.tail(1) == ["rc=2"]
    assert cfg.read_bytes() == before


def _wait_until(condition, timeout: float = TIMEOUT) -> None:
    """Wait, bounded, until condition() is true."""
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("condition not reached in time")
        time.sleep(0.01)


def test_the_plan_writes_nothing_once_the_address_changed(tmp_path):
    # Saving another base_url with the same model while the check of the old one runs: the way
    # found for the old endpoint is not written into the new one's config (which may refuse it).
    home = tmp_path / "inst"
    home.mkdir()
    cfg = _config(home, ENRICH)
    (home / "fake.json").write_text(
        json.dumps([{"lines": [CHECKED, LINE], "wait_for": "go"}]), encoding="utf-8")
    runner = Runner(cfg, home / "logs", command=(sys.executable, str(FAKE)))
    try:
        job = runner.start("Prüfen: Sprachmodell", check_enrich_plan(cfg))
        _wait_until(lambda: "waiting" in job.tail(100))
        cfg.write_text(ENRICH.replace("http://llm:4000", "http://other:4000"), encoding="utf-8")
        before = cfg.read_bytes()
        (home / "go").touch()
        assert job.wait(TIMEOUT)
    finally:
        runner.shutdown()
    assert job.state == "done" and job.tail(1) == [NOTE_MODEL_CHANGED]
    assert cfg.read_bytes() == before
