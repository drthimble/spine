# spine/normalizer/claude_code.py
from __future__ import annotations

import json
from pathlib import Path
from typing import Iterator

from spine.normalizer.base import first_json_line
from spine.schema import NormalizationError, RawEvent, compute_document_id

SOURCE = "claude-code"


def _text_from_content(content) -> str:
    """Human/assistant visible text. String content -> itself; list -> its text blocks
    joined (thinking/tool_use/tool_result blocks ignored). Anything else -> ''."""
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = [b.get("text", "") for b in content
                 if isinstance(b, dict) and b.get("type") == "text"]
        return "\n".join(p for p in parts if p).strip()
    return ""


# Claude Code injects its own scaffolding under the `user` role: skill files on a skill
# invocation, subagent reports, context summaries, interrupt notices. That is system
# content without a role of its own -> dropped. Identical to the policy of Hermes/ChatGPT
# (keep the visible conversation, drop system/tools).
#
# Across the measured corpus (56 documents, 2026-04..2026-09) this is 76 % of the
# user-side volume. Two boolean fields cover the bulk of it; the rest needs a prefix
# denylist, because it carries no structural marker.
#
# DELIBERATELY NO PATH, NO USERNAME: the filter has to work for every user of this
# normalizer. That every skill injection begins with "Base directory for this skill:
# /Users/<x>/…" is a finding, not a condition -- `isMeta` is the cause, the text merely
# its symptom.
#
# `<system-reminder>` is deliberately NOT on this list: such blocks carry real operator
# messages with an injected notice prepended. Dropping them would delete user text. They
# are rare and small in the measured corpus, but newer Claude Code versions emit more of
# them -- the reason to keep them is the operator text they contain, not their rarity.
# Deliberately WITHOUT the closing delimiter (`>` / `]`). Claude Code varies the tail of
# these constructs: `[Request interrupted by user for tool use]` occurs 10 times in the
# corpus and slipped past the closing-bracket form of this list, and a tag gaining an
# attribute (`<task-notification id="...">`) would slip past the same way. Matching the
# opening token instead closes both. The cost is that a prefix could in principle match a
# longer tag name -- none exists, and the entries are specific enough that it is not a
# realistic collision.
_HARNESS_USER_PREFIXES = (
    "<task-notification",            # subagent result reports
    "[Request interrupted by user",  # harness notice, incl. the "for tool use" variant
    "<command-name",                 # slash-command expansion
    "<local-command-stdout",         # output of local commands
    "<local-command-stderr",         # unobserved, but the sibling tag of stdout
)


def _kept_user_text(d: dict, text: str) -> str | None:
    """Visible operator text of a `user` record, or None to drop it.
    Call only for `type == "user"` -- assistant and attachment records stay
    untouched."""
    if d.get("isMeta") or d.get("isCompactSummary"):
        return None
    text = text.strip()
    if not text:
        return None
    # prefix-anchored, not substring: if the user quotes a marker inside their own
    # text, the message survives.
    if text.startswith(_HARNESS_USER_PREFIXES):
        return None
    return text


DEFAULT_ARTIFACT_EXTS = (".md",)  # Write targets captured as artifact events (overridable)


def _write_artifacts(content, exts: tuple[str, ...]) -> list[tuple[str, str]]:
    """(file_path, text) for each Write tool_use whose target ends in one of `exts`."""
    out = []
    if not isinstance(content, list):
        return out
    for b in content:
        if not isinstance(b, dict) or b.get("type") != "tool_use" or b.get("name") != "Write":
            continue
        inp = b.get("input") or {}
        fp = inp.get("file_path")
        md = inp.get("content")
        if (isinstance(fp, str) and fp.lower().endswith(exts)
                and isinstance(md, str) and md.strip()):
            out.append((fp, md))
    return out


_BINARY_EXTS = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg", ".ico",
    ".pdf", ".zip", ".gz", ".tar", ".tgz", ".bz2", ".7z",
    ".mp4", ".mov", ".mp3", ".wav", ".avi", ".bin", ".exe", ".dylib", ".so",
    ".woff", ".woff2", ".ttf", ".otf",
}


def _looks_binary(s: str) -> bool:
    """Cheap binary/base64 sniff: a NUL byte, or long text with ~no whitespace."""
    if "\x00" in s:
        return True
    if len(s) >= 2000:
        sample = s[:4000]
        ws = sum(1 for c in sample if c.isspace())
        if ws < len(sample) * 0.005:
            return True
    return False


def _ext(path: str) -> str:
    base = path.rsplit("/", 1)[-1]
    return ("." + base.rsplit(".", 1)[-1].lower()) if "." in base else ""


def _attachment_text(att) -> tuple[str, str] | None:
    """Extract (file_path, text) from a `type:file` attachment, or None if not usable
    text. Three-layer guard: try-exemption, extension blocklist, content sniff."""
    try:
        if not isinstance(att, dict) or att.get("type") != "file":
            return None
        content = att.get("content")
        if isinstance(content, dict) and isinstance(content.get("file"), dict):
            fobj = content["file"]
            file_path = fobj.get("filePath") or att.get("filename") or ""
            text = fobj.get("content")
        elif isinstance(content, str):
            file_path = att.get("filename") or att.get("displayPath") or ""
            text = content
        else:
            return None
        if not isinstance(text, str) or not text.strip():
            return None
        if _ext(file_path) in _BINARY_EXTS:
            return None
        if _looks_binary(text):
            return None
        return file_path, text
    except Exception:
        return None


