import pytest

from spine.wiki.pagefile import PageContent, PageData, ref_of
from spine.wiki.plan import (
    Action,
    PageRules,
    all_topics,
    keep_promotable,
    labels_into,
    orphans,
    oversize_tokens,
    owner,
    page_form,
    page_parent,
    page_topics,
    plan_page,
    related,
    resolve_see_also,
    split_due,
    wanted,
)
from spine.wiki.records import PageRecord
from spine.wiki.topics import ChatRecord, Rules, TopicsFile, build_model, parse_topics
from tests.wiki_helpers import record

TODAY = "2026-06-01"


def model_of(chats, topics=TopicsFile({})):
    return build_model(chats, topics, {}, Rules(), TODAY)


def refs(*chats: ChatRecord) -> dict[str, ChatRecord]:
    """Ref -> record, in the order given."""
    return {ref_of(chat.path): chat for chat in chats}


def data(topic: str, *sources: ChatRecord | PageRecord, **split) -> PageData:
    """Page data of `topic` with `sources` (chats and pages) folded in, by the fingerprint of
    their body."""
    return PageData(topic, PageContent.empty(topic),
                    {(source.ref if isinstance(source, PageRecord) else ref_of(source.path)):
                     source.body_fp for source in sources},
                    "2026-05-01", "new", 0, **split)


def page(path: str, body_fp: str, kind: str = "human") -> PageRecord:
    """A human (or agent) page at `path` whose body has the fingerprint `body_fp`."""
    return PageRecord(path=path, kind=kind, author="tcgoellnitz", title=path, description="",
                      updated="2026-05-01", tags=("homelab",), body="", body_fp=body_fp)


def by_ref(*pages: PageRecord) -> dict[str, PageRecord]:
    return {each.ref: each for each in pages}


def test_helper_paths_are_chat_files():
    assert ref_of(record("c:1", "2026-05-01").path) == "2026/c-1"
    assert ref_of(record("c:a-b:2", "2025-12-31").path) == "2025/c-a-b-2"
    assert record("c:1", "2026-05-01", "ai/x", body_fp="fp").body_fp == "fp"


def test_page_topics_are_the_promoted_and_dormant_topics():
    chats = [record("c:1", "2026-05-01", "ai/x"), record("c:2", "2026-05-05", "ai/x"),
             record("c:3", "2026-05-15", "ai/x", "ai/cand"),
             record("c:4", "2025-01-01", "ai/old"), record("c:5", "2025-01-10", "ai/old"),
             record("c:6", "2025-02-01", "ai/old")]
    model = model_of(chats)
    assert model.topics["ai/old"].status == "dormant"
    assert page_topics(model) == ["ai/old", "ai/x"]


def test_chats_flow_into_the_nearest_ancestor_with_a_page():
    c1 = record("c:1", "2026-05-01", "ai/x/a")
    c2 = record("c:2", "2026-05-05", "ai/x/b")
    c3 = record("c:3", "2026-04-01", "ai/x/a/deep")
    c4 = record("c:4", "2026-05-02", "ai/y")
    model = model_of([c1, c2, c3, c4])
    pages = {"ai/x", "ai/x/b"}
    assert owner("ai/x/a", pages) == "ai/x"
    assert owner("ai/x/a/deep", pages) == "ai/x"
    assert owner("ai/x/b", pages) == "ai/x/b"
    assert owner("ai/x", pages) == "ai/x"
    assert owner("ai/y", pages) is None
    want = wanted(model, [c1, c2, c3, c4], pages)
    # Every page is a key, by id; its chats by (chat_date, chat_id). A chat whose topic has no
    # page above it (ai/y) flows nowhere.
    assert want == {"ai/x": {"2026/c-3": c3, "2026/c-1": c1}, "ai/x/b": {"2026/c-2": c2}}
    assert list(want) == ["ai/x", "ai/x/b"]
    assert list(want["ai/x"]) == ["2026/c-3", "2026/c-1"]
    # A page whose chats all go into its subpages wants none.
    assert wanted(model, [c2], pages) == {"ai/x": {}, "ai/x/b": {"2026/c-2": c2}}


