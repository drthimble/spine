# Claude-Code Harness-Filter — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Der `claude-code`-Normalizer verwirft Inhalte, die unter der `user`-Rolle stehen, aber vom Harness stammen (Skill-Injections, Subagent-Reports, Compact-Summaries, Interrupt-Meldungen) — 76 % des user-seitigen Volumens.

**Architecture:** Eine neue reine Funktion `_kept_user_text(record, text) -> str | None` in `spine/normalizer/claude_code.py`, aufgerufen ausschließlich im `t == "user"`-Zweig von `_emit`. Sie prüft zwei Boolean-Felder des JSONL-Records (`isMeta`, `isCompactSummary`) und eine Präfix-Denylist auf dem Text. Gibt sie `None` zurück, emittiert `_emit` nichts; die bestehende `nearest_kept`-Mechanik verbindet Nachfolger automatisch mit dem nächsten erhaltenen Vorfahren. Vorbild ist `hermes._kept_text` (`spine/normalizer/hermes.py:42`).

**Tech Stack:** Python 3, pytest. Keine neuen Abhängigkeiten, keine Schemaänderung, kein CLI-Flag, kein Config-Feld.

**Spec:** [`docs/superpowers/specs/2026-09-17-claude-code-harness-filter-design.md`](../specs/2026-09-17-claude-code-harness-filter-design.md)

**Nicht Teil dieses Plans:** Der SSOT-Rebuild (Spec §5) ist ein Runbook, das der Operator auf dem Mini ausführt. Hier entsteht kein Code dafür.

---

## Dateiübersicht

| Datei | Verantwortung | Änderung |
|---|---|---|
| `spine/normalizer/claude_code.py` | Claude-Code-JSONL → `RawEvent`s | Konstante `_HARNESS_USER_PREFIXES`, Funktion `_kept_user_text`, ein Aufruf in `_emit` |
| `tests/test_normalizer_claude_code.py` | Tests des Normalizers | Neue Tests ans Dateiende |

Keine neuen Dateien. Keine Fixture-Dateien — alle neuen Tests bauen ihr JSONL inline, wie `test_thinking_only_assistant_emits_nothing_and_relinks` (`tests/test_normalizer_claude_code.py:243`).

## Orientierung für jemanden ohne Projektkontext

**Was der Normalizer tut.** `parse(path, text)` liest eine Claude-Code-Session-Datei (JSONL, ein JSON-Objekt pro Zeile) und liefert einen Iterator von `RawEvent`. Jeder Record hat ein `uuid` und ein `parentUuid`; daraus entsteht die Konversationskette. `RawEvent.key` ist der Handle des Events, `RawEvent.parent_key` der seines Vorgängers.

**Wie Verwerfen funktioniert — das ist der Kern.** `_emit(d)` gibt eine Liste von Tupeln zurück. Ist sie leer, wird für diesen Record nichts emittiert **und** `child_anchor[uuid]` nicht gesetzt (`spine/normalizer/claude_code.py:215`). Ein späterer Record, dessen `parentUuid` auf den verworfenen zeigt, läuft über `nearest_kept` die Elternkette hoch, bis er einen erhaltenen Vorfahren findet. Das Verwerfen reißt die Kette also nicht auf. Dieser Pfad existiert bereits und wird von `test_messy_relinks_assistant_across_dropped_system` getestet — du baust keine neue Mechanik, du hängst dich an eine vorhandene.

**Warum Boolean-Felder statt Textmuster.** `isMeta` markiert im JSONL alles, was Claude Code selbst unter der User-Rolle einspeist. Über den gesamten Korpus (56 Dokumente) gibt es dort genau drei Textformen — 145 Skill-Dateien, 5 „Continue from where you left off.", 2 Caveat-Meldungen — und **keinen** Operator-Text. Ein Textmuster wie `^Base directory for this skill:` würde dasselbe treffen, wäre aber an einen Benutzerpfad gebunden und damit für andere Nutzer des Normalizers unbrauchbar.

**Ein Test, der nicht fehlschlagen kann, ist schlechter als keiner.** In diesem Plan ist
das zweimal passiert und beide Male erst im Review aufgefallen: ein Whitespace-Test, der in
Wahrheit `_text_from_content` prüfte, und ein Denylist-Guard, der über dasselbe Tupel
iterierte, das er absichern sollte. Wenn du einen Test schreibst, der sofort grün ist, prüfe
ihn durch Mutation — entferne die Eigenschaft, die er belegen soll, und sieh nach, ob er
fällt. Tut er es nicht, taugt er nicht.

