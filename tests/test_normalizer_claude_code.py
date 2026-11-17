# tests/test_normalizer_claude_code.py
import json
from pathlib import Path

from spine.normalizer.claude_code import ClaudeCodeNormalizer
from spine.normalizer import NORMALIZERS
from spine.schema import compute_document_id

FIX = Path(__file__).parent / "fixtures" / "claude_code"

LINEAR_SID = "55555555-5555-5555-5555-555555555555"


def _text(name):
    return (FIX / name).read_text(encoding="utf-8")


def test_registered_in_registry():
    assert "claude-code" in NORMALIZERS
    assert NORMALIZERS["claude-code"].source == "claude-code"


def test_detect_true_for_session_jsonl():
    assert ClaudeCodeNormalizer().detect(FIX / "linear.jsonl", _text("linear.jsonl"))


def test_detect_false_for_subagent_path():
    p = FIX / "subagents" / "agent-deadbeef.jsonl"
    assert not ClaudeCodeNormalizer().detect(p, p.read_text(encoding="utf-8"))


def test_detect_false_for_markdown():
    assert not ClaudeCodeNormalizer().detect(None, "# Some markdown\nbody")


def test_detect_false_for_unrelated_json():
    assert not ClaudeCodeNormalizer().detect(None, '{"foo": "bar"}')


def test_detect_true_when_first_line_is_metadata_without_uuid():
    # Real sessions often start with a queue-operation/mode record carrying only
    # sessionId+type (no uuid/message). detect must still recognize the file.
    meta = ('{"type":"queue-operation",'
            '"sessionId":"55555555-5555-5555-5555-555555555555","operation":"flush"}')
    real = ('{"type":"user","sessionId":"55555555-5555-5555-5555-555555555555",'
            '"uuid":"u1","parentUuid":null,"timestamp":"2026-06-05T10:00:00.000Z",'
            '"message":{"role":"user","content":"Hi"}}')
    assert ClaudeCodeNormalizer().detect(None, meta + "\n" + real)


def _parse(name):
    return list(ClaudeCodeNormalizer().parse(FIX / name, _text(name)))


def test_linear_role_and_content_sequence():
    evs = _parse("linear.jsonl")
    assert [e.role for e in evs] == ["user", "assistant", "user", "assistant"]
    # the thinking block on a1 is dropped; only the text survives
    assert [e.content for e in evs] == [
        "First question", "First answer", "Second question", "Second answer"]


def test_linear_key_and_parent_chain():
    evs = _parse("linear.jsonl")
    keys = [e.key for e in evs]
    assert keys == [f"{LINEAR_SID}:u1", f"{LINEAR_SID}:a1",
                    f"{LINEAR_SID}:u2", f"{LINEAR_SID}:a2"]
    assert [e.parent_key for e in evs] == [None] + keys[:-1]


def test_linear_document_id_anchored_on_session_id():
    evs = _parse("linear.jsonl")
    expected = compute_document_id("claude-code", LINEAR_SID)
    assert all(e.document_id == expected for e in evs)


def test_linear_timestamps_from_record_timestamp():
    evs = _parse("linear.jsonl")
    assert all(e.ts_source == "original" for e in evs)
    assert evs[0].ts == "2026-06-05T10:00:00.000Z"


def test_linear_meta_fields():
    evs = _parse("linear.jsonl")
    m = evs[1].meta  # a1
    assert m["sessionId"] == LINEAR_SID
    assert m["uuid"] == "a1"
    assert m["parentUuid"] == "u1"
    assert m["version"] == "2.1.161"
    assert m["cwd"] == "/Users/me/proj"
    assert m["gitBranch"] == "main"
    assert m["source_file"] == "linear.jsonl"
    assert m["record_type"] == "assistant"


def test_cyclic_parentuuid_does_not_hang():
    import json as _json
    sid = "99999999-9999-9999-9999-999999999999"
    recs = [
        {"type": "user", "sessionId": sid, "uuid": "x", "parentUuid": "y",
         "timestamp": "2026-06-05T10:00:00.000Z",
         "message": {"role": "user", "content": "X"}},
        {"type": "user", "sessionId": sid, "uuid": "y", "parentUuid": "x",
         "timestamp": "2026-06-05T10:00:01.000Z",
         "message": {"role": "user", "content": "Y"}},
    ]
    text = "\n".join(_json.dumps(r) for r in recs)
    evs = list(ClaudeCodeNormalizer().parse(None, text))
    assert len(evs) == 2
    # the cycle is broken -> at least one node is treated as a root
    assert any(e.parent_key is None for e in evs)


