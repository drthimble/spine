# spine/sink/__init__.py
from spine.sink.base import FakeSink, Sink, SinkDocument
from spine.sink.cursor import CursorStore
from spine.sink.hindsight import HindsightSink
from spine.sink.radar import RadarSink
from spine.sink.render import render_branch
from spine.sink.runner import SinkRunner, SyncSummary


# WikiSink keyword -> the args attribute the CLI's checks set it from: cli._prepare_wiki_forge
# (the forge and its settings, also for `spine delete`) and cli._prepare_wiki (the rest).
_WIKI_PREPARED = {"chat_template": "chat_template_text", "page_template": "page_template_text",
                  "page_prompt": "page_prompt_text", "split_prompt": "split_prompt_text",
                  "client": "wiki_client", "language": "wiki_language",
                  "chars_per_token": "wiki_chars_per_token", "progress": "wiki_progress",
                  "forge": "wiki_forge", "token": "wiki_token",
                  "token_source": "wiki_token_source", "branch": "wiki_branch",
                  "mode": "wiki_mode", "name": "wiki_name",
                  "maintain_pages": "wiki_maintain_pages", "home": "wiki_home",
                  "author": "author", "push_attempts": "wiki_push_attempts"}


def _build_wiki(args):
    """The WikiSink of a resolved wiki [[sink]]: `args.repo`, the thresholds `args.wiki_rules`
    and `args.page_rules`, and what the CLI sets before a sync, `spine wiki` or `spine delete`:
    the forge with its token and settings, the enrichment lookup, the checked templates and
    prompts, the LLM client with its language and token estimate, the progress callback, the
    home wiki's working copy (another wiki copies from it) and the author of a `with_author` wiki
    (_WIKI_PREPARED). Without them the sink's defaults hold: a local home wiki, the shipped files,
    no enrichment, no LLM client and no author. Imported here, not at the top: spine.sink.wiki
    imports spine.wiki, which imports spine.enrich, which imports this package."""
    from spine.sink.wiki import WikiSink
    from spine.wiki.plan import PageRules
    from spine.wiki.topics import Rules
    prepared = {keyword: getattr(args, attr) for keyword, attr in _WIKI_PREPARED.items()
                if getattr(args, attr, None) is not None}
    return WikiSink(args.repo,
                    enrichment_of=getattr(args, "enrichment_of", None) or (lambda d: None),
                    rules=Rules(**args.wiki_rules), page_rules=PageRules(**args.page_rules),
                    **prepared)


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
AUTHOR_PROVIDERS = frozenset({"hindsight", "wiki"})

__all__ = ["Sink", "SinkDocument", "FakeSink", "CursorStore", "SinkRunner",
           "SyncSummary", "HindsightSink", "RadarSink", "render_branch", "SINK_BUILDERS",
           "AUTHOR_PROVIDERS"]