**Konventionen im Repo.** Code-Kommentare und Docstrings unter `spine/` und `tests/` sind **englisch** — ausnahmslos; die deutschen Dokumente unter `docs/` sind die Konvention für Prosa, nicht für Code. Tests laufen mit `python -m pytest -q` aus dem Repo-Root. Commit-Messages folgen Conventional Commits (`feat:`, `fix:`, `test:`, `docs:`). Kommentare im Code erklären das *Warum*, nicht das *Was* — sieh dir `spine/normalizer/hermes.py:12-23` als Maßstab an.

---

## Task 1: Denylist-Konstante und `_kept_user_text`

Diese Task legt die Funktion an und deckt die beiden strukturellen Felder ab. Die Denylist-Konstante wird hier schon vollständig definiert (sie ist Daten, kein Verhalten); ihr Verhalten testet Task 2.

**Files:**
- Modify: `spine/normalizer/claude_code.py` (neue Konstante + Funktion nach `_text_from_content`, Zeile 34)
- Test: `tests/test_normalizer_claude_code.py` (ans Dateiende)

- [x] **Step 1: Write the failing tests**

Ans Ende von `tests/test_normalizer_claude_code.py` anfügen:

```python
# --- Harness-Inhalte unter der user-Rolle (Spec 2026-09-17) -------------------

import json as _j


def _sid(n):
    return f"{n:08d}-0000-0000-0000-000000000000"


def _rec(sid, uuid, parent, content, type_="user", ts="2026-06-05T10:00:00.000Z", **extra):
    """Ein JSONL-Record. `content` ist str oder eine Liste von Content-Blöcken."""
    d = {"type": type_, "sessionId": sid, "uuid": uuid, "parentUuid": parent,
         "timestamp": ts, "message": {"role": type_, "content": content}}
    d.update(extra)
    return d


def _parse_recs(recs):
    return list(ClaudeCodeNormalizer().parse(None, "\n".join(_j.dumps(r) for r in recs)))


def test_ismeta_user_record_is_dropped_and_chain_relinks():
    # Skill-Injections und Harness-Meldungen tragen isMeta=true. 145 von 152 solchen
    # Bloecken im Korpus sind Skill-Dateien; keiner enthaelt Operator-Text.
    sid = _sid(1)
    recs = [
        _rec(sid, "u1", None, "Echte Frage"),
        _rec(sid, "m1", "u1", [{"type": "text", "text": "Base directory for this skill: /x\n\n# Brainstorming"}],
             isMeta=True),
        _rec(sid, "a1", "m1", "Antwort", type_="assistant"),
    ]
    evs = _parse_recs(recs)
    assert [e.meta["uuid"] for e in evs] == ["u1", "a1"]
    assert evs[1].parent_key == evs[0].key      # a1 haengt an u1, nicht ins Leere


def test_ismeta_continue_message_is_dropped():
    sid = _sid(2)
    recs = [
        _rec(sid, "u1", None, "Frage"),
        _rec(sid, "m1", "u1", [{"type": "text", "text": "Continue from where you left off."}],
             isMeta=True),
    ]
    evs = _parse_recs(recs)
    assert [e.meta["uuid"] for e in evs] == ["u1"]


def test_compact_summary_is_dropped():
    # Die Zusammenfassung fasst Inhalt zusammen, der als eigene Session bereits
    # im Korpus liegt; sie ist Assistenten-Text unter der User-Rolle.
    sid = _sid(3)
    recs = [
        _rec(sid, "c1", None, "This session is being continued from a previous conversation…",
             isCompactSummary=True),
        _rec(sid, "u1", "c1", "Weiter gehts"),
    ]
    evs = _parse_recs(recs)
    assert [e.meta["uuid"] for e in evs] == ["u1"]
    assert evs[0].parent_key is None            # u1 wird zur Wurzel


def test_ismeta_does_not_touch_assistant_records():
    # Handoff-Regel 3: Assistant-Bloecke bleiben unangetastet.
    sid = _sid(4)
    recs = [_rec(sid, "a1", None, "Antwort mit isMeta", type_="assistant", isMeta=True)]
    evs = _parse_recs(recs)
    assert len(evs) == 1
    assert evs[0].role == "assistant"
```

