# tests/test_normalizer_parse.py
from pathlib import Path
from spine.normalizer.perplexity import PerplexityNormalizer

FIX = Path(__file__).parent / "fixtures" / "perplexity"
BASE = "Wie kann ich aus Perplexity meine Chats exportiere.md"

def _parse(name):
    text = (FIX / name).read_text(encoding="utf-8")
    return list(PerplexityNormalizer().parse(None, text))


def test_parse_emits_ordered_rawevents_without_seq():
    from spine.normalizer import NORMALIZERS
    text = (FIX / BASE).read_text(encoding="utf-8")
    norm = NORMALIZERS["perplexity"]
    raws = list(norm.parse(None, text))
    assert raws
    assert all(not hasattr(r, "seq") for r in raws)
    assert raws[0].role == "user"                       # base starts with a user question
    assert len({r.document_id for r in raws}) == 1


def test_exportiere_base_has_two_qa_rounds_four_turns():
    events = _parse("Wie kann ich aus Perplexity meine Chats exportiere.md")
    assert [e.role for e in events] == ["user", "assistant", "user", "assistant"]
    assert events[0].content.startswith("Wie kann ich aus Perplexity")
    # citations inlined as markdown links, footnote markers gone
    assert "[^1_1]" not in events[1].content
    assert "](https://www.youtube.com" in events[1].content
    # decoration stripped
    assert "r2cdn.perplexity.ai" not in events[1].content
    assert "⁂" not in events[1].content

def test_lora_is_assistant_only_with_topic_meta():
    events = _parse("How Creating a LoRA for Image Generating AI Works.md")
    assert all(e.role == "assistant" for e in events)
    assert len(events) == 2
    assert events[0].meta["topic"].startswith("How Creating a LoRA")

def test_document_id_identical_across_base_growth_fork():
    base = _parse("Wie kann ich aus Perplexity meine Chats exportiere.md")
    grow = _parse("Wie kann ich aus Perplexity meine Chats exportiere-2.md")
    fork = _parse("Wie kann ich aus Perplexity meine Chats exportiere-3.md")
    ids = {base[0].document_id, grow[0].document_id, fork[0].document_id}
    assert len(ids) == 1  # same chat → same document_id

def test_meta_carries_title_source_file_and_source_sha():
    events = _parse("Wie kann ich aus Perplexity meine Chats exportiere.md")
    assert events[0].meta["title"].startswith("Wie kann ich")
    assert "source_sha" in events[0].meta and len(events[0].meta["source_sha"]) == 64

def test_ts_source_is_ingest():
    events = _parse("Wie kann ich aus Perplexity meine Chats exportiere.md")
    assert all(e.ts is None and e.ts_source == "ingest" for e in events)


def test_parse_emits_linear_parent_chain():
    events = _parse(BASE)
    keys = [e.key for e in events]
    parents = [e.parent_key for e in events]
    assert events[0].parent_key is None           # first turn is a root
    assert parents == [None] + keys[:-1]          # each node's parent is the previous node
    assert len(set(keys)) == len(keys)            # keys are unique within the file