def test_chat_with_two_topics_flows_into_both_pages():
    c1 = record("c:1", "2026-05-01", "ai/x", "homelab/y")
    c2 = record("c:2", "2026-05-02", "ai/x", "ai/x/a")
    model = model_of([c1, c2])
    assert wanted(model, [c1, c2], {"ai/x", "homelab/y"}) == {
        "ai/x": {"2026/c-1": c1, "2026/c-2": c2}, "homelab/y": {"2026/c-1": c1}}


def test_chat_without_a_chat_file_path_flows_nowhere():
    good = record("c:1", "2026-05-01", "ai/x")
    loose = ChatRecord("c:2", "notes/c-2.md", "c:2", "2026-05-02", ("ai/x",))
    upper = ChatRecord("c:3", "chats/2026/C-3.md", "c:3", "2026-05-03", ("ai/x",))
    model = model_of([good, loose, upper])
    assert wanted(model, [good, loose, upper], {"ai/x"}) == {"ai/x": {"2026/c-1": good}}


def test_new_page_rebuilds_from_all_wanted_in_date_order():
    c1 = record("c:1", "2026-05-05", "ai/x")
    c2 = record("c:2", "2026-05-01", "ai/x")
    c3 = record("c:3", "2026-05-01", "ai/x")
    assert plan_page("ai/x", None, refs(c1, c3, c2), None) == Action(
        "ai/x", "rebuild", "new", (c2, c3, c1))


def test_new_chats_after_the_newest_source_are_folded():
    c1 = record("c:1", "2026-05-01", "ai/x", body_fp="a")
    c2 = record("c:2", "2026-05-05", "ai/x", body_fp="b")
    c3 = record("c:3", "2026-05-05", "ai/x", body_fp="c")  # same date, larger chat_id
    c4 = record("c:4", "2026-05-09", "ai/x", body_fp="d")
    assert plan_page("ai/x", data("ai/x", c1, c2), refs(c4, c1, c3, c2), None) == Action(
        "ai/x", "fold", "", (c3, c4))
    # Sources folded in any order: the newest one counts, not the last one listed.
    assert plan_page("ai/x", data("ai/x", c2, c1), refs(c1, c2, c4), None) == Action(
        "ai/x", "fold", "", (c4,))
    # Page data without sources folds everything.
    assert plan_page("ai/x", data("ai/x"), refs(c2, c1), None) == Action(
        "ai/x", "fold", "", (c1, c2))


def test_late_chat_rebuilds():
    c1 = record("c:1", "2026-05-01", "ai/x", body_fp="a")
    c2 = record("c:2", "2026-05-09", "ai/x", body_fp="b")
    late = record("c:3", "2026-05-05", "ai/x", body_fp="c")
    new = record("c:4", "2026-05-20", "ai/x", body_fp="d")
    assert plan_page("ai/x", data("ai/x", c1, c2), refs(new, late, c1, c2), None) == Action(
        "ai/x", "rebuild", "late chat", (c1, late, c2, new))
    # On the same date the chat_id decides: c:0 lies before c:2.
    same_day = record("c:0", "2026-05-09", "ai/x", body_fp="e")
    assert plan_page("ai/x", data("ai/x", c1, c2), refs(c1, c2, same_day), None) == Action(
        "ai/x", "rebuild", "late chat", (c1, same_day, c2))


def test_changed_fingerprint_rebuilds():
    c1 = record("c:1", "2026-05-01", "ai/x", body_fp="a")
    c2 = record("c:2", "2026-05-09", "ai/x", body_fp="b")
    edited = record("c:1", "2026-05-01", "ai/x", body_fp="a2")
    new = record("c:3", "2026-05-20", "ai/x", body_fp="c")
    assert plan_page("ai/x", data("ai/x", c1, c2), refs(c2, edited, new), None) == Action(
        "ai/x", "rebuild", "changed chat", (edited, c2, new))


