# spine/enrich/__init__.py
"""LLM enrichment: one call per chat yields its title, tags, topics, summary and facts. The
package exports what the CLI, the wiring and the wiki import from it; everything else is
imported from its module."""
from spine.enrich.enricher import (DEFAULT_MERGE_PROMPT, DEFAULT_PROMPT, MERGE_PROMPT_REQUIRED,
                                   PROMPT_REQUIRED, Enricher, load_prompt)
from spine.enrich.llm import LLM_PROVIDERS, ChatClient, OpenAIChatClient
from spine.enrich.runner import EnrichRunner
from spine.enrich.schema import ENRICHMENT_PARTS
from spine.enrich.store import EnrichStore
from spine.enrich.tags import (WIKI_TAGS_FILE, EffectiveTags, TagList, TagListError, TagSource,
                               load_tags, merge_tag_lists)
from spine.enrich.vocabulary import Vocabulary, merge_vocabularies

__all__ = ["DEFAULT_MERGE_PROMPT", "DEFAULT_PROMPT", "MERGE_PROMPT_REQUIRED", "PROMPT_REQUIRED",
           "Enricher", "load_prompt",
           "LLM_PROVIDERS", "ChatClient", "OpenAIChatClient",
           "EnrichRunner",
           "ENRICHMENT_PARTS",
           "EnrichStore",
           "WIKI_TAGS_FILE", "EffectiveTags", "TagList", "TagListError", "TagSource",
           "load_tags", "merge_tag_lists",
           "Vocabulary", "merge_vocabularies"]