- [x] **Step 2: Run tests to verify they fail**

```bash
python -m pytest tests/test_normalizer_claude_code.py -q -k "ismeta or compact_summary"
```

Erwartet: 3 FAILED, 1 PASSED. Die drei Drop-Tests scheitern mit `AssertionError`, weil die verworfenen Records aktuell noch emittiert werden (z. B. `assert ['u1', 'm1', 'a1'] == ['u1', 'a1']`). `test_ismeta_does_not_touch_assistant_records` besteht bereits — er ist ein Regressionstest, der auch nach der Änderung grün bleiben muss.

- [x] **Step 3: Write the implementation**

In `spine/normalizer/claude_code.py` **nach** `_text_from_content` (endet Zeile 34) und **vor** `DEFAULT_ARTIFACT_EXTS` einfügen:

```python
# Claude Code speist unter der `user`-Rolle eigenes Scaffolding ein: Skill-Dateien beim
# Skill-Aufruf, Subagent-Reports, Kontext-Zusammenfassungen, Interrupt-Meldungen. Das ist
# System-Inhalt ohne eigene Rolle -> verworfen. Identisch zur Policy von Hermes/ChatGPT
# (sichtbare Konversation behalten, System/Tools droppen).
#
# Ueber den gemessenen Korpus (56 Dokumente, 2026-04..2026-09) sind das 76 % des
# user-seitigen Volumens. Zwei Boolean-Felder decken den groessten Teil ab; der Rest
# braucht eine Praefix-Denylist, weil er kein strukturelles Merkmal traegt.
#
# BEWUSST KEIN PFAD, KEIN BENUTZERNAME: der Filter muss fuer jeden Nutzer des Normalizers
# funktionieren. Dass alle Skill-Injections mit "Base directory for this skill: /Users/<x>/…"
# beginnen, ist ein Befund, keine Bedingung -- `isMeta` ist die Ursache, der Text nur ihr
# Symptom.
#
# `<system-reminder>` steht bewusst NICHT auf der Liste: solche Bloecke enthalten echte
# Operator-Nachrichten mit vorangestelltem Hinweis. Sie zu droppen wuerde Nutzertext
# loeschen. Ein Vorkommen im Korpus, 245 Bytes -- der Hinweis bleibt drin.
_HARNESS_USER_PREFIXES = (
    "<task-notification>",            # Subagent-Ergebnisberichte
    "[Request interrupted by user]",  # Harness-Meldung
    "<command-name>",                 # Slash-Command-Expansion
    "<local-command-stdout>",         # Ausgabe lokaler Kommandos
    "<local-command-stderr>",         # unbeobachtet, aber Geschwister-Tag von stdout
)


def _kept_user_text(d: dict, text: str) -> str | None:
    """Sichtbarer Operator-Text eines `user`-Records, oder None zum Verwerfen.
    Nur fuer `type == "user"` aufrufen -- Assistant- und Attachment-Records bleiben
    unangetastet."""
    if d.get("isMeta") or d.get("isCompactSummary"):
        return None
    text = text.strip()
    if not text:
        return None
    # praefix-verankert, nicht substring: zitiert der Nutzer einen Marker in seinem
    # eigenen Text, ueberlebt die Nachricht.
    if text.startswith(_HARNESS_USER_PREFIXES):
        return None
    return text
```

Dann `_emit` ändern. Aktuell (`spine/normalizer/claude_code.py:222-225`):

```python
        if t in ("user", "assistant"):
            text = _text_from_content(msg.get("content"))
            if text:
                out.append(("", t, text, {}))
```

Ersetzen durch:

```python
        if t in ("user", "assistant"):
            text = _text_from_content(msg.get("content"))
            if t == "user":
                text = _kept_user_text(d, text)     # Harness-Scaffolding raus
            if text:
                out.append(("", t, text, {}))
```

- [x] **Step 4: Run tests to verify they pass**

```bash
python -m pytest tests/test_normalizer_claude_code.py -q -k "ismeta or compact_summary"
```

Erwartet: 4 passed.

- [x] **Step 5: Run the full suite — nichts darf kaputtgehen**

```bash
python -m pytest -q
```

Erwartet: alle Tests grün. Gehen Tests kaputt, die nichts mit dieser Änderung zu tun haben, halte an und melde es, statt sie anzupassen.

- [x] **Step 6: Commit**