MESSY_SID = "66666666-6666-6666-6666-666666666666"


def test_messy_drops_thinking_system_toolresult_and_unknown():
    evs = _parse("messy.jsonl")
    kept_uuids = {e.meta["uuid"] for e in evs}
    # s1 (system), t1 (tool_result user), qo1 (queue-operation) never produce events
    assert "s1" not in kept_uuids
    assert "t1" not in kept_uuids
    assert "qo1" not in kept_uuids


def test_messy_assistant_text_excludes_thinking_and_tooluse():
    evs = _parse("messy.jsonl")
    a1 = next(e for e in evs if e.meta["uuid"] == "a1" and not e.meta.get("artifact"))
    assert a1.content == "Answer with code"


def test_messy_relinks_assistant_across_dropped_system():
    evs = _parse("messy.jsonl")
    a1 = next(e for e in evs if e.meta["uuid"] == "a1" and not e.meta.get("artifact"))
    # a1.parentUuid is s1 (dropped); it relinks to the nearest kept ancestor u1
    assert a1.parent_key == f"{MESSY_SID}:u1"


def test_messy_partial_last_line_is_skipped():
    evs = _parse("messy.jsonl")
    assert all(e.meta["uuid"] != "u3" for e in evs)
    assert all("truncat" not in e.content for e in evs)


def test_messy_write_md_becomes_artifact_event():
    evs = _parse("messy.jsonl")
    art = next(e for e in evs if e.meta.get("artifact"))
    assert art.role == "assistant"
    assert art.content == "# Spec\n\nbody of the spec"
    assert art.meta["tool"] == "Write"
    assert art.meta["file_path"] == "/Users/me/proj/docs/spec.md"


def test_messy_artifact_threads_after_its_assistant_event():
    evs = _parse("messy.jsonl")
    a1_main = next(e for e in evs if e.meta["uuid"] == "a1" and not e.meta.get("artifact"))
    art = next(e for e in evs if e.meta.get("artifact"))
    assert art.key == f"{MESSY_SID}:a1:art:0"
    assert art.parent_key == a1_main.key          # artifact hangs off its own assistant turn


def test_messy_followup_user_threads_to_assistant_not_artifact():
    evs = _parse("messy.jsonl")
    a1_main = next(e for e in evs if e.meta["uuid"] == "a1" and not e.meta.get("artifact"))
    u2 = next(e for e in evs if e.meta["uuid"] == "u2")
    assert u2.parent_key == a1_main.key           # descendants attach to the main turn


def test_a_write_in_its_own_record_stays_linear():
    # Claude Code writes the assistant's text and its tool call as separate records.
    from spine.ingest import build_events
    from spine.branches import enumerate_branches
    sid = _sid(20)
    recs = [_rec(sid, "u1", None, "Write the spec"),
            _rec(sid, "a1", "u1", [{"type": "text", "text": "Writing it now."}], type_="assistant"),
            _rec(sid, "a2", "a1", [{"type": "tool_use", "name": "Write",
                                    "input": {"file_path": "/x/spec.md", "content": "# Spec"}}],
                 type_="assistant"),
            _rec(sid, "t1", "a2", [{"type": "tool_result", "content": "ok"}]),
            _rec(sid, "a3", "t1", "Done.", type_="assistant")]
    evs = _parse_recs(recs)
    art = next(e for e in evs if e.meta.get("artifact"))
    a3 = next(e for e in evs if e.meta["uuid"] == "a3")
    assert art.parent_key == f"{sid}:a1"
    assert a3.parent_key == art.key               # the chat goes on after the artifact
    assert len(enumerate_branches(build_events(evs, "2026-06-05T10:00:00+00:00"))) == 1


