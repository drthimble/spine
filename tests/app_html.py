"""Read the app's pages the way a user sees them, so its tests say WHAT a page shows and does,
not how the markup is built (stdlib html.parser, no dependency).

    page = parse(response.get_data(as_text=True))
    card = page.one("[data-card=wiki]")
    assert card.one("[data-state]").text == "home (Arbeitskopie vorhanden)"
    assert notes(card) == [("ok", "Gespeichert.")]
    assert "nur freigegebene · 2 Freigaben offen" in card.one("[data-sink=team]").chips

Select by the pages' hooks and by what an element is, never by a CSS class or a wrapper:

    data-card="<name>"   a card or tile: settings cards (sources, archive, tags, enrich, author,
                         wiki, hindsight, backup), the overview's tiles (chats, topics, last-run)
                         and cards (sources, sinks), the run panel (run, also id="run"), a chat's
                         sections (targets, preview, summary, transcript), the delete page's
                         (preview, targets), the restore page's (preview), the chats list (chats)
    data-sink="<name>"   what stands for one sink: its row in the settings and on the overview,
                         its card on the approvals page, its line in the overview's last run, its
                         row on the delete page and in a chat's box "Freigaben"
    data-chat="<id>"     a chat: its table row (approvals, chats), the head of its page
    data-source="<path>" a source's row (settings, overview), by its path as written
    data-note="ok|warn|info"  a message: ok confirms, warn refuses or warns, info explains
    data-state           the element whose text is the state of the card or row it is in
    data-chip            a short label of the item it is in (a sink's chips, a badge, a count)
    data-sub             the second title below a chat's own one (its enrichment's)
    data-help            the help block of a card or page
    data-mark="error|held"  text the page marks (in red, in grey) as an error or as held back:
                         the overview's last run
    data-reasons="<what>"  the fold of the reasons or warnings of a part of the overview's last
                         run: warnings, enrich, sink:<name>

and by ids, roles, aria-labels, aria-current, form actions, field names and the elements that
carry behaviour (form, button, input, select, option, textarea, a, details, summary, pre, nav,
h2, h3, progress).

Selectors: a compound is an optional tag, then any of #id, .class, [attr], [attr=value] (value
bare or quoted; also ^=, $=, *=, ~=); compounds joined by a space (descendant) or ">" (child);
alternatives by ",". `text=` filters by the exact visible text.
"""
from __future__ import annotations

import re
from html.parser import HTMLParser

VOID = frozenset({"tag", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta",
                  "source", "track", "wbr"})
INVISIBLE = frozenset({"head", "script", "style", "template", "title"})
# Phrasing elements whose text runs on with its neighbours'; any other element (and an inline one
# marked as a chip, a second title or a state) stands apart, as on the screen.
INLINE = frozenset({"a", "abbr", "b", "bdi", "bdo", "cite", "code", "data", "dfn", "em", "i",
                    "kbd", "label", "mark", "q", "s", "samp", "small", "span", "strong", "sub",
                    "sup", "time", "u", "var"})
APART = ("data-chip", "data-sub", "data-state")


