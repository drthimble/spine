# spine/normalizer/__init__.py
from spine.normalizer.base import Normalizer
from spine.normalizer.chatgpt import ChatGPTNormalizer
from spine.normalizer.claude_chat import ClaudeChatNormalizer
from spine.normalizer.claude_code import ClaudeCodeNormalizer
from spine.normalizer.hermes import HermesNormalizer
from spine.normalizer.hermes_legacy import HermesLegacyNormalizer
from spine.normalizer.openwebui import OpenWebUINormalizer
from spine.normalizer.perplexity import PerplexityNormalizer

NORMALIZERS = {
    "perplexity": PerplexityNormalizer(),
    "chatgpt": ChatGPTNormalizer(),
    "claude-code": ClaudeCodeNormalizer(),
    "claude-chat": ClaudeChatNormalizer(),
    # The same under the name the official export had up to 2.1.0: a spine.toml may still have it.
    "claude-chat-export": ClaudeChatNormalizer(),
    "hermes": HermesNormalizer(),
    "hermes-legacy": HermesLegacyNormalizer(),
    "openwebui": OpenWebUINormalizer(),
}

__all__ = ["Normalizer", "PerplexityNormalizer", "ChatGPTNormalizer",
           "ClaudeCodeNormalizer", "ClaudeChatNormalizer",
           "HermesNormalizer", "HermesLegacyNormalizer", "OpenWebUINormalizer",
           "NORMALIZERS"]
