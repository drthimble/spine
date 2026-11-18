"""The app's texts in its languages: a catalog per language (en.toml, the reference, and
de.toml with the same keys and placeholders), read once, and the choice of a browser's language.

A catalog's TOML tables name its keys (`[nav]` `chats = "Chats"` is the key "nav.chats"). A text
is plain text with named placeholders (`{name}`); a key ending in `_html` may carry markup, whose
parameters the web layer escapes all the same. A plural is a table of the forms `one` and
`other`, chosen by t(…, count=n). A list of texts (the names of the weekdays and months) is read
with list(). Which language a request gets, and what a missing key does there, is the web layer's
(spine_app.web.language); this module needs no Flask."""
from __future__ import annotations

import tomllib
from collections.abc import Mapping
from functools import cache
from importlib import resources

LANGUAGES = ("en", "de")
DEFAULT_LANGUAGE = "en"
# Each language in its own name, so the switcher is found without knowing the other one.
LANGUAGE_NAMES = {"en": "English", "de": "Deutsch"}
# Prefixes of keys built at run time, never a literal key of t(): core.<code> is the text of a
# coded message of the core (spine.messages.CODES), format.names.<format> the name of a source
# format (spine_app.web.filters.format_name). The catalog test counts them as used and checks
# each prefix's keys on its own.
DYNAMIC_PREFIXES = ("core.", "format.")


class MissingKey(KeyError):
    """A key the catalog has no text for."""


def text_key(key: str, /) -> str:
    """`key` as it is: a key of the catalog named where its text cannot be made yet (a table of
    a module, read before any request has a language), whose text t() makes where it is shown.
    The catalog test counts the literal key of a text_key() call as used, as it does a t()'s."""
    return key


class KeyedText(str):
    """A text of the catalog made where no request has a language (the app's own messages for
    spine.toml: app_table, config_edit): its English text, as the terminal and the log show it,
    holding its key and parameters, which a page shows in its language
    (spine_app.web.language.core_text). As a CodedText, only the object itself holds them. The
    catalog test counts the literal key a KeyedText is made of as used, as it does a t()'s."""
    key: str
    params: dict[str, str]

    def __new__(cls, key: str, /, **params) -> KeyedText:
        params = {name: str(value) for name, value in params.items()}
        self = super().__new__(cls, catalog(DEFAULT_LANGUAGE).t(key, **params))
        self.key = key
        self.params = params
        return self


class Catalog:
    """The texts of one language: `texts` maps each dotted key to its text, `lists` each key of
    a list (a TOML array of texts) to its texts."""

    def __init__(self, lang: str, tree: Mapping[str, object]) -> None:
        self.lang = lang
        self.texts: dict[str, str] = {}
        self.lists: dict[str, tuple[str, ...]] = {}
        self._flatten(tree, "")

    def _flatten(self, tree: Mapping[str, object], prefix: str) -> None:
        for name, value in tree.items():
            key = prefix + name
            if isinstance(value, Mapping):
                self._flatten(value, key + ".")
            elif isinstance(value, str):
                self.texts[key] = value
            elif isinstance(value, list) and all(isinstance(item, str) for item in value):
                self.lists[key] = tuple(value)
            else:
                raise TypeError(f"{self.lang}: {key} is no text, no table and no list of texts")

    def t(self, key: str, /, count: int | None = None, **params) -> str:
        """The text of `key` with `params` filled in, each as str(); braces in a value stay as
        they are. With `count` the plural form `key.one` (count == 1) or `key.other`, with
        `count` as a parameter as well. MissingKey when there is no such text."""
        if count is not None:
            key = f"{key}.{'one' if count == 1 else 'other'}"
            params["count"] = count
        try:
            text = self.texts[key]
        except KeyError:
            raise MissingKey(f"{key} (not in {self.lang}.toml)") from None
        return text.format_map({name: str(value) for name, value in params.items()})

    def list(self, key: str, /) -> list[str]:
        """The texts of the list `key`, in their order (a copy). MissingKey when there is no
        such list (a key of a text included)."""
        try:
            return [*self.lists[key]]
        except KeyError:
            raise MissingKey(f"{key} (no list in {self.lang}.toml)") from None


@cache
def catalog(lang: str) -> Catalog:
    """The catalog of `lang` (one of LANGUAGES), read from <lang>.toml once."""
    if lang not in LANGUAGES:
        raise ValueError(f"no catalog for language {lang!r}")
    source = resources.files(__name__).joinpath(f"{lang}.toml").read_text(encoding="utf-8")
    return Catalog(lang, tomllib.loads(source))


def pick_language(cookie: str | None, accept_language: str | None) -> str:
    """The language of a browser: its cookie's when that is one of LANGUAGES (any other value
    counts as none), else the first of LANGUAGES its Accept-Language asks for, by weight and
    then by order (`de-AT` asks for de; `*` and q=0 for none), else DEFAULT_LANGUAGE."""
    if cookie in LANGUAGES:
        return cookie
    asked = []
    for position, entry in enumerate((accept_language or "").split(",")):
        tag, *options = (part.strip() for part in entry.split(";"))
        weight = 1.0
        for option in options:
            name, _, value = option.partition("=")
            if name.strip().lower() == "q":
                try:
                    weight = float(value)
                except ValueError:
                    weight = 0.0
        lang = tag.split("-")[0].lower()
        if lang in LANGUAGES and weight > 0:
            asked.append((-weight, position, lang))
    return min(asked)[2] if asked else DEFAULT_LANGUAGE