def test_plan_rebuilds_on_changed_body():
    """A source whose chat file's body changed (a correction, or the chat grew) rebuilds the
    page; the front matter (labels, author, the content fingerprint) does not count."""
    chat = record("c:1", "2026-05-01", "ai/x", body_fp="neu")
    old = PageData("ai/x", PageContent.empty("ai/x"), {"2026/c-1": "alt"}, "2026-05-01", "new",
                   0)
    assert plan_page("ai/x", old, refs(chat), None) == Action(
        "ai/x", "rebuild", "changed chat", (chat,))
    same = record("c:1", "2026-05-01", "ai/x", "web/y", content_fp="other", body_fp="alt")
    assert plan_page("ai/x", old, refs(same), None) == Action("ai/x", "keep", "", ())


def test_removed_source_rebuilds():
    c1 = record("c:1", "2026-05-01", "ai/x", body_fp="a")
    c2 = record("c:2", "2026-05-09", "ai/x", body_fp="b")
    c3 = record("c:3", "2026-05-20", "ai/x", body_fp="c")
    assert plan_page("ai/x", data("ai/x", c1, c2), refs(c3, c2), None) == Action(
        "ai/x", "rebuild", "source removed", (c2, c3))
    # The first case that fits wins: a removed source before a changed one.
    edited = record("c:2", "2026-05-09", "ai/x", body_fp="b2")
    assert plan_page("ai/x", data("ai/x", c1, c2), refs(edited), None).reason == "source removed"
    # ... a changed source before a late chat.
    late = record("c:0", "2026-04-01", "ai/x", body_fp="z")
    assert plan_page("ai/x", data("ai/x", c1, c2), refs(c1, edited, late), None).reason == (
        "changed chat")


def test_source_that_cannot_be_read_keeps_the_page():
    c1 = record("c:1", "2026-05-01", "ai/x", body_fp="a")
    c2 = record("c:2", "2026-05-09", "ai/x", body_fp="b")
    new = record("c:3", "2026-05-20", "ai/x", body_fp="c")
    broken = {"2026/c-2"}
    keep = Action("ai/x", "keep", "", ())
    # c:2's chat file cannot be read: it is no removed source, and the page waits for it, new
    # chats and all (a fold could not show the LLM that source, a rebuild would drop it).
    assert plan_page("ai/x", data("ai/x", c1, c2), refs(c1), None, broken) == keep
    assert plan_page("ai/x", data("ai/x", c1, c2), refs(c1, new), None, broken) == keep
    # A command or a split rebuilds from the chats that can be read.
    assert plan_page("ai/x", data("ai/x", c1, c2), refs(c1, new), "command", broken) == Action(
        "ai/x", "rebuild", "command", (c1, new))
    # A file that cannot be read and is no source changes nothing.
    assert plan_page("ai/x", data("ai/x", c1), refs(c1, new), None, broken) == Action(
        "ai/x", "fold", "", (new,))


def test_forced_rebuilds_and_unchanged_keeps():
    c1 = record("c:1", "2026-05-01", "ai/x", body_fp="a")
    c2 = record("c:2", "2026-05-09", "ai/x", body_fp="b")
    want = refs(c2, c1)
    assert plan_page("ai/x", data("ai/x", c1, c2), want, None) == Action("ai/x", "keep", "", ())
    for forced in ("command", "split", "invalid data"):
        assert plan_page("ai/x", data("ai/x", c1, c2), want, forced) == Action(
            "ai/x", "rebuild", forced, (c1, c2))
    # Forced wins over missing data.
    assert plan_page("ai/x", None, want, "invalid data").reason == "invalid data"
    with pytest.raises(ValueError, match="'regen'"):
        plan_page("ai/x", None, want, "regen")


def test_orphans_are_topics_without_a_page():
    assert orphans(iter(["ai/c", "ai/a", "ai/b", "ai/c"]), {"ai/a", "ai/d"}) == ["ai/b", "ai/c"]
    assert orphans([], {"ai/a"}) == []


