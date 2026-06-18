# spine/tagger/taxonomy.py
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Taxonomy:
    """A flat, multi-label tag vocabulary loaded from a text file.
    `tags` is the closed set the classifier may emit; `prompt_block` is the human-readable
    list (with optional per-tag hints) fed to the LLM; `fingerprint` changes whenever any tag
    OR hint changes (hints steer the model, so they are tag-defining)."""
    tags: tuple[str, ...]
    prompt_block: str
    fingerprint: str


def load_taxonomy(path) -> Taxonomy:
    entries: list[tuple[str, str | None]] = []
    for raw in Path(path).read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if ":" in line:
            tag, hint = line.split(":", 1)
            entries.append((tag.strip(), hint.strip() or None))
        else:
            entries.append((line, None))
    tags = tuple(tag for tag, _ in entries)
    prompt_block = "\n".join(f"- {tag}: {hint}" if hint else f"- {tag}"
                             for tag, hint in entries)
    canonical = json.dumps(sorted(entries), ensure_ascii=False, separators=(",", ":"))
    fingerprint = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return Taxonomy(tags=tags, prompt_block=prompt_block, fingerprint=fingerprint)