class Node:
    """An element: its tag, its attributes (values unescaped; a bare attribute has ""), its
    children (Nodes and strings, unescaped) and its position in the document (`pos`: compare
    two to say which comes first)."""

    def __init__(self, tag: str, attrs: dict[str, str], parent: Node | None, pos: int):
        self.tag, self.attrs, self.parent, self.pos = tag, attrs, parent, pos
        self.children: list[Node | str] = []

    def __repr__(self) -> str:
        attrs = "".join(f' {k}="{v}"' if v else f" {k}" for k, v in self.attrs.items())
        return f"<{self.tag}{attrs}> {self.text[:80]!r}"

    # --- attributes ---------------------------------------------------------------------------

    def get(self, name: str, default: str | None = None) -> str | None:
        return self.attrs.get(name, default)

    def has(self, name: str) -> bool:
        return name in self.attrs

    def __getitem__(self, name: str) -> str:
        return self.attrs[name]

    # --- text ---------------------------------------------------------------------------------

    @property
    def text(self) -> str:
        """The visible text, whitespace collapsed: what the user reads. Block elements stand
        apart by a space, inline ones run on (see INLINE)."""
        parts: list[str] = []
        self._text(parts)
        return re.sub(r"\s+", " ", "".join(parts)).strip()

    def _text(self, parts: list[str]) -> None:
        for child in self.children:
            if isinstance(child, str):
                parts.append(child)
            elif child.tag not in INVISIBLE:
                apart = child.tag not in INLINE or any(child.has(a) for a in APART)
                if apart:
                    parts.append(" ")
                child._text(parts)
                if apart:
                    parts.append(" ")

    @property
    def raw_text(self) -> str:
        """The text exactly as it stands (for a <pre> or a <textarea>), unescaped. Like a
        browser, a <pre> or <textarea> drops the one newline right after its start tag."""
        parts: list[str] = []
        self._raw(parts)
        raw = "".join(parts)
        return raw.removeprefix("\n") if self.tag in ("textarea", "pre") else raw

    def _raw(self, parts: list[str]) -> None:
        for child in self.children:
            if isinstance(child, str):
                parts.append(child)
            else:
                child._raw(parts)

    @property
    def chips(self) -> list[str]:
        """The texts of the chips in this element, in their order."""
        return [chip.text for chip in self.all("[data-chip]")]

    # --- finding ------------------------------------------------------------------------------

    def descendants(self):
        for child in self.children:
            if isinstance(child, Node):
                yield child
                yield from child.descendants()

    def all(self, selector: str, text: str | None = None) -> list[Node]:
        """Every element below this one that matches `selector` (and shows exactly `text`), in
        document order."""
        groups = [_compile(group) for group in _split_groups(selector)]
        found = [node for node in self.descendants()
                 if any(_matches(node, chain, self) for chain in groups)]
        return [node for node in found if text is None or node.text == text]

    def first(self, selector: str, text: str | None = None) -> Node | None:
        """The first element that matches, or None."""
        found = self.all(selector, text)
        return found[0] if found else None

    def one(self, selector: str, text: str | None = None) -> Node:
        """The one element that matches; fails, saying how many did, when that is not one."""
        found = self.all(selector, text)
        if len(found) != 1:
            shown = f" with text {text!r}" if text is not None else ""
            raise AssertionError(f"{len(found)} elements match {selector!r}{shown} in {self!r}")
        return found[0]

    def closest(self, selector: str) -> Node | None:
        """This element or the nearest one above it that matches, or None."""
        chain = _compile(selector)
        node: Node | None = self
        while node is not None:
            if _matches(node, chain, None):
                return node
            node = node.parent
        return None


def parse(markup: str) -> Node:
    """The document `markup` as a tree; its root is a Node with the tag "#document"."""
    builder = _Builder()
    builder.feed(markup)
    builder.close()
    return builder.root


# --- shortcuts the app's tests share ---------------------------------------------------------

def notes(node: Node) -> list[tuple[str, str]]:
    """The messages in `node`, as (kind, visible text), in their order."""
    return [(note["data-note"], note.text) for note in node.all("[data-note]")]


# A German letter: what a page in English must not show (its fixtures have none in their data).
UMLAUT = re.compile("[äöüÄÖÜß]")


def english_page(response, status: int = 200) -> Node:
    """The page of `response`, with `status`, in English (GET /run is the panel alone): no
    German letter in what it says."""
    assert response.status_code == status
    raw = response.get_data(as_text=True)
    page = parse(raw)
    assert all(html["lang"] == "en" for html in page.all("html"))
    assert not UMLAUT.search(raw), UMLAUT.search(raw)
    return page


def form(node: Node, action: str) -> Node:
    """The one form in `node` that posts to `action`: its action is that path, or that path
    with an anchor (`#card`), which only says where the browser scrolls to afterwards."""
    return node.one(f'form[action="{action}"], form[action^="{action}#"]')


def posts_to(control: Node) -> str:
    """The path the form of `control` (a form, a button) posts to, without the anchor."""
    return control.closest("form")["action"].split("#", 1)[0]


def fields(node: Node) -> dict[str, str | list[str]]:
    """What the forms in `node` would send as they are shown, by field name: a text, hidden or
    password input's value, a ticked checkbox's value ("on" without one), a select's selected
    option (else its first), a textarea's text. Disabled fields (or in a disabled fieldset) send
    nothing, nor do buttons and file inputs. A name sent several times maps to the list of its
    values."""
    sent: dict[str, list[str]] = {}
    for field in node.all("input[name], select[name], textarea[name]"):
        if field.has("disabled") or field.closest("fieldset[disabled]") is not None:
            continue
        name = field["name"]
        value: str | None
        if field.tag == "textarea":
            value = field.raw_text
        elif field.tag == "select":
            chosen = field.all("option[selected]") or field.all("option")[:1]
            value = chosen[0].get("value", chosen[0].text) if chosen else None
        elif field.get("type") in ("checkbox", "radio"):
            value = field.get("value", "on") if field.has("checked") else None
        elif field.get("type") in ("submit", "button", "file", "reset", "image"):
            value = None
        else:
            value = field.get("value", "")
        if value is not None:
            sent.setdefault(name, []).append(value)
    return {name: values[0] if len(values) == 1 else values for name, values in sent.items()}


def options(select: Node) -> list[tuple[str, str, bool]]:
    """The options of `select`: (value, visible text, selected), in their order."""
    return [(option.get("value", option.text), option.text, option.has("selected"))
            for option in select.all("option")]