def test_only_md_writes_become_artifacts_and_chain():
    # negative case (justifies the artifact-extension guard) + multi-artifact chaining, in one
    # self-contained record: a .py Write and an Edit are excluded; two .md Writes chain.
    import json as _json
    sid = "88888888-8888-8888-8888-888888888888"
    rec = {"type": "assistant", "sessionId": sid, "uuid": "a",
           "parentUuid": None, "timestamp": "2026-06-05T10:00:00.000Z",
           "message": {"role": "assistant", "content": [
               {"type": "text", "text": "ok"},
               {"type": "tool_use", "name": "Write",
                "input": {"file_path": "/x/one.md", "content": "# One"}},
               {"type": "tool_use", "name": "Write",
                "input": {"file_path": "/x/script.py", "content": "print(1)"}},
               {"type": "tool_use", "name": "Edit",
                "input": {"file_path": "/x/one.md", "old_string": "a", "new_string": "b"}},
               {"type": "tool_use", "name": "Write",
                "input": {"file_path": "/x/two.md", "content": "# Two"}},
           ]}}
    evs = list(ClaudeCodeNormalizer().parse(None, _json.dumps(rec)))
    arts = [e for e in evs if e.meta.get("artifact")]
    assert [a.meta["file_path"] for a in arts] == ["/x/one.md", "/x/two.md"]  # .py + Edit excluded
    main = next(e for e in evs if not e.meta.get("artifact"))
    assert arts[0].key == f"{sid}:a:art:0" and arts[0].parent_key == main.key
    assert arts[1].key == f"{sid}:a:art:1" and arts[1].parent_key == arts[0].key


def test_messy_file_attachment_becomes_user_event():
    evs = _parse("messy.jsonl")
    att = next(e for e in evs if e.meta.get("attachment"))
    assert att.role == "user"
    assert att.content == "# Attached\n\nuser supplied content"
    assert att.meta["filename"] == "notes.md"
    assert att.meta["file_path"] == "/Users/me/Desktop/notes.md"
    assert att.key == f"{MESSY_SID}:att1"
    assert att.parent_key == f"{MESSY_SID}:u2"


def test_messy_image_attachment_is_dropped_by_guard():
    evs = _parse("messy.jsonl")
    # att2 is a .png with a base64 payload -> no event, content never leaks
    assert all(e.meta["uuid"] != "att2" for e in evs)
    assert all("iVBORw0KGgo" not in e.content for e in evs)


def test_attachment_guard_unit():
    from spine.normalizer.claude_code import _attachment_text
    ok = {"type": "file", "filename": "a.md",
          "content": {"type": "text", "file": {"filePath": "/x/a.md", "content": "hello"}}}
    assert _attachment_text(ok) == ("/x/a.md", "hello")
    png = {"type": "file", "filename": "a.png",
           "content": {"type": "text", "file": {"filePath": "/x/a.png", "content": "data"}}}
    assert _attachment_text(png) is None                       # extension blocklist
    nul = {"type": "file", "filename": "a.bin",
           "content": {"type": "text", "file": {"filePath": "/x/a.bin", "content": "a\x00b"}}}
    assert _attachment_text(nul) is None                       # NUL sniff
    b64 = {"type": "file", "filename": "noext",
           "content": {"type": "text", "file": {"filePath": "/x/noext",
                                                "content": "QUJD" * 1000}}}
    assert _attachment_text(b64) is None                       # whitespace-free sniff
    assert _attachment_text({"type": "image"}) is None         # not a file
    assert _attachment_text({"type": "file", "content": 123}) is None  # weird shape


def test_role_comes_from_record_type_not_message_role():
    # a drifted message.role must not poison the event role (record type is authoritative)
    import json as _json
    sid = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
    rec = {"type": "user", "sessionId": sid, "uuid": "u1", "parentUuid": None,
           "timestamp": "2026-06-05T10:00:00.000Z",
           "message": {"role": "tool", "content": "Hi"}}
    evs = list(ClaudeCodeNormalizer().parse(None, _json.dumps(rec)))
    assert len(evs) == 1
    assert evs[0].role == "user"


def test_thinking_only_assistant_emits_nothing_and_relinks():
    import json as _json
    sid = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
    recs = [
        {"type": "user", "sessionId": sid, "uuid": "u1", "parentUuid": None,
         "timestamp": "2026-06-05T10:00:00.000Z",
         "message": {"role": "user", "content": "Q"}},
        {"type": "assistant", "sessionId": sid, "uuid": "a1", "parentUuid": "u1",
         "timestamp": "2026-06-05T10:00:01.000Z",
         "message": {"role": "assistant",
                     "content": [{"type": "thinking", "thinking": "...", "signature": "x"}]}},
        {"type": "user", "sessionId": sid, "uuid": "u2", "parentUuid": "a1",
         "timestamp": "2026-06-05T10:00:02.000Z",
         "message": {"role": "user", "content": "Q2"}},
    ]
    text = "\n".join(_json.dumps(r) for r in recs)
    evs = list(ClaudeCodeNormalizer().parse(None, text))
    assert [e.meta["uuid"] for e in evs] == ["u1", "u2"]   # a1 (thinking-only) emits nothing
    assert evs[1].parent_key == evs[0].key                  # u2 relinks past a1 to u1


