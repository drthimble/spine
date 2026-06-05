# src/spine/normalizer.py
from __future__ import annotations

import re
from pathlib import Path
from typing import Iterator, Protocol

_LOGO_RE = re.compile(r"r2cdn\.perplexity\.ai")
_CITE_DEF_RE = re.compile(r"^\[\^([0-9]+_[0-9]+)\]:\s+(\S+)\s*$", re.MULTILINE)
_CITE_MARK_RE = re.compile(r"\[\^([0-9]+)_([0-9]+)\]")
_HIDDEN_SPAN_RE = re.compile(r'<span style="display:none">.*?</span>', re.DOTALL)
_DIV_RE = re.compile(r'<div align="center">.*?</div>', re.DOTALL)
_LOGO_LINE_RE = re.compile(r"^.*r2cdn\.perplexity\.ai.*$", re.MULTILINE)


class Normalizer(Protocol):
    source: str
    def detect(self, path: Path | None, text: str) -> bool: ...
    def parse(self, path: Path | None, text: str) -> Iterator: ...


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
_HR_RE = re.compile(r"^---+\s*$")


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
    source = "perplexity"

    def detect(self, path: Path | None, text: str) -> bool:
        head = "\n".join(text.splitlines()[:5])
        return bool(_LOGO_RE.search(head))
