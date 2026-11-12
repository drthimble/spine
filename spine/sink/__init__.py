# spine/sink/__init__.py
from spine.sink.base import FakeSink, Sink, SinkDocument
from spine.sink.cursor import CursorStore
from spine.sink.hindsight import HindsightSink
from spine.sink.radar import RadarSink
from spine.sink.render import render_branch
from spine.sink.runner import SinkRunner, SyncSummary
from spine.sink.wiki import WikiSink

# Provider registry (analog of normalizer.NORMALIZERS). Maps a --provider name to a
# builder that constructs a Sink from CLI args. Add new providers here + their CLI args.
SINK_BUILDERS = {
    "hindsight": lambda args: HindsightSink(args.base_url, args.bank, api_key=args.api_key,
                                            timeout=args.timeout,
                                            author=getattr(args, "author", None)),
    "radar": lambda args: RadarSink(args.base_url, args.bank, api_key=args.api_key,
                                    timeout=args.timeout),
}

# The providers whose builder hands the instance's author to the sink (`with_author = true`);
# the CLI refuses `with_author` on any other provider rather than send the documents nameless.
AUTHOR_PROVIDERS = frozenset({"hindsight"})

__all__ = ["Sink", "SinkDocument", "FakeSink", "CursorStore", "SinkRunner",
           "SyncSummary", "HindsightSink", "RadarSink", "WikiSink", "render_branch",
           "SINK_BUILDERS", "AUTHOR_PROVIDERS"]
