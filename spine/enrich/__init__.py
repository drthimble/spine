# spine/enrich/__init__.py
"""LLM enrichment: one call per chat yields its title, areas, topics, summary and facts."""
from spine.enrich.areas import AreaList, AreaListError, load_areas
from spine.enrich.enricher import (DEFAULT_MERGE_PROMPT, DEFAULT_PROMPT, MERGE_PROMPT_REQUIRED,
                                   PROMPT_REQUIRED, EnrichError, Enricher, EnrichOutcome,
                                   PromptError, load_prompt)
from spine.enrich.llm import (LLM_PROVIDERS, ChatClient, Completion, FakeChatClient,
                              OpenAIChatClient)
from spine.enrich.runner import EnrichRunner, EnrichSummary
from spine.enrich.schema import ENRICH_VERSION, ENRICHMENT_PARTS, ResultError, validate_result
from spine.enrich.store import EnrichStore, Enrichment, is_current
from spine.enrich.vocabulary import Vocabulary, merge_vocabularies

__all__ = ["AreaList", "AreaListError", "load_areas",
           "DEFAULT_MERGE_PROMPT", "DEFAULT_PROMPT", "MERGE_PROMPT_REQUIRED", "PROMPT_REQUIRED",
           "EnrichError", "Enricher", "EnrichOutcome", "PromptError", "load_prompt",
           "LLM_PROVIDERS", "ChatClient", "Completion", "FakeChatClient", "OpenAIChatClient",
           "EnrichRunner", "EnrichSummary",
           "ENRICH_VERSION", "ENRICHMENT_PARTS", "ResultError", "validate_result",
           "EnrichStore", "Enrichment", "is_current",
           "Vocabulary", "merge_vocabularies"]