def test_labels_into_names_the_labels_that_bring_the_chat():
    topics = parse_topics('[topics."ai/hermes-agent"]\naliases = ["homelab/hermes"]\n')
    chat = record("c:1", "2026-05-01", "Homelab/Hermes", "ai/hermes-agent/skills", "ai/other")
    model = model_of([chat], topics)
    pages = {"ai/hermes-agent", "ai/other"}
    # As written, in their order; the alias brings the chat as much as the subtopic does.
    assert labels_into(chat, "ai/hermes-agent", model, pages) == (
        "Homelab/Hermes", "ai/hermes-agent/skills")
    assert labels_into(chat, "ai/other", model, pages) == ("ai/other",)
    assert labels_into(chat, "ai/elsewhere", model, pages) == ()
    # With a page of its own, the subtopic's label brings the chat there instead.
    pages = {"ai/hermes-agent", "ai/hermes-agent/skills"}
    assert labels_into(chat, "ai/hermes-agent", model, pages) == ("Homelab/Hermes",)
    assert labels_into(chat, "ai/hermes-agent/skills", model, pages) == (
        "ai/hermes-agent/skills",)


def test_related_by_shared_chats_without_family_and_see_also():
    chats = [record("c:1", "2026-05-01", "ai/x/a/b", "homelab/y", "dev/z", "dev/w", "dev/q"),
             record("c:2", "2026-05-02", "ai/x/a", "homelab/y", "dev/z", "dev/w", "dev/q"),
             record("c:3", "2026-05-03", "ai/x/a", "homelab/y", "dev/v"),
             record("c:4", "2026-05-04", "ai/x/a", "dev/u", "ai/x/ab")]
    model = model_of(chats)
    # dev/q shares two chats but has no page.
    pages = {"ai/x", "ai/x/a", "ai/x/a/b", "ai/x/ab", "homelab/y", "dev/z", "dev/w", "dev/v",
             "dev/u"}
    # ai/x (four shared chats) is an ancestor, ai/x/a/b a descendant: neither counts.
    assert related("ai/x/a", model, pages, PageRules(), ()) == [
        ("homelab/y", 3), ("dev/w", 2), ("dev/z", 2)]
    assert related("ai/x/a", model, pages, PageRules(), {"dev/w"}) == [
        ("homelab/y", 3), ("dev/z", 2)]
    assert related("ai/x/a", model, pages, PageRules(related_limit=2), ()) == [
        ("homelab/y", 3), ("dev/w", 2)]
    # From one shared chat: ai/x/ab is a sibling, not a descendant of ai/x/a.
    wide = PageRules(related_limit=10, related_min_shared=1)
    assert related("ai/x/a", model, pages, wide, ()) == [
        ("homelab/y", 3), ("dev/w", 2), ("dev/z", 2), ("ai/x/ab", 1), ("dev/u", 1),
        ("dev/v", 1)]


def test_see_also_files_and_topics_with_findings():
    topics = parse_topics(
        '[topics."ai/x"]\n'
        'see_also = ["notes/setup.md", "notes/missing.md", "Homelab/Caddy", "dev/no-page",\n'
        '            "homelab/caddy/tls", "../outside.md", "homelab/reverse-proxy"]\n'
        '[topics."homelab/reverse-proxy"]\naliases = ["homelab/caddy"]\n')
    pages = {"ai/x", "homelab/reverse-proxy", "homelab/reverse-proxy/tls"}
    files = {"notes/setup.md", "outside.md", "../outside.md"}
    entries = topics.entries["ai/x"].see_also
    found, findings = resolve_see_also("ai/x", entries, topics, pages, files.__contains__)
    # Topics go through topics.toml (an alias, a subtopic below one); the same page once.
    assert found == [("file", "notes/setup.md"), ("page", "homelab/reverse-proxy"),
                     ("page", "homelab/reverse-proxy/tls")]
    assert findings == [
        "see_also 'notes/missing.md' of 'ai/x': no such file",
        "see_also 'dev/no-page' of 'ai/x': no page for this topic",
        # A path that leaves the repository is no file of it.
        "see_also '../outside.md' of 'ai/x': no such file",
    ]


