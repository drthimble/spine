"""spine_app.config_edit: the app writes spine.toml through the core's check (spec §5.4), keeps
what it does not change (comments, order, sections no form knows), and writes secrets as files of
their own under secrets/. None of it needs Flask; tomlkit comes with the app extra."""
import os
import stat
import sys

import pytest

tomlkit = pytest.importorskip("tomlkit")

from spine.config import load_config                            # noqa: E402
from spine.messages import messages_of                          # noqa: E402
from spine_app import config_edit                               # noqa: E402
from spine_app.config_edit import (ConfigRejected, edit_config, write_secret,  # noqa: E402
                                   write_text_file)
from spine_app.i18n import KeyedText                            # noqa: E402
from spine_app.instance import open_instance                    # noqa: E402
from tests.helpers import AUTHOR_LINE                           # noqa: E402

HAND_WRITTEN = """\
# My own spine.toml: keep this comment.
db = "spine.db"   # next to the file

[[sources]]
path = "chats"    # exported by hand
format = "claude-chat"

[enrich]
base_url = "http://127.0.0.1:4000"
model = "m"
tags = "tags.toml"
"""


@pytest.fixture
def inst(tmp_path):
    return open_instance(None, home=tmp_path / "inst")


def _set_port(port: int):
    def change(doc):
        doc.setdefault("app", tomlkit.table())["port"] = port
    return change


def test_edit_keeps_comments_and_unknown_sections(inst):
    inst.config_path.write_text(HAND_WRITTEN, encoding="utf-8")
    edit_config(inst.config_path, _set_port(8123))
    assert inst.config_path.read_text(encoding="utf-8") == HAND_WRITTEN + "\n[app]\nport = 8123\n"
    assert load_config(inst.config_path).enrich.model == "m"
    assert [p.name for p in inst.home.glob("*spine.toml*")] == ["spine.toml"]


def test_edit_keeps_crlf_line_ends(inst):
    inst.config_path.write_bytes(b'# kept\r\ndb = "spine.db"\r\n[app]\r\nport = 8000\r\n')
    edit_config(inst.config_path, _set_port(8123))
    assert inst.config_path.read_bytes() == b'# kept\r\ndb = "spine.db"\r\n[app]\r\nport = 8123\r\n'


def test_edit_of_a_missing_file_starts_from_an_empty_document(tmp_path):
    config = tmp_path / "spine.toml"
    edit_config(config, lambda doc: doc.add("db", "spine.db"))
    assert config.read_text(encoding="utf-8") == 'db = "spine.db"\n'


@pytest.mark.parametrize("change, message", [
    # The core's message: a key load_config does not know.
    (lambda doc: doc.add("dbb", "x"), "unknown top-level key(s): dbb"),
    # [app]'s message: the core leaves its keys to the app.
    (_set_port(80), "[app] port must be an integer from 1024 to 65535"),
], ids=["core", "app"])
def test_rejected_edit_leaves_the_file_and_no_new_file(inst, change, message):
    inst.config_path.write_text(HAND_WRITTEN, encoding="utf-8")
    before = inst.config_path.read_bytes()
    with pytest.raises(ConfigRejected) as exc:
        edit_config(inst.config_path, change)
    assert message in str(exc.value)
    assert inst.config_path.read_bytes() == before
    assert [p.name for p in inst.home.glob("*spine.toml*")] == ["spine.toml"]


def test_relative_paths_resolve_in_the_same_folder(inst, monkeypatch):
    # The file is checked where it will lie: a relative token_file is anchored to the instance,
    # where write_secret put the token, not to the current folder or a temporary one.
    write_secret(inst, "wiki.token", "t0ken")
    with inst.config_path.open("a", encoding="utf-8") as fh:
        fh.write(AUTHOR_LINE)                                   # a wiki needs the author
    seen = []

    def checked(path):
        config = load_config(path)
        token_file = config.sinks["wiki"].token_file
        seen.append((token_file, os.path.isfile(token_file)))
        return config

    monkeypatch.setattr(config_edit, "load_config", checked)

    def add_wiki(doc):
        config_edit.set_named(doc, "wikis", "wiki", {
            "forge": "forgejo", "web_url": "https://git.example/K/wiki",
            "token_file": "secrets/wiki.token"})
        config_edit.set_named(doc, "sinks", "wiki", {"provider": "wiki", "wiki": "wiki",
                                                     "repo": "wikis/wiki"})

    edit_config(inst.config_path, add_wiki)
    assert seen == [(str(inst.home / "secrets" / "wiki.token"), True)]
    assert load_config(inst.config_path).sinks["wiki"].forge == "forgejo"