def test_duplicate_uuid_drift_keeps_first_no_crash():
    # drift guard: two records sharing a uuid must not produce a duplicate key
    # (which would reject the whole file via build_events). Keep first, drop later.
    import json as _json
    from spine.ingest import build_events
    sid = "cccccccc-cccc-cccc-cccc-cccccccccccc"
    recs = [
        {"type": "user", "sessionId": sid, "uuid": "dup", "parentUuid": None,
         "timestamp": "2026-06-05T10:00:00.000Z",
         "message": {"role": "user", "content": "first"}},
        {"type": "user", "sessionId": sid, "uuid": "dup", "parentUuid": None,
         "timestamp": "2026-06-05T10:00:01.000Z",
         "message": {"role": "user", "content": "second (duplicate uuid)"}},
    ]
    text = "\n".join(_json.dumps(r) for r in recs)
    raws = list(ClaudeCodeNormalizer().parse(None, text))
    assert [r.content for r in raws] == ["first"]   # first kept, duplicate dropped
    build_events(raws, "2026-06-10T00:00:00+00:00")  # must not raise duplicate-key


def test_artifact_exts_are_configurable():
    # the registry uses the .md default; a custom-exts instance captures more.
    import json as _json
    sid = "dddddddd-dddd-dddd-dddd-dddddddddddd"
    rec = {"type": "assistant", "sessionId": sid, "uuid": "a", "parentUuid": None,
           "timestamp": "2026-06-05T10:00:00.000Z",
           "message": {"role": "assistant", "content": [
               {"type": "tool_use", "name": "Write",
                "input": {"file_path": "/x/notes.txt", "content": "plain notes"}}]}}
    text = _json.dumps(rec)
    assert not any(e.meta.get("artifact") for e in ClaudeCodeNormalizer().parse(None, text))
    nz = ClaudeCodeNormalizer(artifact_exts=(".md", ".txt"))
    arts = [e for e in nz.parse(None, text) if e.meta.get("artifact")]
    assert [a.meta["file_path"] for a in arts] == ["/x/notes.txt"]
    assert arts[0].content == "plain notes"


# --- Harness content under the user role (Spec 2026-09-17) -------------------


def _sid(n):
    """Distinct-looking session id. The number is cosmetic -- it need not be unique."""
    return f"{n:08d}-0000-0000-0000-000000000000"


def _rec(sid, uuid, parent, content, type_="user", ts="2026-06-05T10:00:00.000Z", **extra):
    """One JSONL record. `content` is a str or a list of content blocks; `**extra`
    becomes a top-level record field (isMeta, isCompactSummary), not a message field."""
    d = {"type": type_, "sessionId": sid, "uuid": uuid, "parentUuid": parent,
         "timestamp": ts, "message": {"role": type_, "content": content}}
    d.update(extra)
    return d


def _parse_recs(recs):
    return list(ClaudeCodeNormalizer().parse(None, "\n".join(json.dumps(r) for r in recs)))


def test_ismeta_user_record_is_dropped_and_chain_relinks():
    # Skill injections and harness notices carry isMeta=true. 145 of 152 such blocks
    # in the corpus are skill files; none of them contains operator text.
    sid = _sid(1)
    recs = [
        _rec(sid, "u1", None, "Real question"),
        _rec(sid, "m1", "u1", [{"type": "text", "text": "Base directory for this skill: /x\n\n# Brainstorming"}],
             isMeta=True),
        _rec(sid, "a1", "m1", "Answer", type_="assistant"),
    ]
    evs = _parse_recs(recs)
    assert [e.meta["uuid"] for e in evs] == ["u1", "a1"]
    assert evs[1].parent_key == evs[0].key      # a1 attaches to u1, not to nothing


