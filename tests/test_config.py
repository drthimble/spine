# tests/test_config.py
import pytest

from spine.config import Config, ConfigError, KnowledgeEntry, SinkConfig, load_config


def _write(tmp_path, text):
    p = tmp_path / "spine.toml"
    p.write_text(text, encoding="utf-8")
    return p


def test_load_full_config(tmp_path):
    p = _write(tmp_path, """
db = "my.db"

[[knowledge]]
path = "/data/ppx"
format = "perplexity"

[[knowledge]]
path = "/data/gpt"
format = "chatgpt"

[[sink]]
name = "main"
provider = "hindsight"
base_url = "http://host:8989"
bank = "knowledge"
api_key = "tok"
""")
    cfg = load_config(p)
    assert cfg.db == str(p.resolve().parent / "my.db")   # relative db anchored to config dir
    assert cfg.knowledge == [
        KnowledgeEntry(path="/data/ppx", format="perplexity"),   # absolute paths kept as-is
        KnowledgeEntry(path="/data/gpt", format="chatgpt"),
    ]
    assert cfg.sinks == {"main": SinkConfig(name="main", provider="hindsight",
                                            base_url="http://host:8989", bank="knowledge",
                                            api_key="tok")}


def test_relative_db_anchored_to_config_dir(tmp_path):
    p = _write(tmp_path, 'db = "knowledge/spine.db"\n')
    assert load_config(p).db == str(p.resolve().parent / "knowledge" / "spine.db")


def test_absolute_and_tilde_db_not_reanchored(tmp_path):
    assert load_config(_write(tmp_path, 'db = "/abs/x.db"\n')).db == "/abs/x.db"
    from pathlib import Path
    expanded = load_config(_write(tmp_path, 'db = "~/x.db"\n')).db
    assert expanded == str(Path("~/x.db").expanduser())   # ~ expanded, not anchored


def test_relative_taxonomy_anchored_to_config_dir(tmp_path):
    p = _write(tmp_path, '[tagger]\ntaxonomy = "tags.txt"\n')
    assert load_config(p).tagger.taxonomy == str(p.resolve().parent / "tags.txt")


def test_absolute_taxonomy_not_reanchored(tmp_path):
    p = _write(tmp_path, '[tagger]\ntaxonomy = "/abs/tags.txt"\n')
    assert load_config(p).tagger.taxonomy == "/abs/tags.txt"


def test_missing_file_raises(tmp_path):
    with pytest.raises(ConfigError, match="not found"):
        load_config(tmp_path / "nope.toml")


def test_db_optional_and_sink_optional(tmp_path):
    p = _write(tmp_path, """
[[knowledge]]
path = "/data/gpt"
format = "chatgpt"
""")
    cfg = load_config(p)
    assert cfg.db is None
    assert cfg.sinks == {}
    assert len(cfg.knowledge) == 1


def test_knowledge_entry_requires_path_and_format(tmp_path):
    p = _write(tmp_path, """
[[knowledge]]
path = "/data/gpt"
""")
    with pytest.raises(ConfigError, match="path.*format|format"):
        load_config(p)


def test_unknown_format_rejected_with_valid_list(tmp_path):
    p = _write(tmp_path, """
[[knowledge]]
path = "/x"
format = "bogus"
""")
    with pytest.raises(ConfigError, match="chatgpt|perplexity"):
        load_config(p)


def test_invalid_toml_raises(tmp_path):
    p = _write(tmp_path, "db = = =\n")
    with pytest.raises(ConfigError, match="invalid TOML"):
        load_config(p)


def test_sink_async_sources_and_timeout(tmp_path):
    p = _write(tmp_path, """
[[sink]]
name = "main"
provider = "hindsight"
base_url = "http://h:8989"
bank = "k"
async_sources = ["claude-code"]
timeout = 300
""")
    cfg = load_config(p)
    assert cfg.sinks["main"].async_sources == ("claude-code",)
    assert cfg.sinks["main"].timeout == 300.0


def test_sink_async_sources_unknown_is_rejected(tmp_path):
    p = _write(tmp_path, """
[[sink]]
name = "main"
provider = "hindsight"
async_sources = ["claude_code"]
""")
    with pytest.raises(ConfigError, match="claude-code"):   # error lists the valid names
        load_config(p)


def test_sink_timeout_must_be_a_positive_number(tmp_path):
    for bad in ('"soon"', "0", "-5", "true"):
        p = _write(tmp_path, f'[[sink]]\nname = "main"\nprovider = "hindsight"\ntimeout = {bad}\n')
        with pytest.raises(ConfigError, match="timeout"):
            load_config(p)


def test_sink_async_sources_default_empty(tmp_path):
    p = _write(tmp_path, """
[[sink]]
name = "main"
provider = "hindsight"
""")
    cfg = load_config(p)
    assert cfg.sinks["main"].async_sources == () and cfg.sinks["main"].timeout is None


def test_load_tagger_config(tmp_path):
    p = _write(tmp_path, """
[tagger]
taxonomy = "tags.txt"
base_url = "http://local:11434/v1"
model = "qwen2.5:3b"
api_key = "tok"
min_confidence = 0.5
max_tags = 3
max_chars = 2000
""")
    from spine.config import TaggerConfig
    cfg = load_config(p)
    assert cfg.tagger == TaggerConfig(
        taxonomy=str(p.resolve().parent / "tags.txt"), base_url="http://local:11434/v1",
        model="qwen2.5:3b", api_key="tok", min_confidence=0.5, max_tags=3, max_chars=2000)