@pytest.mark.parametrize("content, code", [(b"[app\nport = 1\n", "config.invalid_toml"),
                                           (b'db = "\xc4.db"\n', "config.not_utf8")],
                         ids=["no TOML", "no UTF-8"])
def test_unparsable_file_is_rejected_unchanged(inst, content, code):
    inst.config_path.write_bytes(content)
    called = []
    with pytest.raises(ConfigRejected) as exc:
        edit_config(inst.config_path, called.append)
    assert [message.code for message in messages_of(exc.value.text)] == [code]
    assert called == []
    assert inst.config_path.read_bytes() == content
    assert [p.name for p in inst.home.glob("*spine.toml*")] == ["spine.toml"]


def test_edit_keeps_the_mode_of_the_file(inst):
    if sys.platform == "win32":
        pytest.skip("POSIX modes")
    inst.config_path.chmod(0o600)
    edit_config(inst.config_path, _set_port(8123))
    assert stat.S_IMODE(inst.config_path.stat().st_mode) == 0o600


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need a right there")
def test_a_linked_file_stays_linked(inst, tmp_path):
    real = tmp_path / "dotfiles.toml"
    inst.config_path.rename(real)
    inst.config_path.symlink_to(real)
    edit_config(inst.config_path, _set_port(8123))
    assert inst.config_path.is_symlink() and "8123" in real.read_text(encoding="utf-8")


def test_write_secret_mode_0600_and_value(inst):
    path = inst.secrets_dir / "hindsight.key"
    path.write_text("old\n", encoding="utf-8")
    if sys.platform != "win32":
        path.chmod(0o644)                   # a file placed by hand: the app tightens it
    assert write_secret(inst, "hindsight.key", "s3cret") == "secrets/hindsight.key"
    assert path.read_text(encoding="utf-8") == "s3cret\n"
    if sys.platform != "win32":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    write_secret(inst, "new.key", "k")
    if sys.platform != "win32":
        assert stat.S_IMODE((inst.secrets_dir / "new.key").stat().st_mode) == 0o600


def test_write_secret_refuses_empty(inst):
    for value in ("", "  \n"):
        with pytest.raises(ValueError):
            write_secret(inst, "x.key", value)
    assert not (inst.secrets_dir / "x.key").exists()


@pytest.mark.parametrize("name", ["", "../x", "a/b", "a\\b", ".hidden", ".."])
def test_write_secret_refuses_a_name_that_is_no_plain_file_name(inst, name):
    with pytest.raises(ValueError):
        write_secret(inst, name, "v")
    assert sorted(p.name for p in inst.home.iterdir()) == ["logs", "secrets", "spine.toml"]


def test_write_text_file_replaces_atomically(tmp_path):
    path = tmp_path / "tags.toml"
    write_text_file(path, "a\n")
    write_text_file(path, "b\r\n")
    assert path.read_bytes() == b"b\r\n"
    assert [p.name for p in tmp_path.iterdir()] == ["tags.toml"]       # no temporary file left


@pytest.mark.parametrize("before, after", [
    # A missing array of tables is started at the end; the comment stays.
    ('db = "x"  # mine\n',
     'db = "x"  # mine\n\n[[sources]]\npath = "p"\nformat = "claude-chat"\n'),
    # An empty one (`sources = []`) is replaced, not left as an inline array.
    ('sources = []\ndb = "x"\n',
     'db = "x"\n\n[[sources]]\npath = "p"\nformat = "claude-chat"\n'),
    # Another entry is added after the last one, above a following table and its comment.
    ('[[sources]]\npath = "a"  # first\nformat = "claude-code"\n\n[enrich]\nmodel = "m"\n',
     '[[sources]]\npath = "a"  # first\nformat = "claude-code"\n\n'
     '[[sources]]\npath = "p"\nformat = "claude-chat"\n\n[enrich]\nmodel = "m"\n'),
    ('[[sources]]\npath = "a"\n\n# --- Where it goes ---\n[sinks.w]\nprovider = "wiki"\n',
     '[[sources]]\npath = "a"\n\n[[sources]]\npath = "p"\nformat = "claude-chat"\n\n'
     '# --- Where it goes ---\n[sinks.w]\nprovider = "wiki"\n'),
    # The entries as an array of inline tables stay one.
    ('sources = [{path = "a"}]\n\n[enrich]\nmodel = "m"\n',
     'sources = [{path = "a"}, {path = "p",format = "claude-chat"}]\n\n[enrich]\nmodel = "m"\n'),
])
def test_append_table_adds_an_entry_to_an_array_of_tables(before, after):
    doc = tomlkit.parse(before)
    config_edit.append_table(doc, "sources", {"path": "p", "format": "claude-chat"})
    assert tomlkit.dumps(doc) == after