def test_ismeta_continue_message_is_dropped():
    sid = _sid(2)
    recs = [
        _rec(sid, "u1", None, "Question"),
        _rec(sid, "m1", "u1", [{"type": "text", "text": "Continue from where you left off."}],
             isMeta=True),
    ]
    evs = _parse_recs(recs)
    assert [e.meta["uuid"] for e in evs] == ["u1"]


def test_compact_summary_is_dropped():
    # The summary summarizes content that is already in the corpus as a session of
    # its own; it is assistant text under the user role.
    sid = _sid(3)
    recs = [
        _rec(sid, "c1", None, "This session is being continued from a previous conversation…",
             isCompactSummary=True),
        _rec(sid, "u1", "c1", "Carry on"),
    ]
    evs = _parse_recs(recs)
    assert [e.meta["uuid"] for e in evs] == ["u1"]
    assert evs[0].parent_key is None            # u1 becomes the root


def test_ismeta_does_not_touch_assistant_records():
    # Handoff rule 3: assistant blocks stay untouched.
    sid = _sid(4)
    recs = [_rec(sid, "a1", None, "Answer with isMeta", type_="assistant", isMeta=True)]
    evs = _parse_recs(recs)
    assert len(evs) == 1
    assert evs[0].role == "assistant"


def test_falsy_ismeta_keeps_the_record():
    # `d.get("isMeta")` must stay a truthiness check, not `"isMeta" in d` -- a refactor to
    # membership would silently delete every user turn that carries the field as false.
    sid = _sid(14)
    evs = _parse_recs([_rec(sid, "u1", None, "Real question", isMeta=False)])
    assert len(evs) == 1
    assert evs[0].content == "Real question"


def test_compact_summary_flag_does_not_touch_assistant_records():
    # Symmetric to test_ismeta_does_not_touch_assistant_records, which covers only one
    # of the two boolean fields.
    sid = _sid(15)
    evs = _parse_recs([_rec(sid, "a1", None, "Answer", type_="assistant", isCompactSummary=True)])
    assert len(evs) == 1
    assert evs[0].role == "assistant"


def test_task_notification_is_dropped_and_chain_relinks():
    # Largest single category: 134 blocks, 964,753 bytes in the corpus. Subagent
    # reports, injected by the harness under the user role.
    sid = _sid(5)
    recs = [
        _rec(sid, "u1", None, "Start the agents"),
        _rec(sid, "n1", "u1",
             "<task-notification>\n<task-id>abc</task-id>\nAgent done.\n</task-notification>"),
        _rec(sid, "a1", "n1", "Summary", type_="assistant"),
    ]
    evs = _parse_recs(recs)
    assert [e.meta["uuid"] for e in evs] == ["u1", "a1"]
    assert evs[1].parent_key == evs[0].key


def test_request_interrupted_is_dropped_without_ismeta():
    # This notice arrives as a content list WITHOUT isMeta -- the reason the denylist
    # is needed in addition to the boolean fields.
    sid = _sid(6)
    recs = [
        _rec(sid, "u1", None, "Do something"),
        _rec(sid, "i1", "u1", [{"type": "text", "text": "[Request interrupted by user]"}]),
        _rec(sid, "u2", "i1", "Different plan"),
    ]
    evs = _parse_recs(recs)
    assert [e.meta["uuid"] for e in evs] == ["u1", "u2"]
    assert evs[1].parent_key == evs[0].key


def test_command_name_and_local_command_stdout_are_dropped():
    # The long tail of the denylist: <command-name> is 2 blocks / 268 B, and
    # <local-command-stdout> 1 block / 55 B in the corpus. Both stay on the list because
    # slash-command expansion will recur. That both are ON the list is pinned by
    # test_denylist_membership_is_pinned below; this test covers the behaviour, and a
    # break in either marker fails it without naming which.
    sid = _sid(7)
    recs = [
        _rec(sid, "c1", None, "<command-name>/clear</command-name>"),
        _rec(sid, "o1", "c1", "<local-command-stdout>ok</local-command-stdout>"),
        _rec(sid, "u1", "o1", "Carry on"),
    ]
    evs = _parse_recs(recs)
    assert [e.meta["uuid"] for e in evs] == ["u1"]
    assert evs[0].parent_key is None


