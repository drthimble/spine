# src/spine/normalizer/__init__.py
from spine.normalizer.base import Normalizer
from spine.normalizer.perplexity import PerplexityNormalizer

NORMALIZERS = {"perplexity": PerplexityNormalizer()}

__all__ = ["Normalizer", "PerplexityNormalizer", "NORMALIZERS"]
