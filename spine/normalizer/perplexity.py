# spine/normalizer/perplexity.py
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Iterator

from spine.normalizer.base import source_file
from spine.schema import RawEvent, compute_document_id

_LOGO_RE = re.compile(r"r2cdn\.perplexity\.ai")
# The URL is the rest of the line (Perplexity keeps spaces in some URLs); the separator stays
# on the line, so an empty definition never takes the next line as its URL.
_CITE_DEF_RE = re.compile(r"^\[\^([0-9]+_[0-9]+)\]:[ \t]+(.+?)\s*$", re.MULTILINE)
_CITE_MARK_RE = re.compile(r"\[\^([0-9]+)_([0-9]+)\]")
_HIDDEN_SPAN_RE = re.compile(r'<span style="display:none">.*?</span>', re.DOTALL)
_DIV_RE = re.compile(r'<div align="center">.*?</div>', re.DOTALL)
_LOGO_LINE_RE = re.compile(r"^.*r2cdn\.perplexity\.ai.*$", re.MULTILINE)


def _extract_citations(text: str) -> dict[str, str]:
    return {m.group(1): m.group(2) for m in _CITE_DEF_RE.finditer(text)}


def _inline_citations(prose: str, citations: dict[str, str]) -> tuple[str, dict[str, str]]:
    used: dict[str, str] = {}

    def repl(m: re.Match) -> str:
        key = f"{m.group(1)}_{m.group(2)}"
        url = citations.get(key)
        if not url:
            return ""
        used[key] = url
        return f"[{m.group(2)}]({url})"

    return _CITE_MARK_RE.sub(repl, prose), used


def _clean_decoration(text: str) -> str:
    text = _HIDDEN_SPAN_RE.sub("", text)
    text = _DIV_RE.sub("", text)
    text = _LOGO_LINE_RE.sub("", text)
    text = _CITE_DEF_RE.sub("", text)  # remove footnote definition lines
    return text


_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")


def _round_heading(round_text: str) -> tuple[int, str]:
    for line in round_text.splitlines():
        m = _HEADING_RE.match(line)
        if m:
            return len(m.group(1)), m.group(2).strip()
        if line.strip():            # first non-blank line is not a heading
            return 0, ""
    return 0, ""


def _split_rounds(text: str) -> list[str]:
    # strip the logo line(s) first so the first round starts at its heading
    text = _LOGO_LINE_RE.sub("", text)
    parts = re.split(r"(?m)^---+\s*$", text)
    rounds: list[str] = []
    for part in parts:
        if not part.strip():
            continue
        if _round_heading(part)[0] == 0 and rounds:
            # stray '---' inside an answer: re-attach to previous round
            rounds[-1] = rounds[-1] + "\n---\n" + part
        else:
            rounds.append(part)
    return rounds


class PerplexityNormalizer:
    """A Perplexity thread exported as Markdown, one file per thread. Ingest removes each file once
    its events are in the log, so the next run does not read it again (a rejected file stays)."""
    source = "perplexity"
    files_glob = "*.md"
    consume = True  # ingest removes a file once its events are in the log

    def detect(self, path: Path | None, text: str) -> bool:
        head = "\n".join(text.splitlines()[:5])
        return bool(_LOGO_RE.search(head))

    def parse(self, path: Path | None, text: str) -> Iterator[RawEvent]:
        source_sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
        file_name = source_file(path)
        rounds = _split_rounds(text)
        if not rounds:
            return
        first_level, first_heading = _round_heading(rounds[0])
        title = first_heading

        # --- document_id anchor: first user question, else first answer (raw, citation-free).
        # NOTE: for H2-only (topic-title) exports the anchor falls back to the first
        # answer text, which is regeneration-sensitive — a re-export with a reworded
        # first answer yields a different document_id. Best-effort for that shape; the
        # common H1 (user-question) path is stable. See phase1-spine-design §6/§14.
        if first_level == 1:
            anchor = first_heading
        else:
            body = self._round_body(rounds[0])
            anchor = _CITE_MARK_RE.sub("", _clean_decoration(body)).strip()
        document_id = compute_document_id(self.source, anchor)

        base_meta = {"title": title, "source_file": file_name, "source_sha": source_sha}

        # Perplexity = one linear conversation per file: each turn's parent is the previous.
        prev_key: str | None = None
        i = 0
        for round_text in rounds:
            for raw in self._parse_round(round_text, base_meta):
                key = str(i)
                yield RawEvent(source=self.source, document_id=document_id,
                               role=raw["role"], content=raw["content"], ts=None,
                               ts_source="ingest", meta=raw["meta"],
                               key=key, parent_key=prev_key)
                prev_key = key
                i += 1

    @staticmethod
    def _round_body(round_text: str) -> str:
        # everything after the first heading line
        lines = round_text.splitlines()
        for i, line in enumerate(lines):
            if _HEADING_RE.match(line):
                return "\n".join(lines[i + 1:])
        return round_text

    def _parse_round(self, round_text: str, base_meta: dict) -> list[dict]:
        level, heading = _round_heading(round_text)
        body = self._round_body(round_text)
        citations = _extract_citations(round_text)
        clean = _clean_decoration(body)
        inlined, used = _inline_citations(clean, citations)
        answer = re.sub(r"\n{3,}", "\n\n", inlined).strip()

        turns: list[dict] = []
        if level == 1:
            # H1 == user question + assistant answer
            turns.append({"role": "user", "content": heading,
                          "meta": dict(base_meta)})
        assistant_meta = dict(base_meta)
        if level >= 2:
            assistant_meta["topic"] = heading
        if used:
            assistant_meta["citations"] = used
        if answer:
            turns.append({"role": "assistant", "content": answer, "meta": assistant_meta})
        return turns
