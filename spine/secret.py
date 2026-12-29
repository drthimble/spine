# spine/secret.py
"""Secrets (a forge token, an api_key) never stand in spine.toml: each comes from an environment
variable (`<kind>_env`) or a file of its own (`<kind>_file`), so a spine.toml can be passed on, to
someone who helps, without the secrets. read_secret reads one; its messages name the source,
never the secret."""
# Counterparts: Thalamus' resolve_secret in src/thalamus/core/config.py, Colliculus' _key in colliculus/spine.py.
# The same pattern, adapted to each side: a change to what they share goes to all.
from __future__ import annotations

import os

from spine.errtext import os_reason

# What "does not hold …" calls each kind of secret.
_NOUNS = {"token": "a token", "api_key": "an api_key"}


def is_secret_word(value: str) -> bool:
    """One word of printable ASCII. Anything else would break the Authorization header, and
    http.client would then quote the header value, secret included, in its error."""
    return bool(value) and value.isascii() and value.isprintable() and " " not in value


def read_secret(kind: str, env: str | None, file: str | None) -> str | None:
    """The secret of `kind` ("token" or "api_key") from the environment variable `env` or the
    file `file`, without surrounding whitespace; None when neither is set. Both set, a missing,
    empty or unreadable source, or one that does not hold one word of printable ASCII
    (is_secret_word) is a ValueError naming the source (`<kind>_env NAME`, `the <kind> file
    'PATH'`), never the secret."""
    if env is not None and file is not None:
        raise ValueError(f"{kind}_env or {kind}_file, not both")
    if env is not None:
        secret = os.environ.get(env, "").strip()
        if not secret:
            raise ValueError(f"{kind}_env {env} is not set")
        source = f"{kind}_env {env}"
    elif file is not None:
        try:
            with open(file, encoding="utf-8") as fh:
                secret = fh.read().strip()
        except UnicodeDecodeError:
            raise ValueError(
                f"the {kind} file {file!r} cannot be read (not UTF-8 text)") from None
        except OSError as exc:
            raise ValueError(f"the {kind} file {file!r} cannot be read "
                             f"({os_reason(exc)})") from None
        if not secret:
            raise ValueError(f"the {kind} file {file!r} is empty")
        source = f"the {kind} file {file!r}"
    else:
        return None
    if not is_secret_word(secret):
        raise ValueError(f"{source} does not hold {_NOUNS[kind]} (one word of printable ASCII)")
    return secret
