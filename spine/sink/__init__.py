# spine/sink/__init__.py
from spine.sink.base import FakeSink, Sink, SinkDocument
from spine.sink.cursor import CursorStore
from spine.sink.hindsight import HindsightSink
from spine.sink.radar import RadarSink
from spine.sink.render import render_branch
from spine.sink.runner import SinkRunner, SyncSummary


def _build_wiki(args):
    """The WikiSink of a resolved wiki [[sink]]: `args.repo`, the thresholds `args.wiki_rules`,
    and, set by the CLI before a sync, the checked chat template text and the enrichment lookup
    (without them: the shipped template, and no enrichment, which is enough for `spine delete`).
    Imported here, not at the top: spine.sink.wiki imports spine.wiki, which imports spine.enrich,
    which imports this package."""
    from spine.sink.wiki import WikiSink
    from spine.wiki.topics import Rules
    return WikiSink(args.repo,
                    enrichment_of=getattr(args, "enrichment_of", None) or (lambda d: None),
                    rules=Rules(**args.wiki_rules),
                    chat_template=getattr(args, "chat_template_text", None))


# Provider registry (analog of normalizer.NORMALIZERS). Maps a --provider name to a
# builder that constructs a Sink from CLI args. Add new providers here + their CLI args.
SINK_BUILDERS = {
    "hindsight": lambda args: HindsightSink(args.base_url, args.bank, api_key=args.api_key,
                                            timeout=args.timeout,
                                            author=getattr(args, "author", None)),
    "radar": lambda args: RadarSink(args.base_url, args.bank, api_key=args.api_key,
                                    timeout=args.timeout),
    "wiki": _build_wiki,
}

# The providers whose builder hands the instance's author to the sink (`with_author = true`);
# the CLI refuses `with_author` on any other provider rather than send the documents nameless.
AUTHOR_PROVIDERS = frozenset({"hindsight"})

__all__ = ["Sink", "SinkDocument", "FakeSink", "CursorStore", "SinkRunner",
           "SyncSummary", "HindsightSink", "RadarSink", "render_branch", "SINK_BUILDERS",
           "AUTHOR_PROVIDERS"]