def test_quoted_marker_mid_text_survives():
    # Prefix-anchored, not substring: the operator must be able to talk about these
    # markers. Getting this wrong would delete user text -- the most dangerous
    # failure mode of this whole change.
    sid = _sid(8)
    body = ("I noticed that '[Request interrupted by user]' is stored in the corpus "
            "as something I said. Please filter it.")
    evs = _parse_recs([_rec(sid, "u1", None, body)])
    assert len(evs) == 1
    assert evs[0].content == body          # verbatim, nothing truncated


def test_kept_user_text_strips_before_prefix_check():
    # Directly against the function, not through parse(): _text_from_content already
    # strips, so a parse()-level test would not exercise _kept_user_text at all -- it
    # would stay green even if the strip inside _kept_user_text were deleted. The
    # function's contract is that it tolerates unstripped input (that is how
    # hermes._kept_text is called too).
    from spine.normalizer.claude_code import _kept_user_text
    assert _kept_user_text({}, "\n\n  <task-notification>x</task-notification>") is None
    assert _kept_user_text({}, "   \n  ") is None
    assert _kept_user_text({}, "  A real question  ") == "A real question"


def test_denylist_entries_contain_no_paths():
    # Spec 3.2.1: the filter must work for any user of the normalizer, so no rule may
    # carry a path. What this checks is exactly that: no path separator and no
    # home-directory marker in any entry. That all skill injections begin with
    # "Base directory for this skill: /Users/<name>/..." is a finding of the corpus
    # census -- NOT a filter condition.
    from spine.normalizer.claude_code import _HARNESS_USER_PREFIXES
    assert _HARNESS_USER_PREFIXES
    for prefix in _HARNESS_USER_PREFIXES:
        assert "/" not in prefix, f"path-dependent entry: {prefix!r}"
        assert "~" not in prefix, f"path-dependent entry: {prefix!r}"


def test_denylist_membership_is_pinned():
    # Membership guard. The named tests above document WHY each marker is on the list,
    # but each of them only proves that ITS marker is dropped -- none would notice an
    # entry being added or removed. Iterating the tuple and feeding entries back in
    # cannot close that: the filter drops whatever the tuple lists, so such a loop is
    # true for any content. Only an explicit literal pins membership.
    #
    # The cost is deliberate: every change to the denylist now costs a change here too.
    # For a list that deletes operator-attributed data, making additions a two-file edit
    # is the feature. In particular this is what keeps <system-reminder> off the list --
    # those blocks carry real operator text (Spec 3.3).
    from spine.normalizer.claude_code import _HARNESS_USER_PREFIXES
    assert _HARNESS_USER_PREFIXES == (
        "<task-notification",
        "[Request interrupted by user",
        "<command-name",
        "<local-command-stdout",
        "<local-command-stderr",
    )


def test_harness_marker_variants_are_dropped():
    # The entries carry no closing delimiter on purpose. Claude Code varies the tail of
    # these constructs, and the closing-bracket form missed real content: the
    # "for tool use" variant below occurs 10 times in the measured corpus and survived
    # the filter until this was fixed. The attribute case is the same failure shape,
    # anticipated rather than observed.
    for n, body in enumerate(["[Request interrupted by user for tool use]",
                              '<task-notification id="abc">report</task-notification>']):
        evs = _parse_recs([_rec(_sid(31 + n), "u1", None, body),
                           _rec(_sid(31 + n), "u2", "u1", "Real question")])
        assert [e.meta["uuid"] for e in evs] == ["u2"], f"not dropped: {body[:40]!r}"


def test_system_reminder_block_survives_whole():
    # REGRESSION GUARD against the temptation to put <system-reminder> on the denylist.
    # Such blocks carry real operator messages with an injected notice prepended;
    # dropping them would delete user text. They are rare and small in the measured
    # corpus, but newer Claude Code versions emit more of them -- the reason to keep
    # them is the operator text they contain, not their rarity. See Spec 2026-09-17 3.3.
    sid = _sid(10)
    body = ('<system-reminder>\nYou are operating in a git worktree.\n'
            'Worktree path: /tmp/wt\n</system-reminder>\n\n'
            'We found a contamination in my data.')
    evs = _parse_recs([_rec(sid, "u1", None, body)])
    assert len(evs) == 1
    assert evs[0].role == "user"
    assert evs[0].content == body          # uncut, notice included