def is_open(details: Node) -> bool:
    """Whether a <details> shows its content."""
    assert details.tag == "details", details
    return details.has("open")


def disabled(control: Node) -> bool:
    """Whether a control cannot be used: disabled itself or in a disabled fieldset."""
    return control.has("disabled") or control.closest("fieldset[disabled]") is not None


# --- the selector engine ---------------------------------------------------------------------

_COMPOUND = re.compile(r"(?P<tag>[a-zA-Z][a-zA-Z0-9-]*|\*)?"
                       r"(?P<rest>(?:#[\w-]+|\.[\w-]+|\[[^\]]+\])*)")
_PART = re.compile(r"""\#(?P<id>[\w-]+)|\.(?P<cls>[\w-]+)|\[\s*(?P<attr>[\w:-]+)\s*
    (?:(?P<op>[~^$*]?=)\s*(?:"(?P<dq>[^"]*)"|'(?P<sq>[^']*)'|(?P<bare>[^\]\s"']+)))?\s*\]""", re.VERBOSE)
_TOKEN = re.compile(r"""\s*(>|(?:[^\s>\[]|\[(?:"[^"]*"|'[^']*'|[^\]])*\])+)""")


def _split_groups(selector: str) -> list[str]:
    """`selector` split at the commas outside brackets."""
    groups, depth, quote, start = [], 0, None, 0
    for i, char in enumerate(selector):
        if quote:
            quote = None if char == quote else quote
        elif char in "\"'":
            quote = char
        elif char == "[":
            depth += 1
        elif char == "]":
            depth -= 1
        elif char == "," and depth == 0:
            groups.append(selector[start:i])
            start = i + 1
    groups.append(selector[start:])
    return groups


def _compile(selector: str) -> list[tuple[str, list]]:
    """`selector` (one alternative) as a chain of (combinator, tests), rightmost last."""
    tokens = _TOKEN.findall(selector.strip())
    if not tokens:
        raise ValueError(f"empty selector {selector!r}")
    chain: list[tuple[str, list]] = []
    combinator = " "
    for token in tokens:
        if token == ">":
            combinator = ">"
            continue
        match = _COMPOUND.fullmatch(token)
        if match is None:
            raise ValueError(f"cannot read {token!r} in selector {selector!r}")
        tests: list = []
        if match["tag"] and match["tag"] != "*":
            tests.append(("tag", match["tag"].lower()))
        parts = list(_PART.finditer(match["rest"]))
        if "".join(part.group(0) for part in parts) != match["rest"]:
            raise ValueError(f"cannot read {match['rest']!r} in selector {selector!r}")
        for part in parts:
            if part["id"]:
                tests.append(("=", "id", part["id"]))
            elif part["cls"]:
                tests.append(("~=", "class", part["cls"]))
            elif part["op"]:
                value = next(v for v in (part["dq"], part["sq"], part["bare"]) if v is not None)
                tests.append((part["op"], part["attr"], value))
            else:
                tests.append(("has", part["attr"]))
        chain.append((combinator, tests))
        combinator = " "
    return chain


def _test(node: Node, tests: list) -> bool:
    for test in tests:
        if test[0] == "tag":
            if node.tag != test[1]:
                return False
        elif test[0] == "has":
            if test[1] not in node.attrs:
                return False
        else:
            op, name, value = test
            actual = node.attrs.get(name)
            if actual is None:
                return False
            if not {"=": actual == value, "~=": value in actual.split(),
                    "^=": actual.startswith(value), "$=": actual.endswith(value),
                    "*=": value in actual}[op]:
                return False
    return True


def _matches(node: Node, chain: list, scope: Node | None) -> bool:
    """Whether `node` matches `chain`, its ancestors counted only below `scope`."""
    combinator, tests = chain[-1]
    if not _test(node, tests):
        return False
    if len(chain) == 1:
        return True
    rest = chain[:-1]
    parent = node.parent
    if combinator == ">":
        return parent is not None and parent is not scope and _matches(parent, rest, scope)
    while parent is not None and parent is not scope:
        if _matches(parent, rest, scope):
            return True
        parent = parent.parent
    return False


class _Builder(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.pos = 0
        self.root = Node("#document", {}, None, self.pos)
        self.stack = [self.root]

    def _add(self, tag, attrs) -> Node:
        self.pos += 1
        node = Node(tag, {k: "" if v is None else v for k, v in attrs}, self.stack[-1], self.pos)
        self.stack[-1].children.append(node)
        return node

    def handle_starttag(self, tag, attrs):
        node = self._add(tag, attrs)
        if tag not in VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self._add(tag, attrs)

    def handle_endtag(self, tag):
        if tag in VOID:
            return
        for depth in range(len(self.stack) - 1, 0, -1):
            if self.stack[depth].tag == tag:
                del self.stack[depth:]
                return

    def handle_data(self, data):
        self.stack[-1].children.append(data)