def _chat_title(records: list[dict]) -> str | None:
    """The chat's name as set in Claude Code: the `customTitle` of the file's last
    `custom-title` record. Claude Code repeats that record through the session and appends
    a new one on a rename, so the last one is current. Empty or non-string values are
    skipped (they name nothing). Kept as written -- `document_title` in spine/log.py
    collapses whitespace for display."""
    title = None
    for r in records:
        t = r.get("customTitle")
        if r.get("type") == "custom-title" and isinstance(t, str) and t.strip():
            title = t
    return title


def _base_meta(d: dict, source_file: str, title: str | None) -> dict:
    return {
        "sessionId": d.get("sessionId"),
        "uuid": d.get("uuid"),
        "parentUuid": d.get("parentUuid"),
        "version": d.get("version"),
        "cwd": d.get("cwd"),
        "gitBranch": d.get("gitBranch"),
        "isSidechain": d.get("isSidechain"),
        "entrypoint": d.get("entrypoint"),
        "source_file": source_file,
        "record_type": d.get("type"),
        # on every event, like the other sources' titles: the first event is what
        # `document_title` reads, and sinks/enrichment see it whichever event they get.
        "title": title,
    }


class ClaudeCodeNormalizer:
    source = SOURCE
    files_glob = "**/*.jsonl"  # recursive: finds <id>.jsonl under a project dir or the root

    def __init__(self, artifact_exts: tuple[str, ...] = DEFAULT_ARTIFACT_EXTS):
        # which Write targets become artifact events; the registry uses the default (.md),
        # construct with e.g. (".md", ".txt", ".rst") to capture more generated docs.
        self.artifact_exts = tuple(e.lower() for e in artifact_exts)

    def detect(self, path: Path | None, text: str) -> bool:
        # Subagent transcripts live in <id>/subagents/agent-*.jsonl — reject by path.
        if path is not None:
            if "subagents" in path.parts or path.name.startswith("agent-"):
                return False
        d = first_json_line(text)
        if d is None:
            return False
        # sessionId + type are present on EVERY record type (incl. leading
        # queue-operation/mode metadata); the file's first line is enough to recognize it.
        return "sessionId" in d and "type" in d

    def parse(self, path: Path | None, text: str) -> Iterator[RawEvent]:
        source_file = path.name if path is not None else ""
        records: list[dict] = []
        by_uuid: dict[str, dict] = {}
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except (ValueError, TypeError):
                continue  # skip a malformed line (partial last line / version drift)
            if not isinstance(d, dict):
                continue
            u = d.get("uuid")
            if isinstance(u, str):
                if u in by_uuid:
                    continue  # drift guard: duplicate uuid -> keep first, drop later
                by_uuid[u] = d
            records.append(d)

        session_id = next((r.get("sessionId") for r in records
                           if isinstance(r.get("sessionId"), str)), None)
        if not session_id:
            raise NormalizationError("claude-code session missing sessionId")
        document_id = compute_document_id(SOURCE, session_id)
        title = _chat_title(records)

        child_anchor: dict[str, str] = {}  # uuid -> key that descendants attach to

        def nearest_kept(parent_uuid) -> str | None:
            p = parent_uuid
            seen: set[str] = set()
            while isinstance(p, str) and p not in seen:
                seen.add(p)
                if p in child_anchor:
                    return child_anchor[p]
                rec = by_uuid.get(p)
                p = rec.get("parentUuid") if rec else None
            return None

        for d in records:
            u = d.get("uuid")
            if not isinstance(u, str):
                continue
            emitted = self._emit(d)  # list of (sub_key, role, content, extra_meta)
            if not emitted:
                continue
            ts = d.get("timestamp")
            ts_source = "original" if isinstance(ts, str) and ts else "ingest"
            base = _base_meta(d, source_file, title)
            prev_key = nearest_kept(d.get("parentUuid"))
            first_key = None
            for sub_key, role, content, extra in emitted:
                key = f"{session_id}:{u}{sub_key}"
                yield RawEvent(
                    source=SOURCE,
                    document_id=document_id,
                    role=role,
                    content=content,
                    ts=ts if ts_source == "original" else None,
                    ts_source=ts_source,
                    meta={**base, **extra},
                    key=key,
                    parent_key=prev_key,
                )
                if first_key is None:
                    first_key = key
                prev_key = key
            # Descendants attach to the record's first event. A record holding only a Write
            # therefore lets the chat go on after its artifact; a record yielding more than one
            # event (text and a Write, or several Writes) forks: the chat goes on from its first
            # event, and its other events form a side branch that ends in a leaf.
            child_anchor[u] = first_key

    def _emit(self, d: dict):
        """(sub_key, role, content, extra_meta) per emitted event for this record."""
        t = d.get("type")
        msg = d.get("message") or {}
        out = []
        if t in ("user", "assistant"):
            text = _text_from_content(msg.get("content"))
            if t == "user":
                text = _kept_user_text(d, text)     # harness scaffolding out
            if text:
                out.append(("", t, text, {}))
        if t == "assistant":
            for n, (fp, md) in enumerate(_write_artifacts(msg.get("content"), self.artifact_exts)):
                out.append((f":art:{n}", "assistant", md,
                            {"artifact": True, "tool": "Write", "file_path": fp}))
        if t == "attachment":
            got = _attachment_text(d.get("attachment"))
            if got:
                fp, atext = got
                filename = (d.get("attachment") or {}).get("filename")
                out.append(("", "user", atext,
                            {"attachment": True, "file_path": fp, "filename": filename}))
        return out
