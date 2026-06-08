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

[sink]
provider = "hindsight"
base_url = "http://host:8989"
bank = "knowledge"
api_key = "tok"
""")
    cfg = load_config(p)
    assert cfg.db == "my.db"
    assert cfg.knowledge == [
        KnowledgeEntry(path="/data/ppx", format="perplexity"),
        KnowledgeEntry(path="/data/gpt", format="chatgpt"),
    ]
    assert cfg.sink == SinkConfig(provider="hindsight", base_url="http://host:8989",
                                  bank="knowledge", api_key="tok")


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
    assert cfg.sink is None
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