def test_split_due_waits_for_new_sources():
    rules, page_rules = Rules(), PageRules()
    unchecked = data("ai/x")
    # 16004 chars at 4 chars per token are 4001 tokens: more than split_tokens (4000).
    assert split_due(unchecked, 10, 16004, 4.0, page_rules, rules)
    assert not split_due(unchecked, 10, 16000, 4.0, page_rules, rules)
    checked = data("ai/x", split_checked=10)
    # A new try only after promote_chats (3) more sources.
    assert not split_due(checked, 12, 16004, 4.0, page_rules, rules)
    assert split_due(checked, 13, 16004, 4.0, page_rules, rules)
    assert not split_due(checked, 13, 16000, 4.0, page_rules, rules)
    assert split_due(checked, 11, 16004, 4.0, page_rules, Rules(promote_chats=1))


def test_oversize_tokens_counts_only_above_the_split_threshold():
    rules = PageRules(split_tokens=1000)
    assert oversize_tokens(3000, 3.0, rules) is None            # exactly 1000: not above
    assert oversize_tokens(3003, 3.0, rules) == 1001.0


SPAN = [record(f"c:{i}", d, "ai/x") for i, d in enumerate(
    ["2026-04-01", "2026-04-05", "2026-04-15", "2026-04-20", "2026-04-22", "2026-05-01",
     "2026-05-02", "2026-05-03"])]
CHATS = refs(*SPAN)
R = [ref_of(chat.path) for chat in SPAN]


def _no_chats(target: str) -> tuple[ChatRecord, ...]:
    """No topic has chats before the split."""
    return ()


def test_groups_that_would_not_promote_are_dropped():
    groups = {
        "zeta": [R[0], R[1], R[2]],      # three chats over 14 days: a page
        "short": [R[3], R[4], R[5]],     # three chats over 11 days: none
        "few": [R[0], R[7]],             # two chats over 32 days: none
        "alpha": [R[7], R[0], R[5], R[6]],
    }
    assert keep_promotable("ai/x", groups, CHATS, Rules(), TopicsFile({}), {"ai/x"},
                           _no_chats) == {
        "alpha": (R[7], R[0], R[5], R[6]), "zeta": (R[0], R[1], R[2])}
    # The rules decide: two chats over ten days are enough here.
    kept = keep_promotable("ai/x", groups, CHATS, Rules(promote_chats=2, promote_days=10),
                           TopicsFile({}), {"ai/x"}, _no_chats)
    assert list(kept) == ["alpha", "few", "short", "zeta"]


def test_small_group_for_an_existing_subpage_stays():
    topics = parse_topics('[topics."ai/x/b"]\naliases = ["ai/x/old"]\n')
    groups = {"a": [R[0]], "old": [R[1]], "c": [R[2]]}
    pages = {"ai/x", "ai/x/a", "ai/x/b"}
    # ai/x/old means ai/x/b, which has a page.
    assert keep_promotable("ai/x", groups, CHATS, Rules(), topics, pages, _no_chats) == {
        "a": (R[0],), "old": (R[1],)}
    # A group without chats moves nothing: dropped, even with a page.
    assert keep_promotable("ai/x", {"a": []}, CHATS, Rules(), topics, pages, _no_chats) == {}