@pytest.mark.parametrize("before", ['sources = "x"\n', "sources = 3\n",
                                    '[sources]\npath = "a"\n', 'sources = ["a"]\n'])
def test_append_table_refuses_a_key_that_is_no_array_of_tables(before):
    # A hand-written value of another type is no crash: the form shows why.
    doc = tomlkit.parse(before)
    with pytest.raises(ConfigRejected, match=r"sources must be an array of tables") as exc:
        config_edit.append_table(doc, "sources", {"path": "p", "format": "claude-chat"})
    assert tomlkit.dumps(doc) == before
    # The app's own text, by its key: the form shows it in the page's language.
    assert isinstance(exc.value.text, KeyedText)
    assert (exc.value.text.key, exc.value.text.params) == ("config_edit.not_tables",
                                                           {"key": "sources"})


@pytest.mark.parametrize("before, after", [
    # A missing [key] is started at the end, after a blank line; the comment stays.
    ('db = "x"  # mine\n',
     'db = "x"  # mine\n\n[sinks.team]\nprovider = "wiki"\nrepo = "r"\n'),
    # A table of another name joins the others.
    ('[sinks.home]\nprovider = "wiki"  # mine\nrepo = "h"\n',
     '[sinks.home]\nprovider = "wiki"  # mine\nrepo = "h"\n\n[sinks.team]\nprovider = "wiki"\n'
     'repo = "r"\n'),
    # One of that name: its keys are laid over, the others and the comments stay.
    ('[sinks.team]\nprovider = "wiki"  # mine\nrepo = "old"\napproval = "manual"\n',
     '[sinks.team]\nprovider = "wiki"  # mine\nrepo = "r"\napproval = "manual"\n'),
])
def test_set_named_sets_a_named_table(before, after):
    doc = tomlkit.parse(before)
    config_edit.set_named(doc, "sinks", "team", {"provider": "wiki", "repo": "r"})
    assert tomlkit.dumps(doc) == after


SPINE_TOML = """[app]
x = 1

# The full chats into Hindsight.
[sinks.full]
provider = "hindsight"
hindsight = "mini"

# The summaries into Hindsight.
[sinks.summary]
provider = "hindsight"

# Hindsight servers.
[hindsight.mini]
url = "http://h:8888"
"""


def test_set_named_puts_new_keys_before_the_comment_of_the_next_table():
    doc = tomlkit.parse(SPINE_TOML)
    config_edit.set_named(doc, "sinks", "full", {"content": "full", "hindsight": "mini"})
    assert ('[sinks.full]\nprovider = "hindsight"\nhindsight = "mini"\ncontent = "full"\n\n'
            '# The summaries into Hindsight.\n[sinks.summary]\n') in tomlkit.dumps(doc)


def test_a_new_named_table_keeps_the_next_sections_comment_above_it_and_a_blank_line():
    doc = tomlkit.parse(SPINE_TOML)
    config_edit.set_named(doc, "sinks", "new", {"provider": "wiki"})
    text = tomlkit.dumps(doc)
    assert ('[sinks.summary]\nprovider = "hindsight"\n\n[sinks.new]\nprovider = "wiki"\n\n'
            '# Hindsight servers.\n[hindsight.mini]\n') in text
    config_edit.set_named(doc, "hindsight", "other", {"url": "http://o:1"})
    config_edit.set_named(doc, "wikis", "w", {"web_url": "https://f/a/w"})
    config_edit.set_named(doc, "hindsight", "third", {"url": "http://t:1"})
    text = tomlkit.dumps(doc)
    assert '[hindsight.other]\nurl = "http://o:1"\n\n[hindsight.third]\nurl = "http://t:1"\n\n[wikis.w]\n' in text
    assert text.endswith('[wikis.w]\nweb_url = "https://f/a/w"\n')  # the last one: no blank line at the end


def test_named_tables_is_the_table_of_tables_itself():
    doc = tomlkit.parse('[wikis.a]\nweb_url = "u"\n')
    tables = config_edit.named_tables(doc, "wikis")
    tables["a"]["branch"] = "dev"
    assert doc.unwrap() == {"wikis": {"a": {"web_url": "u", "branch": "dev"}}}
    # A missing one is started (empty), so a name can be looked up in it.
    doc = tomlkit.parse('db = "x"\n')
    assert dict(config_edit.named_tables(doc, "hindsight")) == {}