```bash
git add spine/normalizer/claude_code.py tests/test_normalizer_claude_code.py
git commit -m "feat(normalizer): drop isMeta/isCompactSummary user records in claude-code

Skill-Injections, Harness-Meldungen und Kontext-Zusammenfassungen stehen im
JSONL unter der user-Rolle und wurden als Operator-Aussagen gespeichert. Sie
tragen ein strukturelles Merkmal (isMeta/isCompactSummary) -- kein Textmuster
noetig, damit auch pfad- und nutzerunabhaengig.

Co-Authored-By: Claude Opus 5 <noreply@anthropic.com>"
```

---

## Task 2: Präfix-Denylist scharfschalten

Die Konstante existiert seit Task 1, `_kept_user_text` nutzt sie bereits. Diese Task belegt ihr Verhalten mit Tests — insbesondere die Präfix-Verankerung, die verhindert, dass zitierte Marker Operator-Nachrichten löschen.

**Files:**
- Test: `tests/test_normalizer_claude_code.py` (ans Dateiende)

- [x] **Step 1: Write the tests**

Ans Ende von `tests/test_normalizer_claude_code.py` anfügen:

```python
def test_task_notification_is_dropped_and_chain_relinks():
    # Groesste Einzelkategorie: 134 Bloecke, 964.753 Bytes im Korpus. Subagent-Reports,
    # vom Harness unter der user-Rolle eingespeist.
    sid = _sid(5)
    recs = [
        _rec(sid, "u1", None, "Starte die Agents"),
        _rec(sid, "n1", "u1",
             "<task-notification>\n<task-id>abc</task-id>\nAgent fertig.\n</task-notification>"),
        _rec(sid, "a1", "n1", "Zusammenfassung", type_="assistant"),
    ]
    evs = _parse_recs(recs)
    assert [e.meta["uuid"] for e in evs] == ["u1", "a1"]
    assert evs[1].parent_key == evs[0].key


def test_request_interrupted_is_dropped_without_ismeta():
    # Diese Meldung kommt als Content-Liste OHNE isMeta -- der Grund, warum die
    # Denylist zusaetzlich zu den Boolean-Feldern noetig ist.
    sid = _sid(6)
    recs = [
        _rec(sid, "u1", None, "Mach was"),
        _rec(sid, "i1", "u1", [{"type": "text", "text": "[Request interrupted by user]"}]),
        _rec(sid, "u2", "i1", "Doch anders"),
    ]
    evs = _parse_recs(recs)
    assert [e.meta["uuid"] for e in evs] == ["u1", "u2"]
    assert evs[1].parent_key == evs[0].key


def test_command_name_and_local_command_stdout_are_dropped():
    sid = _sid(7)
    recs = [
        _rec(sid, "c1", None, "<command-name>/clear</command-name>"),
        _rec(sid, "o1", "c1", "<local-command-stdout>ok</local-command-stdout>"),
        _rec(sid, "u1", "o1", "Weiter"),
    ]
    evs = _parse_recs(recs)
    assert [e.meta["uuid"] for e in evs] == ["u1"]
    assert evs[0].parent_key is None


def test_quoted_marker_mid_text_survives():
    # Praefix-Verankerung statt Substring: der Operator darf ueber diese Marker reden.
    sid = _sid(8)
    body = ("Mir ist aufgefallen, dass '[Request interrupted by user]' im Korpus "
            "als meine Aussage steht. Bitte filtern.")
    evs = _parse_recs([_rec(sid, "u1", None, body)])
    assert len(evs) == 1
    assert evs[0].content == body          # wortgleich, nichts abgeschnitten


def test_kept_user_text_strips_before_prefix_check():
    # Directly against the function, not through parse(): _text_from_content already
    # strips, so a parse()-level test would not exercise _kept_user_text at all -- it
    # would stay green even if the strip inside _kept_user_text were deleted. The
    # function's contract is that it tolerates unstripped input (that is how
    # hermes._kept_text is called too).
    from spine.normalizer.claude_code import _kept_user_text
    assert _kept_user_text({}, "\n\n  <task-notification>x</task-notification>") is None
    assert _kept_user_text({}, "   \n  ") is None
    assert _kept_user_text({}, "  Echte Frage  ") == "Echte Frage"

def test_denylist_entries_contain_no_paths():
    # Spec §3.2.1: der Filter muss fuer jeden Nutzer des Normalizers funktionieren.
    # Kein Eintrag darf einen Pfadtrenner oder eine Home-Verzeichnis-Markierung
    # enthalten. Dass alle Skill-Injections mit
    # "Base directory for this skill: /Users/<name>/…" beginnen, ist ein Befund des
    # Census -- KEINE Filterbedingung.
    from spine.normalizer.claude_code import _HARNESS_USER_PREFIXES
    assert _HARNESS_USER_PREFIXES          # sonst prueft die Schleife nichts
    for prefix in _HARNESS_USER_PREFIXES:
        assert "/" not in prefix, f"pfadabhaengiger Eintrag: {prefix!r}"
        assert "~" not in prefix, f"pfadabhaengiger Eintrag: {prefix!r}"


def test_denylist_membership_is_pinned():
    # Die benannten Tests oben belegen, WARUM jeder Marker auf der Liste steht -- aber
    # jeder belegt nur seinen eigenen; keiner bemerkt einen hinzugefuegten oder
    # entfernten Eintrag. Eine Schleife ueber das Tupel schliesst das NICHT: der Filter
    # verwirft, was das Tupel listet, also ist so ein Test fuer jede Belegung wahr
    # (genau dieser Fehler stand hier zuerst). Nur ein explizites Literal pinnt die
    # Mitgliedschaft -- es faellt bei Hinzufuegen, Entfernen und Umsortieren.
    #
    # Die Kosten sind gewollt: jede Aenderung der Denylist kostet jetzt auch eine
    # Aenderung hier. Fuer eine Liste, die dem Operator zugeschriebene Daten loescht,
    # ist eine bewusste Zwei-Datei-Aenderung das Feature. Insbesondere haelt dieser Test
    # `<system-reminder>` von der Liste fern -- solche Bloecke tragen Operator-Text (§3.3).
    from spine.normalizer.claude_code import _HARNESS_USER_PREFIXES
    assert _HARNESS_USER_PREFIXES == (
        "<task-notification>",
        "[Request interrupted by user]",
        "<command-name>",
        "<local-command-stdout>",
        "<local-command-stderr>",
    )
```



