# spine/sink/__init__.py
from __future__ import annotations

from dataclasses import dataclass

from spine.config import SinkConfig, is_summary_sink
from spine.sink.base import SinkDocument
from spine.sink.cursor import CursorStore
from spine.sink.hindsight import HindsightSink, HindsightSummarySink
from spine.sink.radar import RadarSink
from spine.sink.runner import SinkRunner
from spine.sink.wiki import WikiSink
from spine.wiki.plan import PageRules
from spine.wiki.publish import Publisher
from spine.wiki.topics import Rules


@dataclass(frozen=True)
class ResolvedSink:
    """One sink as a command builds it. `config` is its [[sink]] with the override flags applied
    (flag > file; for the sink of the flags path, SinkConfig(name="(flags)") with them), and every
    value of the sink is read from there: None where neither gives one, so the constructor's
    default holds. `author` is the top-level author for a with_author sink, else None; `home` is
    the home wiki's [[sink]] for a sink that takes the home wiki's chat files (another wiki,
    §5.5.5, and a summary sink: provider "hindsight" with content = "summary"), else None."""
    config: SinkConfig
    author: str | None = None
    home: SinkConfig | None = None


def _given(**values) -> dict:
    """The keyword arguments that have a value; None leaves the constructor's default."""
    return {key: value for key, value in values.items() if value is not None}


def _no_enrichment(document_id: str) -> None:
    """The lookup of a wiki built to delete only: it reads no enrichment."""
    return None


def _build_hindsight(resolved: ResolvedSink, prepared: dict) -> HindsightSink:
    """A HindsightSink of the resolved [[sink]]; with content = "summary" a HindsightSummarySink,
    which reads the home wiki's chat files from `resolved.home`'s repo (load_config guarantees
    a summary sink its home wiki). Any other content (None: the default, "chat") is the
    transcript."""
    c = resolved.config
    keywords = _given(api_key=c.api_key, timeout=c.timeout, author=resolved.author)
    if is_summary_sink(c):
        return HindsightSummarySink(c.base_url, c.bank, home=resolved.home.repo, **keywords)
    return HindsightSink(c.base_url, c.bank, **keywords)


def _build_radar(resolved: ResolvedSink, prepared: dict) -> RadarSink:
    c = resolved.config
    return RadarSink(c.base_url, c.bank, **_given(api_key=c.api_key, timeout=c.timeout))


def _build_wiki(resolved: ResolvedSink, prepared: dict) -> WikiSink:
    """The WikiSink of a resolved wiki [[sink]]: from its config the repo, the thresholds
    `wiki_rules` and `page_rules` and, where given, `maintain_pages`; the home wiki's working
    copy (`resolved.home`'s repo: another wiki copies from it; None for the home wiki) and the
    author of a `with_author` wiki; the rest from `prepared`, what wiring._prepare_wiki returns
    (wiring._prepare_wiki_forge for `spine delete`). For a config with a `forge`, prepared's
    `forge`, `token` and `token_source` build the Publisher (a KeyError where they are
    missing), with the sink's name and, where given, `branch`, `mode` and `push_attempts` from
    the config; without a forge the wiki has none.
    Every other key is a WikiSink keyword: the enrichment lookup, the checked templates and
    prompts, the LLM client with its language and token estimate, the progress callback. A
    keyword it lacks keeps the default (no enrichment: _no_enrichment)."""
    c = resolved.config
    keywords = {"enrichment_of": _no_enrichment} | prepared
    publisher = None
    if c.forge is not None:
        publisher = Publisher(c.repo, keywords.pop("forge"), token=keywords.pop("token"),
                              token_source=keywords.pop("token_source"), name=c.name,
                              **_given(branch=c.branch, mode=c.mode,
                                       push_attempts=c.push_attempts))
    return WikiSink(c.repo, rules=Rules(**c.wiki_rules), page_rules=PageRules(**c.page_rules),
                    publisher=publisher,
                    home=resolved.home.repo if resolved.home is not None else None,
                    author=resolved.author, **_given(maintain_pages=c.maintain_pages),
                    **keywords)


# Provider registry (analog of normalizer.NORMALIZERS). Maps a provider name (a [[sink]]'s
# `provider`, or --provider) to a builder that constructs a Sink from the resolved sink and what
# the CLI prepared for it (`prepared`: what wiring._prepare_wiki returns for a wiki, {} for every
# other provider). Add new providers here + the keys they take in spine.config.SINK_PROVIDER_KEYS.
SINK_BUILDERS = {
    "hindsight": _build_hindsight,
    "radar": _build_radar,
    "wiki": _build_wiki,
}


def sink_type(config: SinkConfig) -> type:
    """The class SINK_BUILDERS builds for the resolved [[sink]] `config` (a summary sink's is
    HindsightSummarySink), unbuilt: its class attributes `requires` and `uses` say what a chat
    waits for (wiring.gate_runner gates with them without building the sink)."""
    if config.provider == "hindsight":
        return HindsightSummarySink if is_summary_sink(config) else HindsightSink
    return {"radar": RadarSink, "wiki": WikiSink}[config.provider]


# The providers whose sink can delete a chat (`delete`); `spine delete --sink` names those it did
# not touch without building them.
DELETING_PROVIDERS = frozenset({"hindsight", "wiki"})

__all__ = ["DELETING_PROVIDERS", "SINK_BUILDERS", "CursorStore", "ResolvedSink", "SinkDocument",
           "SinkRunner", "sink_type"]