def test_group_for_an_existing_subtopic_counts_its_chats():
    # ai/x/old is a candidate with two chats; one more from the page promotes it (three chats
    # over 14 days). A chat it has already counts once.
    old = [record("c:10", "2026-04-01", "ai/x/old"), record("c:11", "2026-04-05", "ai/x/old")]
    existing = {"ai/x/old": old}
    groups = {"old": [R[2]], "again": [R[1]]}
    assert keep_promotable("ai/x", groups, CHATS, Rules(), TopicsFile({}), {"ai/x"},
                           lambda target: existing.get(target, ())) == {"old": (R[2],)}
    both = record("c:2", "2026-04-15", "ai/x", "ai/x/old")        # the chat of R[2]
    existing = {"ai/x/old": [old[0], both]}
    assert keep_promotable("ai/x", {"old": [R[2]]}, CHATS, Rules(), TopicsFile({}), {"ai/x"},
                           lambda target: existing.get(target, ())) == {}


def test_group_resolving_back_to_the_topic_is_dropped():
    topics = parse_topics('[topics."ai/x"]\naliases = ["ai/x/misc"]\n'
                          '[topics."dev/y"]\naliases = ["ai/x/elsewhere"]\n')
    groups = {"misc": R[:3], "elsewhere": R[3:6], "new": R[:3]}
    # Even with a page at the target, and enough chats.
    pages = {"ai/x", "dev/y"}
    assert keep_promotable("ai/x", groups, CHATS, Rules(), topics, pages, _no_chats) == {
        "new": tuple(R[:3])}


def test_own_pages_are_no_owners():
    chats = [record(f"c:{i}", d, "ai/x/a")
             for i, d in enumerate(["2026-05-01", "2026-05-05", "2026-05-15"])]
    model = model_of(chats)
    # ai/x/a would get a page, but it holds one of the user's: the caller passes the generated
    # pages only, and the chats flow past it into ai/x.
    assert page_topics(model) == ["ai/x", "ai/x/a"]
    generated = {"ai/x"}
    assert wanted(model, chats, generated) == {"ai/x": refs(*chats)}
    assert labels_into(chats[0], "ai/x", model, generated) == ("ai/x/a",)


def test_page_rules_defaults():
    assert PageRules() == PageRules(batch_tokens=20000, split_tokens=4000, related_limit=5,
                                    related_min_shared=2, split_excerpt_chars=600)


def test_changed_page_alone_is_folded():
    c1 = record("c:1", "2026-05-01", "homelab/x", body_fp="a")
    ports = page("homelab/ports.md", "p1")
    changed = page("homelab/ports.md", "p2")
    assert plan_page("homelab", data("homelab", c1, ports), refs(c1), None,
                     pages=by_ref(changed)) == Action("homelab", "fold", "", (), (changed,))
    # Unchanged: keep.
    assert plan_page("homelab", data("homelab", c1, ports), refs(c1), None,
                     pages=by_ref(ports)) == Action("homelab", "keep", "", ())
    # A page new to the topic is folded like a changed one; a page without chats too.
    notes = page("notes/nas.md", "n1", "agent")
    assert plan_page("homelab", data("homelab", ports), {}, None,
                     pages=by_ref(ports, notes)) == Action("homelab", "fold", "", (), (notes,))


def test_new_chat_and_changed_pages_fold_in_one_action():
    c1 = record("c:1", "2026-05-01", "homelab/x", body_fp="a")
    c2 = record("c:2", "2026-05-09", "homelab/x", body_fp="b")
    ports = page("homelab/ports.md", "p1")
    backup = page("backup.md", "b1")
    changed = page("homelab/ports.md", "p2")
    new = page("aaa.md", "x1")
    assert plan_page("homelab", data("homelab", c1, ports, backup), refs(c1, c2), None,
                     pages=by_ref(changed, backup, new)) == Action(
        "homelab", "fold", "", (c2,), (new, changed))


