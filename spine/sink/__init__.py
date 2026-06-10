# spine/sink/__init__.py
from spine.sink.base import FakeSink, Sink, SinkDocument
from spine.sink.cursor import CursorStore
from spine.sink.hindsight import HindsightSink
from spine.sink.render import render_branch
from spine.sink.runner import SinkRunner, SyncSummary

# Provider registry (analog of normalizer.NORMALIZERS). Maps a --provider name to a
# builder that constructs a Sink from CLI args. Add new providers here + their CLI args.
SINK_BUILDERS = {
    "hindsight": lambda args: HindsightSink(args.base_url, args.bank, api_key=args.api_key,
                                            timeout=args.timeout),
}

__all__ = ["Sink", "SinkDocument", "FakeSink", "CursorStore", "SinkRunner",
           "SyncSummary", "HindsightSink", "render_branch", "SINK_BUILDERS"]