def test_assistant_record_with_harness_markers_is_untouched():
    # Handoff rule 3: nothing in the investigation implicates assistant blocks. An
    # assistant WRITING ABOUT a marker must survive.
    sid = _sid(11)
    body = "<task-notification> is the marker we filter."
    evs = _parse_recs([_rec(sid, "a1", None, body, type_="assistant")])
    assert len(evs) == 1
    assert evs[0].role == "assistant"
    assert evs[0].content == body


def test_attachment_record_still_emitted():
    # Operator decision (Handoff 6): attachments stay. They arrive as their own record
    # type and the user filter must not run for them at all.
    #
    # The fixture is deliberately hostile and is NOT a mistake to clean up: the
    # attachment record carries isMeta=True AND its file content starts with a denylist
    # marker. Either one would drop this on a `user` record, so the test fails the
    # moment the filter reaches the attachment branch -- by the flag or by the text.
    # A benign fixture made this test inert, which is how it passed while the filter
    # was wired into that branch.
    sid = _sid(12)
    recs = [
        _rec(sid, "u1", None, '@"/tmp/handoff.md"'),
        {"type": "attachment", "sessionId": sid, "uuid": "at1", "parentUuid": "u1",
         "timestamp": "2026-06-05T10:00:01.000Z", "isMeta": True,
         "attachment": {"type": "file", "filename": "handoff.md",
                        "content": {"file": {"filePath": "/tmp/handoff.md",
                                             "content": "<task-notification> Handoff\nBody."}}}},
    ]
    evs = _parse_recs(recs)
    assert [e.meta["uuid"] for e in evs] == ["u1", "at1"]
    assert evs[0].content == '@"/tmp/handoff.md"'      # the reference line is operator text
    assert evs[1].meta["attachment"] is True
    assert evs[1].content == "<task-notification> Handoff\nBody."


def test_empty_user_text_after_filter_does_not_break_chain():
    # A user record with no visible text (e.g. a pure tool_result) was always dropped;
    # the filter must not change that. This CHARACTERIZES existing behaviour rather than
    # guarding the filter: the drop is enforced by pre-existing machinery
    # (_text_from_content ignores tool_result blocks, and `if text:` in _emit), so no
    # single-point mutation of the new code can break it.
    sid = _sid(13)
    recs = [
        _rec(sid, "u1", None, "Question"),
        _rec(sid, "t1", "u1", [{"type": "tool_result", "content": "whatever"}]),
        _rec(sid, "u2", "t1", "Second question"),
    ]
    evs = _parse_recs(recs)
    assert [e.meta["uuid"] for e in evs] == ["u1", "u2"]
    assert evs[1].parent_key == evs[0].key


def test_all_harness_document_yields_no_events():
    # Spec 3.4: a session that is nothing but harness content produces zero events and
    # is rejected by ingest_path with "no events parsed" -- visibly, not silently. This
    # never fires on the measured corpus (Spec 5.5), so nothing else reaches this path.
    assert _parse_recs([_rec(_sid(30), "m1", None, "skill body", isMeta=True)]) == []


def _title_rec(sid, title):
    """A `custom-title` record as Claude Code writes it: no uuid, repeated through the file."""
    return {"type": "custom-title", "customTitle": title, "sessionId": sid}


def test_title_is_the_last_custom_title_on_every_event():
    sid = _sid(40)
    recs = [
        _title_rec(sid, "Alt"),
        _rec(sid, "u1", None, "Question"),
        _rec(sid, "a1", "u1", [{"type": "text", "text": "Answer"}], type_="assistant"),
        _title_rec(sid, "Neu"),
    ]
    evs = _parse_recs(recs)
    assert [e.meta["uuid"] for e in evs] == ["u1", "a1"]
    assert [e.meta["title"] for e in evs] == ["Neu", "Neu"]


def test_title_skips_empty_and_non_string_custom_titles():
    sid = _sid(41)
    recs = [
        _title_rec(sid, "Gut"),
        _rec(sid, "u1", None, "Question"),
        _title_rec(sid, ""),
        _title_rec(sid, "  "),
        _title_rec(sid, None),
    ]
    evs = _parse_recs(recs)
    assert [e.meta["title"] for e in evs] == ["Gut"]


def test_no_custom_title_gives_no_title():
    from spine.log import document_title
    evs = _parse("linear.jsonl")
    assert all(e.meta.get("title") is None for e in evs)
    assert document_title(evs[0].meta, evs[0].content) == "First question"
