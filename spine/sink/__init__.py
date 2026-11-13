# spine/sink/__init__.py
from spine.sink.base import SinkDocument
from spine.sink.cursor import CursorStore
from spine.sink.hindsight import HindsightSink
from spine.sink.radar import RadarSink
from spine.sink.runner import SinkRunner
from spine.sink.wiki import WikiSink
from spine.wiki.plan import PageRules
from spine.wiki.topics import Rules


def _no_enrichment(document_id: str) -> None:
    """The lookup of a wiki built to delete only: it reads no enrichment."""
    return None


def _build_wiki(args, prepared: dict) -> WikiSink:
    """The WikiSink of a resolved wiki [[sink]]: from args (the CLI resolves them for every
    sink) the repo, the thresholds `wiki_rules` and `page_rules`, the sink's name, `branch`,
    `mode`, `maintain_pages`, `push_attempts`, the home wiki's working copy `home_repo` (another
    wiki copies from it; None for the home wiki) and the author of a `with_author` wiki; the rest
    from `prepared`, the WikiSink keywords cli._prepare_wiki returns (cli._prepare_wiki_forge for
    `spine delete`): the forge with its token, the enrichment lookup, the checked templates and
    prompts, the LLM client with its language and token estimate, the progress callback. A
    keyword it lacks keeps the sink's default (no enrichment: _no_enrichment)."""
    return WikiSink(args.repo, rules=Rules(**args.wiki_rules),
                    page_rules=PageRules(**args.page_rules), name=args.sink_name,
                    branch=args.branch, mode=args.mode, maintain_pages=args.maintain_pages,
                    push_attempts=args.push_attempts, home=args.home_repo, author=args.author,
                    **({"enrichment_of": _no_enrichment} | prepared))


# Provider registry (analog of normalizer.NORMALIZERS). Maps a provider name (a [[sink]]'s
# `provider`, or --provider) to a builder that constructs a Sink from the CLI args and what the
# CLI prepared for it (`prepared`: the wiki's keywords from cli._prepare_wiki, {} for every other
# provider). Add new providers here + the keys they take in spine.config.SINK_PROVIDER_KEYS.
SINK_BUILDERS = {
    "hindsight": lambda args, prepared: HindsightSink(args.base_url, args.bank,
                                                      api_key=args.api_key, timeout=args.timeout,
                                                      author=getattr(args, "author", None)),
    "radar": lambda args, prepared: RadarSink(args.base_url, args.bank, api_key=args.api_key,
                                              timeout=args.timeout),
    "wiki": _build_wiki,
}

# The providers whose sink can delete a chat (`delete`); `spine delete --sink` names those it did
# not touch without building them.
DELETING_PROVIDERS = frozenset({"hindsight", "wiki"})

__all__ = ["DELETING_PROVIDERS", "SINK_BUILDERS", "CursorStore", "SinkDocument", "SinkRunner"]