def test_removed_page_rebuilds_with_all_chats_and_pages():
    c1 = record("c:1", "2026-05-01", "homelab/x", body_fp="a")
    c2 = record("c:2", "2026-05-09", "homelab/x", body_fp="b")
    ports = page("homelab/ports.md", "p1")
    backup = page("backup.md", "b1")
    assert plan_page("homelab", data("homelab", c1, ports, backup), refs(c2, c1), None,
                     pages=by_ref(ports)) == Action(
        "homelab", "rebuild", "source removed", (c1, c2), (ports,))
    # Before the chat rules: a changed chat as well still reads "source removed".
    edited = record("c:1", "2026-05-01", "homelab/x", body_fp="a2")
    assert plan_page("homelab", data("homelab", c1, ports), refs(edited), None,
                     pages={}).reason == "source removed"
    # A chat file that cannot be read keeps the page before that.
    assert plan_page("homelab", data("homelab", c1, ports), {}, None, {"2026/c-1"},
                     pages={}) == Action("homelab", "keep", "", ())


def test_changed_chat_and_changed_page_rebuild():
    c1 = record("c:1", "2026-05-01", "homelab/x", body_fp="a")
    edited = record("c:1", "2026-05-01", "homelab/x", body_fp="a2")
    ports = page("homelab/ports.md", "p1")
    changed = page("homelab/ports.md", "p2")
    assert plan_page("homelab", data("homelab", c1, ports), refs(edited), None,
                     pages=by_ref(changed)) == Action(
        "homelab", "rebuild", "changed chat", (edited,), (changed,))


def test_page_refs_do_not_count_as_chats():
    """Page refs are no chats: they are never "removed" for want of a chat, and never the
    newest source a new chat must follow."""
    c1 = record("c:1", "2026-05-01", "homelab/x", body_fp="a")
    c2 = record("c:2", "2026-05-09", "homelab/x", body_fp="b")
    ports = page("homelab/ports.md", "p1")
    assert plan_page("homelab", data("homelab", c1, ports), refs(c1, c2), None,
                     pages=by_ref(ports)) == Action("homelab", "fold", "", (c2,))
    late = record("c:0", "2026-04-01", "homelab/x", body_fp="z")
    assert plan_page("homelab", data("homelab", c1, ports), refs(late, c1), None,
                     pages=by_ref(ports)) == Action(
        "homelab", "rebuild", "late chat", (late, c1), (ports,))


def test_new_or_forced_rebuild_carries_all_pages():
    c1 = record("c:1", "2026-05-01", "homelab/x", body_fp="a")
    ports = page("homelab/ports.md", "p1")
    backup = page("backup.md", "b1")
    assert plan_page("homelab", None, {}, None, pages=by_ref(ports, backup)) == Action(
        "homelab", "rebuild", "new", (), (backup, ports))
    assert plan_page("homelab", data("homelab", c1, ports), refs(c1), "command",
                     pages=by_ref(ports, backup)) == Action(
        "homelab", "rebuild", "command", (c1,), (backup, ports))


def test_page_form_is_links_without_chats_and_agent_pages():
    assert page_form(0, 0) == "links"
    assert page_form(0, 1) == "llm"
    assert page_form(2, 0) == "llm"
    assert page_form(3, 2) == "llm"


def test_page_parent_is_the_nearest_ancestor_with_a_page():
    assert page_parent("homelab/backup-mac/nas", {"homelab"}) == "homelab"
    assert page_parent("homelab/backup-mac/nas", {"homelab", "homelab/backup-mac"}) == (
        "homelab/backup-mac")
    assert page_parent("homelab/backup-mac/nas", {"homelab/backup-mac/nas"}) is None
    assert page_parent("homelab/backup-mac", {"homelab"}) == "homelab"
    assert page_parent("homelab", {"homelab"}) is None
    assert page_parent("homelab/x/y", set()) is None


def test_all_topics_joins_promoted_and_tagged():
    chats = [record("c:1", "2026-05-01", "ai/x"), record("c:2", "2026-05-05", "ai/x"),
             record("c:3", "2026-05-15", "ai/x")]
    model = model_of(chats)
    assert page_topics(model) == ["ai/x"]
    assert all_topics(model, {"homelab", "ai/x", "kitchen/bread"}) == [
        "ai/x", "homelab", "kitchen/bread"]
    assert all_topics(model, ()) == ["ai/x"]
