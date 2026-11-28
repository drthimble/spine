"""tests/app_html.py, the reader of the app's pages its tests use: a wrong answer there would
let every test that relies on it pass or fail for the wrong reason."""
import pytest

from tests.app_html import disabled, fields, is_open, notes, options, parse

PAGE = """<!DOCTYPE html><html><head><title>Titel</title><script>var x = "<b>";</script></head>
<body><nav><a class="on" aria-current="page" href="/">Übersicht</a><a href="/a">Freigaben<span
 class="badge" data-chip>2</span></a></nav>
<section id="wiki" data-card="wiki"><details class="fold" open><summary><h3>Wiki</h3><span
 data-state>home · 1 weiteres</span></summary>
<div class="note ok" data-note="ok" role="status"><p>Gespeichert.</p></div>
<div class="row" data-sink="team"><div class="t">team<span data-chip>Hindsight</span><span
 data-chip>nur freigegebene · 2 offen</span></div><div class="d">Pfad <code>wikis/team</code>.
</div></div>
<form method="post" action="/settings/wiki"><fieldset>
  <input type="hidden" name="original_name" value="team">
  <input type="text" name="name" value="a &amp; b">
  <input type="password" name="token">
  <select name="mode"><option value="direct">direkt</option>
    <option value="pr" selected>als PR</option></select>
  <label><input type="checkbox" name="tags" value="ai" checked> ai</label>
  <label><input type="checkbox" name="tags" value="x" checked disabled> x</label>
  <label><input type="checkbox" name="tags" value="garden"> garden</label>
  <label><input type="checkbox" name="maintain" checked> Seitenpflege</label>
  <textarea name="body">
erste Zeile
  &lt;b&gt;zweite&lt;/b&gt;</textarea>
  <button type="submit">Speichern</button>
</fieldset></form>
<form method="post" action="/settings/remove"><fieldset disabled><input type="hidden" name="n"
 value="1"><button type="submit">Entfernen</button></fieldset></form>
<div class="note warn" data-note="warn"><p>Nicht <b>gespeichert</b>: x<br>y</p></div>
</details></section>
<pre id="out">
  a
b</pre>
<img src="x.png"><p>nach dem Bild</p>
</body></html>"""


@pytest.fixture
def page():
    return parse(PAGE)


def test_text_is_what_the_user_reads(page):
    # No head, no script; block elements and chips apart, inline elements run on.
    assert [a.text for a in page.all("nav a")] == ["Übersicht", "Freigaben 2"]
    assert page.one("[data-sink=team]").text == ("team Hindsight nur freigegebene · 2 offen "
                                                 "Pfad wikis/team.")
    assert page.one("[data-note=warn]").text == "Nicht gespeichert: x y"
    assert "Titel" not in page.text and "var x" not in page.text


def test_raw_text_keeps_the_text_as_it_stands(page):
    assert page.one("#out").raw_text == "  a\nb"
    assert page.one("textarea").raw_text == "erste Zeile\n  <b>zweite</b>"


def test_selectors(page):
    assert page.one("nav a[aria-current=page]")["href"] == "/"
    assert page.one('[data-card="wiki"] [data-state]').text == "home · 1 weiteres"
    assert page.one("[data-card=wiki] > details").tag == "details"
    assert page.all("section > summary") == []                 # not a child of the section
    assert [n.text for n in page.all("[data-chip]")] == ["2", "Hindsight",
                                                        "nur freigegebene · 2 offen"]
    assert page.one("[data-sink=team]").chips == ["Hindsight", "nur freigegebene · 2 offen"]
    assert len(page.all("input[type=checkbox][checked]")) == 3
    assert page.one("a[href^='/a']").text == "Freigaben 2"
    assert len(page.all("h3, [data-state]")) == 2
    assert page.one("button", text="Entfernen").closest("form")["action"] == "/settings/remove"
    assert page.one("#out").pos > page.one("[data-note=warn]").pos > page.first("form").pos
    with pytest.raises(AssertionError, match="2 elements match 'form'"):
        page.one("form")
    assert page.first("table") is None
    for unreadable in ("input[value=]", "span[lang|=de]", "a[href=x y]"):
        with pytest.raises(ValueError, match="cannot read"):
            page.all(unreadable)


def test_shortcuts(page):
    card = page.one("[data-card=wiki]")
    assert notes(card) == [("ok", "Gespeichert."), ("warn", "Nicht gespeichert: x y")]
    assert is_open(card.one("details"))
    assert fields(card.one('form[action="/settings/wiki"]')) == {
        "original_name": "team", "name": "a & b", "token": "", "mode": "pr",
        "tags": "ai", "maintain": "on", "body": "erste Zeile\n  <b>zweite</b>"}
    assert fields(card.one('form[action="/settings/remove"]')) == {}
    assert options(card.one("select")) == [("direct", "direkt", False), ("pr", "als PR", True)]
    assert disabled(page.one("button", text="Entfernen"))
    assert not disabled(page.one("button", text="Speichern"))
    assert disabled(page.one("input[value=x]"))
    ticked = parse('<input type="checkbox" name="a" value="" checked><input type="checkbox" '
                   'name="b" checked><input type="checkbox" name="c">')
    assert fields(ticked) == {"a": "", "b": "on"}                 # as a browser sends them