@pytest.mark.parametrize("before", ['sinks = "x"\n', "sinks = 3\n", "[[sinks]]\nprovider = 'w'\n",
                                    "[sinks]\nprovider = 'wiki'\n",
                                    "sinks = { a = { provider = 'wiki' } }\n"])
def test_named_tables_refuses_a_key_that_is_no_table_of_tables(before):
    doc = tomlkit.parse(before)
    for call in (lambda: config_edit.named_tables(doc, "sinks"),
                 lambda: config_edit.set_named(doc, "sinks", "a", {"provider": "wiki"}),
                 lambda: config_edit.drop_named(doc, "sinks", "a")):
        with pytest.raises(ConfigRejected) as exc:
            call()
        assert isinstance(exc.value.text, KeyedText)
        assert (exc.value.text.key, exc.value.text.params) == (
            "config_edit.not_named_tables", {"key": "sinks"})
    assert tomlkit.dumps(doc) == before


def test_drop_named_takes_a_table_and_an_empty_key_out():
    doc = tomlkit.parse('db = "x"\n\n[sinks.a]\nprovider = "wiki"\n\n[sinks.b]\n'
                        'provider = "radar"\n\n[enrich]\nmodel = "m"\n')
    config_edit.drop_named(doc, "sinks", "a")
    assert doc.unwrap() == {"db": "x", "sinks": {"b": {"provider": "radar"}},
                            "enrich": {"model": "m"}}
    config_edit.drop_named(doc, "sinks", "b")
    assert doc.unwrap() == {"db": "x", "enrich": {"model": "m"}}
    assert "sinks" not in tomlkit.dumps(doc)


@pytest.mark.parametrize("key, name, comment", [
    ("sinks", "full", "# The summaries into Hindsight.\n[sinks.summary]"),
    ("sinks", "summary", "# Hindsight servers.\n[hindsight.mini]"),
])
def test_drop_named_leaves_the_comment_of_the_next_section_above_it(key, name, comment):
    doc = tomlkit.parse(SPINE_TOML)
    config_edit.drop_named(doc, key, name)
    text = tomlkit.dumps(doc)
    assert f"\n\n{comment}\n" in text and f"[{key}.{name}]" not in text
    assert text.count("#") == SPINE_TOML.count("#")


def test_app_table_is_the_table_itself():
    doc = tomlkit.parse('db = "x"\n\n[app]\nport = 47200  # mine\n')
    config_edit.app_table(doc)["thalamus"] = True
    assert tomlkit.dumps(doc) == 'db = "x"\n\n[app]\nport = 47200  # mine\nthalamus = true\n'


def test_app_table_without_one():
    # None, the document unchanged; `create` starts it at the end.
    doc = tomlkit.parse('db = "x"\n')
    assert config_edit.app_table(doc) is None
    assert tomlkit.dumps(doc) == 'db = "x"\n'
    config_edit.app_table(doc, create=True)["enrich_batch"] = 5
    assert tomlkit.dumps(doc) == 'db = "x"\n\n[app]\nenrich_batch = 5\n'


@pytest.mark.parametrize("before", ["app = 3\n", 'app = "x"\n', "app = [1]\n"])
@pytest.mark.parametrize("create", [False, True])
def test_app_table_refuses_an_app_that_is_no_table(before, create):
    doc = tomlkit.parse(before)
    with pytest.raises(ConfigRejected) as exc:
        config_edit.app_table(doc, create=create)
    assert exc.value.text == ConfigRejected.coded("config.app_not_table").text
    assert tomlkit.dumps(doc) == before


PIECE = {"extra_body": {"chat_template_kwargs": {"enable_thinking": False}}}


