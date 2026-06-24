# spine/tagger/runner.py
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from spine.log import EventLog
from spine.tagger.classify import Classifier, build_classify_text
from spine.tagger.store import TagStore, content_fingerprint
from spine.tagger.taxonomy import Taxonomy

# progress(index, total, document_id, n_tags, status) where status is one of
# "tagged" (classified this run), "skipped" (not stale, no LLM call), "failed" (classifier raised).
# The status lets a caller distinguish a skipped conversation from one that was classified but
# yielded 0 tags — both have n_tags == 0.
ProgressFn = Callable[[int, int, str, int, str], None]


@dataclass
class TagSummary:
    n_total: int = 0      # conversations examined
    n_tagged: int = 0     # (re)classified this run
    n_skipped: int = 0    # not stale -> no LLM call
    n_failed: int = 0     # classifier raised (no state written -> retried next run)
    failed: list[tuple[str, str]] = field(default_factory=list)


class TagRunner:
    """Classifies stale conversations into the TagStore. Stale = never tagged, content changed,
    or taxonomy changed (or force=True). Non-stale conversations cost zero LLM calls."""

    def __init__(self, log: EventLog, store: TagStore, classifier: Classifier,
                 taxonomy: Taxonomy, *, max_chars: int = 4000, force: bool = False,
                 progress: ProgressFn | None = None):
        self.log = log
        self.store = store
        self.classifier = classifier
        self.taxonomy = taxonomy
        self.max_chars = max_chars
        self.force = force
        self.progress = progress

    def run(self, now: str) -> TagSummary:
        tax_fp = self.taxonomy.fingerprint
        doc_ids = self.log.document_ids()
        summary = TagSummary(n_total=len(doc_ids))
        for i, document_id in enumerate(doc_ids, start=1):
            content_fp = content_fingerprint(self.log.event_ids_for_document(document_id))
            state = self.store.get_state(document_id)
            stale = (self.force or state is None
                     or state[0] != content_fp or state[1] != tax_fp)
            n_tags = 0
            if not stale:
                summary.n_skipped += 1
                status = "skipped"
            else:
                events = self.log.events_for_document(document_id)
                text = build_classify_text(events, self.max_chars)
                try:
                    pairs = self.classifier.classify(text, self.taxonomy)
                except Exception as exc:                       # isolate: no state -> retried
                    summary.n_failed += 1
                    summary.failed.append((document_id, str(exc)))
                    status = "failed"
                else:
                    self.store.set_tags(document_id, pairs, content_fp, tax_fp, now)
                    summary.n_tagged += 1
                    n_tags = len(pairs)
                    status = "tagged"
            if self.progress is not None:
                self.progress(i, len(doc_ids), document_id, n_tags, status)
        return summary