- [x] **Step 2: Run the tests**

```bash
python -m pytest tests/test_normalizer_claude_code.py -q -k "task_notification or interrupted or command_name or quoted_marker or strips_before_prefix or denylist"
```

> **Hinweis (nachträglich):** umgesetzt wurden diese Tests mit **englischen** Kommentaren und Fixture-Strings — `spine/` und `tests/` sind ausnahmslos englisch (siehe Konventionen oben). Der deutsche Code oben ist der ursprüngliche Planstand.

Erwartet: 7 passed. Sie sind ab Task 1 grün, weil `_kept_user_text` die Denylist bereits auswertet — das ist Absicht: sie belegen das Verhalten der Konstante, die dort nur als Daten angelegt wurde.

Schlägt `test_quoted_marker_mid_text_survives` fehl, ist irgendwo `in` statt `startswith` benutzt worden. Das ist der gefährlichste denkbare Fehler in dieser Änderung — er löscht Operator-Text. Anhalten und korrigieren, nicht den Test anpassen.

- [x] **Step 3: Commit**

```bash
git add tests/test_normalizer_claude_code.py
git commit -m "test(normalizer): Praefix-Denylist fuer claude-code Harness-Marker

Deckt task-notification, Interrupt-Meldung, Slash-Command-Expansion und
lokale Kommandoausgabe ab -- plus zwei Guards: ein vom Operator ZITIERTER Marker
loescht die Nachricht nicht (startswith, nicht substring), und kein Eintrag der
Denylist enthaelt einen Pfad oder Benutzernamen (Portabilitaet).

Co-Authored-By: Claude Opus 5 <noreply@anthropic.com>"
```

---

## Task 3: Negative Guards — was überleben muss

Die bisherigen Tasks belegen, was verschwindet. Diese Task belegt, was **nicht** verschwinden darf. Das sind die Tests, die eine spätere, gut gemeinte Erweiterung der Denylist stoppen.

**Files:**
- Test: `tests/test_normalizer_claude_code.py` (ans Dateiende)

- [x] **Step 1: Write the tests**

Ans Ende von `tests/test_normalizer_claude_code.py` anfügen:

```python
def test_system_reminder_block_survives_whole():
    # REGRESSIONSTEST gegen die Versuchung, <system-reminder> auf die Denylist zu
    # setzen. Solche Bloecke enthalten echte Operator-Nachrichten mit vorangestelltem
    # Hinweis; sie zu droppen wuerde Nutzertext loeschen. Ein Vorkommen im gesamten
    # Korpus, 245 Bytes -- der Hinweis bleibt drin, das ist die guenstigere Seite
    # des Fehlers. Siehe Spec 2026-09-17 §3.3.
    sid = _sid(10)
    body = ('<system-reminder>\nYou are operating in a git worktree.\n'
            'Worktree path: /tmp/wt\n</system-reminder>\n\n'
            'Wir haben eine Verschmutzung meiner Daten gefunden.')
    evs = _parse_recs([_rec(sid, "u1", None, body)])
    assert len(evs) == 1
    assert evs[0].role == "user"
    assert evs[0].content == body          # ungeschnitten, inklusive Reminder


def test_assistant_record_with_harness_markers_is_untouched():
    # Handoff-Regel 3: nichts in der Untersuchung belastet Assistant-Bloecke.
    # Ein Assistent, der ueber einen Marker SCHREIBT, muss erhalten bleiben.
    sid = _sid(11)
    body = "<task-notification> ist der Marker, den wir filtern."
    evs = _parse_recs([_rec(sid, "a1", None, body, type_="assistant")])
    assert len(evs) == 1
    assert evs[0].role == "assistant"
    assert evs[0].content == body


def test_attachment_record_still_emitted():
    # Operator-Entscheidung (Handoff §6): Attachments bleiben. Sie kommen als
    # eigener record type und duerfen vom user-Filter nicht beruehrt werden --
    # insbesondere traegt ein Attachment-Record kein isMeta, aber der Filter darf
    # fuer ihn gar nicht erst laufen.
    sid = _sid(12)
    recs = [
        _rec(sid, "u1", None, '@"/tmp/handoff.md"'),
        {"type": "attachment", "sessionId": sid, "uuid": "at1", "parentUuid": "u1",
         "timestamp": "2026-06-05T10:00:01.000Z",
         "attachment": {"type": "file", "filename": "handoff.md",
                        "content": {"file": {"filePath": "/tmp/handoff.md",
                                             "content": "# Handoff\nInhalt."}}}},
    ]
    evs = _parse_recs(recs)
    assert [e.meta["uuid"] for e in evs] == ["u1", "at1"]
    assert evs[0].content == '@"/tmp/handoff.md"'      # die Referenzzeile ist Operator-Text
    assert evs[1].meta["attachment"] is True
    assert evs[1].content == "# Handoff\nInhalt."


def test_empty_user_text_after_filter_does_not_break_chain():
    # Ein user-Record ohne sichtbaren Text (z. B. reiner tool_result) wurde schon
    # immer verworfen; der Filter darf daran nichts aendern.
    sid = _sid(13)
    recs = [
        _rec(sid, "u1", None, "Frage"),
        _rec(sid, "t1", "u1", [{"type": "tool_result", "content": "egal"}]),
        _rec(sid, "u2", "t1", "Zweite Frage"),
    ]
    evs = _parse_recs(recs)
    assert [e.meta["uuid"] for e in evs] == ["u1", "u2"]
    assert evs[1].parent_key == evs[0].key
```

- [x] **Step 2: Run the tests**

```bash
python -m pytest tests/test_normalizer_claude_code.py -q -k "system_reminder or assistant_record_with_harness or attachment_record_still or empty_user_text"
```

Erwartet: 4 passed.

- [x] **Step 3: Run the full suite**

```bash
python -m pytest -q
```

Erwartet: alle grün.

- [x] **Step 4: Commit**

```bash
git add tests/test_normalizer_claude_code.py
git commit -m "test(normalizer): Guards fuer Inhalte, die den Harness-Filter ueberleben muessen

system-reminder-Bloecke (enthalten Operator-Text), Assistant-Bloecke mit
denselben Markern, Attachments und leere user-Records. Diese Tests sollen
eine spaeter gut gemeinte Erweiterung der Denylist stoppen.

Co-Authored-By: Claude Opus 5 <noreply@anthropic.com>"
```

---


---

## Stand (alle Tasks erledigt)

Umgesetzt und je zweifach reviewt (Spec-Compliance + Code-Quality), Suite bei 344 Tests. Der Planwortlaut unten ist der ursprüngliche Entwurf; wo Reviews ihn korrigiert haben, gilt der Code.
Abweichungen gegenüber dem Planwortlaut oben, jeweils aus einem Review:

- **Kommentare und Fixtures sind englisch**, nicht deutsch wie oben notiert — `spine/` und
  `tests/` sind ausnahmslos englisch; nur `docs/` ist deutsch.
- **Drei Tests konnten nicht fehlschlagen** und wurden ersetzt: der Whitespace-Test prüfte
  in Wahrheit `_text_from_content`; der Denylist-Guard iterierte über dasselbe Tupel, das er
  absichern sollte; der Attachment-Guard trug ein Fixture, an dem der Filter ein No-Op ist.
  Alle drei wurden per Mutation gefunden, keiner durch Lesen.
- **Neu hinzugekommen:** `test_denylist_membership_is_pinned` (Literal-Assertion gegen das
  Tupel), `test_falsy_ismeta_keeps_the_record`,
  `test_compact_summary_flag_does_not_touch_assistant_records`,
  `test_all_harness_document_yields_no_events`.

Alle vier Tasks erledigt; Verifikation gegen den echten Korpus in `9e11885`.

**Nachtrag nach dem Merge.** Beim Ausführen von Runbook-Schritt 9 gegen die echte SSOT-Kopie
fiel auf, dass `[Request interrupted by user for tool use]` (10 Blöcke, 420 B) den Filter
überlebte: die Denylist-Einträge trugen ihr schließendes `]` bzw. `>`, die Variante hat davor
noch Text. Behoben, indem die Einträge nur noch das Öffnungs-Token matchen. Die Zahlen in
Task 4 unten sind der damals gemessene Stand; aktuell gilt **1398 → 1064 Events** und
**3.060.605 → 733.289 Bytes**. Alles andere unverändert.

## Task 4: Verifikation gegen den echten Korpus

Unit-Tests belegen das Verhalten an konstruierten Records. Diese Task belegt, dass der Filter auf den 936 echten Dateien unter `knowledge/claude-code` genau das tut, was die Spec vorhersagt. Das ist keine Test-Datei, sondern eine einmalige Prüfung vor der Freigabe — Ergebnis in die Commit-Message, kein Code ins Repo.

**Files:**
- Keine. Das Skript läuft aus dem Scratchpad.

- [x] **Step 1: Baseline festhalten (vor der Änderung nicht mehr möglich — Werte aus der Spec)**

Vor der Änderung emittierte der Normalizer über den Korpus:

```
Dokumente: 56
  assistant                3890
  user                     1398
  assistant(artifact)       140
  user(attachment)           21
user-Bytes (ohne attachment): 3060605
```

- [x] **Step 2: Nach der Änderung messen**

> **Wichtig — dieser Schritt liest bewusst außerhalb des Worktrees.** `knowledge/*` ist
> gitignored (`.gitignore:9`), der Korpus liegt also **nicht** im Worktree, sondern im
> Hauptcheckout unter
> `/Users/me/PycharmProjects/knowledge-pipeline/knowledge/claude-code`.
> Das ist eine Datenquelle, kein Code. **Starte `python3` trotzdem aus dem Worktree-Root**,
> damit `import spine` den geänderten Code lädt und nicht den des Hauptcheckouts — genau das
> ist die Verwechslung, die diesen Schritt wertlos machen würde.

```bash
python3 - <<'PY'
import glob, os, collections
from pathlib import Path
from spine.normalizer.claude_code import ClaudeCodeNormalizer
ROOT = "/Users/me/PycharmProjects/knowledge-pipeline/knowledge/claude-code"
files = [f for f in glob.glob(ROOT + "/**/*.jsonl", recursive=True)
         if "subagents" not in f.split(os.sep) and not os.path.basename(f).startswith("agent-")]
n = collections.Counter(); docs = set(); by_doc = collections.Counter(); ub = 0
nz = ClaudeCodeNormalizer()
for f in files:
    p = Path(f); t = p.read_text(encoding="utf-8", errors="replace")
    if not nz.detect(p, t):
        continue
    for e in nz.parse(p, t):
        docs.add(e.document_id)
        if e.role == "user" and not e.meta.get("attachment"):
            n["user"] += 1; ub += len(e.content); by_doc[e.document_id] += 1
        elif e.role == "user":
            n["user(attachment)"] += 1
        elif e.meta.get("artifact"):
            n["assistant(artifact)"] += 1
        else:
            n[e.role or "None"] += 1
print("Dokumente:", len(docs))
for k, v in sorted(n.items()):
    print(f"  {k:24} {v}")
print("user-Bytes (ohne attachment):", ub)
print("Dokumente ohne jedes user-Event:", len(docs) - len([d for d in docs if by_doc[d]]))
PY
```