@pytest.mark.parametrize("before, after", [
    # A new table is an inline table, at the end of the table it joins.
    ('[enrich]\nmodel = "m"  # mine\n\n[app]\nport = 1\n',
     '[enrich]\nmodel = "m"  # mine\nextra_body = {chat_template_kwargs = {enable_thinking = '
     'false}}\n\n[app]\nport = 1\n'),
    # Deep: the other keys of a table in both stay, the piece's keys win, comments stay.
    ('[enrich]\nextra_body = { top_k = 5, chat_template_kwargs = { enable_thinking = true } }'
     '  # mine\n',
     '[enrich]\nextra_body = { top_k = 5, chat_template_kwargs = { enable_thinking = false } }'
     '  # mine\n'),
    # A table written as a table of its own stays one.
    ('[enrich]\nmodel = "m"\n\n[enrich.extra_body]\ntop_k = 5  # k\n',
     '[enrich]\nmodel = "m"\n\n[enrich.extra_body]\ntop_k = 5  # k\n'
     'chat_template_kwargs = {enable_thinking = false}\n'),
    # A key of the piece wins over a value that is no table.
    ('[enrich]\nextra_body = { chat_template_kwargs = "x" }\n',
     '[enrich]\nextra_body = { chat_template_kwargs = {enable_thinking = false} }\n'),
])
def test_lay_over_lays_a_piece_over_a_table_deep(before, after):
    doc = tomlkit.parse(before)
    config_edit.lay_over(doc["enrich"], PIECE)
    assert tomlkit.dumps(doc) == after


def test_keep_only_takes_out_the_keys_kept_lacks_deep():
    # In place: inline tables stay inline, a table of its own keeps its comments.
    doc = tomlkit.parse('[enrich]\nextra_body = { top_k = 5, chat_template_kwargs = { a = 1, '
                        'enable_thinking = false } }  # mine\n\n[enrich.other]\n# note\nx = 1\n'
                        'y = 2\n')
    config_edit.keep_only(doc["enrich"], {"extra_body": {"top_k": 5,
                                                         "chat_template_kwargs": {"a": 1}},
                                          "other": {"x": 1}})
    assert doc.unwrap() == {"enrich": {"extra_body": {"top_k": 5,
                                                      "chat_template_kwargs": {"a": 1}},
                                       "other": {"x": 1}}}
    text = tomlkit.dumps(doc)
    assert "extra_body = { top_k = 5, chat_template_kwargs = { a = 1" in text
    assert "  # mine\n" in text and "[enrich.other]\n# note\nx = 1\n" in text


def test_write_secret_replaces_the_file_instead_of_truncating_it(inst):
    # A reader that has the old file open (or a hard link to it) keeps the old content whole:
    # the new value goes into a new file put in place by os.replace, never truncated in place.
    write_secret(inst, "x.key", "old")
    if sys.platform == "win32":
        pytest.skip("hard links of a file that is replaced")
    os.link(inst.secrets_dir / "x.key", inst.home / "old-link")
    write_secret(inst, "x.key", "new")
    assert (inst.secrets_dir / "x.key").read_text(encoding="utf-8") == "new\n"
    assert (inst.home / "old-link").read_text(encoding="utf-8") == "old\n"
    assert stat.S_IMODE((inst.secrets_dir / "x.key").stat().st_mode) == 0o600
    assert [p.name for p in inst.secrets_dir.iterdir()] == ["x.key"]   # no temporary file left


def _record_sync(monkeypatch) -> list:
    """The os.fsync and os.replace calls of config_edit, in order."""
    calls = []
    real_fsync, real_replace = os.fsync, os.replace

    def fsync(fd):
        calls.append("fsync")
        real_fsync(fd)

    def replace(src, dst):
        calls.append("replace")
        real_replace(src, dst)

    monkeypatch.setattr(config_edit.os, "fsync", fsync)
    monkeypatch.setattr(config_edit.os, "replace", replace)
    return calls


def test_every_write_is_synced_before_it_replaces(inst, tmp_path, monkeypatch):
    calls = _record_sync(monkeypatch)
    edit_config(inst.config_path, _set_port(8123))
    assert calls == ["fsync", "replace"]
    calls.clear()
    write_text_file(tmp_path / "tags.txt", "ai\n")
    assert calls == ["fsync", "replace"]
    calls.clear()
    write_secret(inst, "x.key", "v")
    assert calls == ["fsync", "replace"]


def test_write_text_file_gives_a_new_file_the_mode_of_the_umask(tmp_path):
    if sys.platform == "win32":
        pytest.skip("POSIX modes")
    mask = os.umask(0o027)
    try:
        write_text_file(tmp_path / "tags.txt", "ai\n")
    finally:
        os.umask(mask)
    assert stat.S_IMODE((tmp_path / "tags.txt").stat().st_mode) == 0o640
    (tmp_path / "tags.txt").chmod(0o600)                    # a file that was there keeps its mode
    write_text_file(tmp_path / "tags.txt", "homelab\n")
    assert stat.S_IMODE((tmp_path / "tags.txt").stat().st_mode) == 0o600
