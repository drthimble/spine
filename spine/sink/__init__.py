# spine/sink/__init__.py
from __future__ import annotations

from dataclasses import dataclass

from spine.config import SinkConfig, cursor_namespace, is_summary_sink
from spine.sink.base import SinkDocument
from spine.sink.cursor import CursorStore
from spine.sink.hindsight import HindsightSink, HindsightSummarySink
from spine.sink.radar import RadarSink
from spine.sink.runner import Gate, SinkRunner
from spine.sink.wiki import WikiSink
from spine.wiki.git import Author
from spine.wiki.publish import Publisher
from spine.wiki.topics import Rules


@dataclass(frozen=True)
class ResolvedSink:
    """One sink as a command builds it. `config` is its [sinks.<name>] with its api_key read, and
    every value of the sink is read from there: None where the sink gives none, so the
    constructor's default holds. `author` is the top-level author for a wiki (its chat files name
    it; load_config makes sure there is one) and a with_author sink, else None;
    `commit_author` the author of a wiki's commits (spine.toml's author and author_email,
    git.author_of; None without both); `instance` spine.toml's instance for a wiki (it names
    the instance's facts file; None without one), else None; `home` is the home wiki's sink for a sink that takes the
    home wiki's chat files (another wiki, v2-wiki-team-app-design §5.5.5, and a summary sink:
    provider "hindsight" with content = "summary"), else None."""
    config: SinkConfig
    author: str | None = None
    commit_author: Author | None = None
    instance: str | None = None
    home: SinkConfig | None = None


def _given(**values) -> dict:
    """The keyword arguments that have a value; None leaves the constructor's default."""
    return {key: value for key, value in values.items() if value is not None}


def _no_enrichment(document_id: str) -> None:
    """The lookup of a wiki built to delete or check only: it reads no enrichment."""
    return


def _build_hindsight(resolved: ResolvedSink, prepared: dict) -> HindsightSink:
    """A HindsightSink of the resolved sink; with content = "summary" a HindsightSummarySink,
    which reads the home wiki's chat files from `resolved.home`'s repo (load_config guarantees
    a summary sink its home wiki). Any other content (None: the default, "chat") is the
    transcript. Its namespace is cursor_namespace's: the connection and the bank; it creates a
    missing bank on its first delivery unless the sink says create_bank = false."""
    c = resolved.config
    keywords = _given(api_key=c.api_key, timeout=c.timeout, author=resolved.author)
    keywords["namespace"] = cursor_namespace(c)
    keywords["create_bank"] = c.create_bank
    if is_summary_sink(c):
        return HindsightSummarySink(c.base_url, c.bank, home=resolved.home.repo, **keywords)
    return HindsightSink(c.base_url, c.bank, **keywords)


def _build_radar(resolved: ResolvedSink, prepared: dict) -> RadarSink:
    c = resolved.config
    return RadarSink(c.base_url, c.bank, **_given(api_key=c.api_key, timeout=c.timeout))


def _build_wiki(resolved: ResolvedSink, prepared: dict) -> WikiSink:
    """The WikiSink of a resolved wiki sink: from its config the name, the repo, the forge (None for
    a local wiki) and the thresholds `wiki_rules`; the home wiki's working copy (`resolved.home`'s
    repo: another wiki copies from it; None for the home wiki), the author its chat files name,
    the instance that names its facts file and the author of its commits (`commit_author`, the Publisher's too); the rest from `prepared`,
    what wiring._prepare_wiki returns (wiring._prepare_wiki_forge to delete or check). For a config
    with a `forge`, prepared's `forge`, `token` and `token_source` build the Publisher (a KeyError
    where they are missing), with the sink's name, `clone_url`, `branch` and `push_attempts`
    (load_config gives a wiki with a forge all of them); without a forge the wiki has none. Every
    other key is a WikiSink keyword: the enrichment lookup, the checked chat template, the page
    setup (`pages`; without it the wiki maintains no pages, as a wiki built to delete or check),
    the setup of the instance's facts file (`facts`; without it the run writes none, as a wiki built
    to delete or check). A keyword it lacks keeps the default (no enrichment:
    _no_enrichment)."""
    c = resolved.config
    keywords = {"enrichment_of": _no_enrichment, "pages": None} | prepared
    publisher = None
    if c.forge is not None:
        publisher = Publisher(c.repo, keywords.pop("forge"), token=keywords.pop("token"),
                              token_source=keywords.pop("token_source"), name=c.name,
                              clone_url=c.clone_url,
                              branch=c.branch, push_attempts=c.push_attempts,
                              author=resolved.commit_author)
    return WikiSink(c.repo, rules=Rules(**c.wiki_rules), publisher=publisher,
                    home=resolved.home.repo if resolved.home is not None else None,
                    author=resolved.author, instance=resolved.instance,
                    commit_author=resolved.commit_author, name=c.name,
                    forge=c.forge, **keywords)


# Provider registry (analog of normalizer.NORMALIZERS). Maps a provider name (a sink's
# `provider`) to a builder that constructs a Sink from the resolved sink and what the CLI
# prepared for it (`prepared`: what wiring._prepare_wiki returns for a wiki, {} for every other
# provider). Add new
# providers here + the keys they take in spine.config.SINK_PROVIDER_KEYS.
SINK_BUILDERS = {
    "hindsight": _build_hindsight,
    "radar": _build_radar,
    "wiki": _build_wiki,
}

# The providers whose sink can delete a chat (`delete`); `spine delete --sink` names those it did
# not touch without building them.
DELETING_PROVIDERS = frozenset({"hindsight", "wiki"})

__all__ = ["DELETING_PROVIDERS", "SINK_BUILDERS", "CursorStore", "Gate", "ResolvedSink",
           "SinkDocument", "SinkRunner"]
