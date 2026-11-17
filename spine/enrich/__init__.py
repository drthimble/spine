# spine/enrich/__init__.py
"""LLM enrichment: one call per chat yields its title, areas, topics, summary and facts. The
package exports what the CLI, the wiring and the wiki import from it; everything else is
imported from its module."""
from spine.enrich.areas import (WIKI_AREAS_FILE, AreaList, AreaListError, AreaSource,
                                EffectiveAreas, load_areas, merge_area_lists)
from spine.enrich.enricher import (DEFAULT_MERGE_PROMPT, DEFAULT_PROMPT, MERGE_PROMPT_REQUIRED,
                                   PROMPT_REQUIRED, Enricher, load_prompt)
from spine.enrich.llm import LLM_PROVIDERS, ChatClient, OpenAIChatClient
from spine.enrich.runner import EnrichRunner
from spine.enrich.schema import ENRICHMENT_PARTS
from spine.enrich.store import EnrichStore
from spine.enrich.vocabulary import Vocabulary, merge_vocabularies

__all__ = ["WIKI_AREAS_FILE", "AreaList", "AreaListError", "AreaSource", "EffectiveAreas",
           "load_areas", "merge_area_lists",
           "DEFAULT_MERGE_PROMPT", "DEFAULT_PROMPT", "MERGE_PROMPT_REQUIRED", "PROMPT_REQUIRED",
           "Enricher", "load_prompt",
           "LLM_PROVIDERS", "ChatClient", "OpenAIChatClient",
           "EnrichRunner",
           "ENRICHMENT_PARTS",
           "EnrichStore",
           "Vocabulary", "merge_vocabularies"]
