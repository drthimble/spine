# spine/normalizer/claude_code.py
from __future__ import annotations

import json
from pathlib import Path
from typing import Iterator

from spine.schema import NormalizationError, RawEvent, compute_document_id

SOURCE = "claude-code"


def _first_json_line(text: str) -> dict | None:
    """Parse the first non-empty line as JSON; None on empty/invalid."""
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            d = json.loads(line)
        except (ValueError, TypeError):
            return None
        return d if isinstance(d, dict) else None
    return None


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


_ARTIFACT_EXTS = (".md",)


def _write_artifacts(content) -> list[tuple[str, str]]:
    """(file_path, markdown) for each Write tool_use producing an artifact extension."""
    out = []
    if not isinstance(content, list):
        return out
    for b in content:
        if not isinstance(b, dict) or b.get("type") != "tool_use" or b.get("name") != "Write":
            continue
        inp = b.get("input") or {}
        fp = inp.get("file_path")
        md = inp.get("content")
        if (isinstance(fp, str) and fp.lower().endswith(_ARTIFACT_EXTS)
                and isinstance(md, str) and md.strip()):
            out.append((fp, md))
    return out


def _base_meta(d: dict, source_file: str) -> dict:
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
    }


class ClaudeCodeNormalizer:
    source = SOURCE
    files_glob = "**/*.jsonl"  # recursive: finds <id>.jsonl under a project dir or the root

    def detect(self, path: Path | None, text: str) -> bool:
        # Subagent transcripts live in <id>/subagents/agent-*.jsonl — reject by path.
        if path is not None:
            if "subagents" in path.parts or path.name.startswith("agent-"):
                return False
        d = _first_json_line(text)
        if d is None:
            return False
        return ("sessionId" in d and "uuid" in d and "type" in d
                and ("message" in d or "isSidechain" in d))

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
            records.append(d)
            u = d.get("uuid")
            if isinstance(u, str):
                by_uuid[u] = d

        session_id = next((r.get("sessionId") for r in records
                           if isinstance(r.get("sessionId"), str)), None)
        if not session_id:
            raise NormalizationError("claude-code session missing sessionId")
        document_id = compute_document_id(SOURCE, session_id)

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
            base = _base_meta(d, source_file)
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
            child_anchor[u] = first_key

    def _emit(self, d: dict):
        """(sub_key, role, content, extra_meta) per emitted event for this record.
        Artifacts and attachments extend this in later tasks."""
        t = d.get("type")
        msg = d.get("message") or {}
        out = []
        if t in ("user", "assistant"):
            text = _text_from_content(msg.get("content"))
            if text:
                out.append(("", msg.get("role") or t, text, {}))
        if t == "assistant":
            for n, (fp, md) in enumerate(_write_artifacts(msg.get("content"))):
                out.append((f":art:{n}", "assistant", md,
                            {"artifact": True, "tool": "Write", "file_path": fp}))
        return out