def test_tagger_optional_and_defaults(tmp_path):
    p = _write(tmp_path, '[tagger]\ntaxonomy = "tags.txt"\n')
    cfg = load_config(p)
    assert cfg.tagger.taxonomy == str(p.resolve().parent / "tags.txt")
    assert cfg.tagger.min_confidence == 0.0 and cfg.tagger.max_tags is None
    # absent section -> None
    assert load_config(_write(tmp_path, 'db = "x.db"\n')).tagger is None


def test_tagger_rejects_bad_min_confidence(tmp_path):
    p = _write(tmp_path, '[tagger]\nmin_confidence = 2.0\n')
    with pytest.raises(ConfigError, match="min_confidence"):
        load_config(p)


from spine.config import resolve_routing


def test_sink_routing_keys_parsed(tmp_path):
    p = _write(tmp_path, """
[[sink]]
name = "main"
provider = "hindsight"
tags = ["Medical", "Legal"]
include_untagged = true
require_tags = true
""")
    cfg = load_config(p)
    assert cfg.sinks["main"].tags == ("Medical", "Legal")
    assert cfg.sinks["main"].include_untagged is True
    assert cfg.sinks["main"].require_tags is True


def test_sink_routing_defaults(tmp_path):
    p = _write(tmp_path, '[[sink]]\nname = "main"\nprovider = "hindsight"\n')
    cfg = load_config(p)
    assert cfg.sinks["main"].tags == () and cfg.sinks["main"].include_untagged is False
    assert cfg.sinks["main"].require_tags is None          # unset in TOML -> None (tri-state)


def test_sink_tags_must_be_list_of_strings(tmp_path):
    p = _write(tmp_path, '[[sink]]\nname = "main"\nprovider = "hindsight"\ntags = "Medical"\n')
    with pytest.raises(ConfigError, match="tags"):
        load_config(p)


def test_sink_require_tags_and_include_untagged_must_be_bool(tmp_path):
    p1 = _write(tmp_path, '[[sink]]\nname = "main"\nprovider = "hindsight"\nrequire_tags = 1\n')
    with pytest.raises(ConfigError, match="require_tags"):
        load_config(p1)
    p2 = _write(tmp_path,
                '[[sink]]\nname = "main"\nprovider = "hindsight"\ninclude_untagged = "yes"\n')
    with pytest.raises(ConfigError, match="include_untagged"):
        load_config(p2)


def test_multiple_sinks_parsed_in_declaration_order(tmp_path):
    p = _write(tmp_path, """
[[sink]]
name = "med"
provider = "hindsight"
base_url = "http://h:8989"
bank = "med"
tags = ["Medical"]

[[sink]]
name = "all"
provider = "hindsight"
base_url = "http://h:8989"
bank = "all"
""")
    cfg = load_config(p)
    assert list(cfg.sinks) == ["med", "all"]          # declaration order preserved
    assert cfg.sinks["med"].tags == ("Medical",) and cfg.sinks["med"].bank == "med"
    assert cfg.sinks["all"].tags == () and cfg.sinks["all"].bank == "all"


def test_duplicate_sink_name_rejected(tmp_path):
    p = _write(tmp_path, """
[[sink]]
name = "dup"
provider = "hindsight"

[[sink]]
name = "dup"
provider = "hindsight"
""")
    with pytest.raises(ConfigError, match="duplicate name 'dup'"):
        load_config(p)


def test_sink_requires_non_empty_name(tmp_path):
    p = _write(tmp_path, '[[sink]]\nprovider = "hindsight"\n')        # no name
    with pytest.raises(ConfigError, match="name"):
        load_config(p)
    p2 = _write(tmp_path, '[[sink]]\nname = ""\nprovider = "hindsight"\n')   # blank name
    with pytest.raises(ConfigError, match="name"):
        load_config(p2)


def test_bare_sink_table_points_at_new_syntax(tmp_path):
    # The pre-multi-sink `[sink]` form parses as a dict, not an array — give a clear migration
    # message instead of a cryptic type error.
    p = _write(tmp_path, '[sink]\nprovider = "hindsight"\n')
    with pytest.raises(ConfigError, match=r"\[\[sink\]\]"):
        load_config(p)


def test_resolve_routing_filter_implies_require_tags():
    assert resolve_routing(("Medical",), None, False) == (("Medical",), True, False)


def test_resolve_routing_explicit_standalone_and_off():
    assert resolve_routing((), True, False) == ((), True, False)      # catch-all gate
    assert resolve_routing((), None, False) == ((), False, False)     # nothing on
    assert resolve_routing((), False, False) == ((), False, False)    # explicit off, no filter


def test_resolve_routing_filter_plus_explicit_false_raises():
    with pytest.raises(ConfigError, match="require_tags"):
        resolve_routing(("Medical",), False, False)


def test_resolve_routing_include_untagged_needs_filter():
    with pytest.raises(ConfigError, match="include_untagged"):
        resolve_routing((), None, True)
