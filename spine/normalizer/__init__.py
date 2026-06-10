# spine/normalizer/__init__.py
from spine.normalizer.base import Normalizer
from spine.normalizer.chatgpt import ChatGPTNormalizer
from spine.normalizer.claude_code import ClaudeCodeNormalizer
from spine.normalizer.perplexity import PerplexityNormalizer

NORMALIZERS = {
    "perplexity": PerplexityNormalizer(),
    "chatgpt": ChatGPTNormalizer(),
    "claude-code": ClaudeCodeNormalizer(),
}

__all__ = ["Normalizer", "PerplexityNormalizer", "ChatGPTNormalizer",
           "ClaudeCodeNormalizer", "NORMALIZERS"]