Erwartet, exakt:

```
Dokumente: 56
  assistant                3890
  assistant(artifact)       140
  user                     1074
  user(attachment)           21
user-Bytes (ohne attachment): 733709
Dokumente ohne jedes user-Event: 0
```

Prüfe drei Dinge:

1. **`user` = 1074** (vorher 1398 → 324 Records verworfen) und **733.709 Bytes** (vorher 3.060.605 → 24,0 % übrig). Weicht eine der Zahlen ab, stimmt die Filterlogik nicht mit der Messung überein, auf der die Spec beruht.
2. **`assistant`, `assistant(artifact)`, `user(attachment)` und `Dokumente` sind unverändert.** Ändert sich hier etwas, greift der Filter über den `user`-Zweig hinaus — das wäre ein Fehler in der `_emit`-Änderung.
3. **Kein Dokument verliert alle User-Events.** Sonst würde es beim Ingest als `no events parsed` abgewiesen.

- [x] **Step 2b: `<system-reminder>` mitzählen (Drift-Kontrolle)**

Zähle im selben Korpus, wie viele User-Blöcke einen `<system-reminder>` enthalten. Ein
kurzes Skript genügt: über dieselbe Dateiliste wie in Step 2 iterieren, für jeden
`type == "user"`-Record den sichtbaren Text bilden und `"<system-reminder>" in text`
prüfen; ausgeben, wie viele Blöcke und wie viele Vorkommen es sind.

Erwartet zum Zeitpunkt des Entwurfs: **1 Vorkommen in 1 Block**.

Diese Blöcke **überleben den Filter** und sollen das auch — sie enthalten Operator-Text
(Spec §3.3). Der Zweck der Zählung ist Drift-Kontrolle: neuere Claude-Code-Versionen
erzeugen mehr davon (im laufenden `~/.claude/projects` sind es 7 bei nur 16 Dateien).
Liegt die Zahl hier deutlich höher als 1, **nicht** die Denylist erweitern — das würde
Operator-Text löschen —, sondern melden. Die Antwort wäre ein eigener Entwurf zum
In-Block-Schnitt.

- [x] **Step 3: Bei Abweichung anhalten**

Stimmen die Zahlen nicht, ändere **nicht** die Erwartung. Melde die tatsächlichen Zahlen und die Differenz; die Spec beruht auf den obigen Werten, und eine Abweichung heißt, dass entweder der Filter oder die Messung falsch ist.

- [x] **Step 4: Ergebnis committen**

Nur wenn Schritt 2 exakt stimmt:

```bash
git commit --allow-empty -m "chore: Harness-Filter gegen den echten Korpus verifiziert

56 Dokumente, 936 Dateien unter knowledge/claude-code:
  user-Events   1398 -> 1074  (324 verworfen)
  user-Bytes    3.060.605 -> 733.709  (24,0 % uebrig)
  assistant (3890), Artefakte (140), Attachments (21), Dokumente (56): unveraendert
  kein Dokument ohne User-Events

Deckt sich exakt mit der Messung in der Spec.

Co-Authored-By: Claude Opus 5 <noreply@anthropic.com>"
```

---

## Abschluss

- [x] **Vollständige Suite ein letztes Mal**

```bash
python -m pytest -q
```

Erwartet: alle grün.

- [x] **Diff gegenlesen**

```bash
git diff main -- spine/
```

Erwartet: genau drei Änderungen in `spine/normalizer/claude_code.py` (+45 Zeilen, nur Ergänzungen) — die Konstante `_HARNESS_USER_PREFIXES`, die Funktion `_kept_user_text`, und die zwei zusätzlichen Zeilen in `_emit`. Keine andere Datei unter `spine/`. Steht dort mehr, ist Scope entglitten.

- [x] **Dem Operator melden**

Der SSOT-Rebuild (Spec §5) ist nicht Teil dieses Plans. Nach dem Merge braucht der Operator:

- die Vorbedingung aus Spec §5.3: `sqlite3 knowledge/spine.db "SELECT COUNT(DISTINCT document_id) FROM events WHERE source='claude-code'"` — erwartet höchstens 56;
- danach die Schritte aus Spec §5.4.
