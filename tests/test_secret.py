# tests/test_secret.py
"""spine.secret: a secret comes from an environment variable or a file of its own, never from
spine.toml, and no message shows it. The forge token's messages are tested through read_token in
tests/test_wiki_forge.py."""
import re

import pytest

from spine.secret import is_secret_word, read_secret


def test_is_secret_word():
    assert is_secret_word("s3cr3t-._~+/=")
    for bad in ("", "abc def", "abc\tdef", "abc\n", "schlüssel"):
        assert not is_secret_word(bad)


def test_read_secret_api_key_messages(tmp_path, monkeypatch):
    monkeypatch.delenv("SPINE_LLM_KEY", raising=False)
    assert read_secret("api_key", None, None) is None
    with pytest.raises(ValueError, match=r"^api_key_env SPINE_LLM_KEY is not set$"):
        read_secret("api_key", "SPINE_LLM_KEY", None)
    monkeypatch.setenv("SPINE_LLM_KEY", " s3cr3t\n")
    assert read_secret("api_key", "SPINE_LLM_KEY", None) == "s3cr3t"
    path = tmp_path / "llm.key"
    path.write_text(" \n")
    with pytest.raises(ValueError, match=f"^{re.escape(f'the api_key file {str(path)!r} is empty')}$"):
        read_secret("api_key", None, str(path))
    path.write_text("abc def\n")
    with pytest.raises(ValueError) as exc:
        read_secret("api_key", None, str(path))
    assert str(exc.value) == f"the api_key file {str(path)!r} does not hold an api_key (one word of printable ASCII)"
    assert "abc" not in str(exc.value)
    path.write_text("  s3cr3t\n")
    assert read_secret("api_key", None, str(path)) == "s3cr3t"
    with pytest.raises(ValueError, match=r"^api_key_env or api_key_file, not both$"):
        read_secret("api_key", "X", str(path))
    missing = tmp_path / "missing.key"
    with pytest.raises(ValueError, match="^" + re.escape(
            f"the api_key file {str(missing)!r} cannot be read (No such file or directory)") + "$"):
        read_secret("api_key", None, str(missing))
