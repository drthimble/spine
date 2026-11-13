# V2 M3a: Themenseiten in der eigenen Wiki – Implementierungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Der Wiki-Sink schreibt zu jedem beförderten Thema eine Seite: eine Zusammenfassung der
Zusammenfassungen, die das LLM aus den Chat-Dateien fortschreibt und bei Bedarf neu erzeugt. Zu
große Seiten teilt das LLM selbst in Unterseiten auf, die Tiefe ist offen. Dazu kommen ein
Relabel-Befehl, das Löschen in der Wiki und ein Repo, das der knowledge-proxy für Agenten lesen
kann.

**Architecture:** Die LLM-Inhalte einer Seite liegen als JSON neben ihr
(`_meta/pages/<thema>.json`); die Markdown-Seite `pages/<thema>.md` rendert der Code bei jedem Lauf
daraus und aus dem Themenmodell. `pagefile.py` ist das Format (JSON, Rendern, Prüfen), `plan.py`
entscheidet je Seite rein funktional, was zu tun ist, `synth.py` spricht mit dem LLM, und
`pages.py` führt das im `finish` des Wiki-Sinks aus. Fortschreiben, Neuerzeugen und Backfill sind
ein Verfahren: Chats in Datumsreihenfolge in Stapeln nach Token-Budget auf eine Seite falten,
beim Neuerzeugen ab einer leeren Seite.

**Tech Stack:** Python ≥ 3.11, nur Standardbibliothek (`json`, `tomllib`, `string.Template`,
`subprocess`, `os.replace`), git über die Kommandozeile, das LLM über `spine.enrich.llm.ChatClient`,
pytest.

**Spec:** `docs/superpowers/specs/2026-11-10-v2-wiki-team-app-design.md` (M3 in §5.9; Ablauf §5.5;
Themen §5.5.1; Seiten §5.5.2; Layout §5.5.3; Löschen §5.7). Die Entscheidungen unten sind dort mit
diesem Plan nachgetragen. Forgejo, Schreibmodi und die Schalter `approval`/`maintain_pages` stehen
im Schwesterplan `2026-11-12-v2-m3b-forgejo.md`.

**Arbeitszweig:** der Session-Zweig `claude/goofy-mclean-1c3b13` (wie in M1 und M2: den Worktree
verwaltet die App), abgezweigt von `v2/develop` = db1f437. Zurück nach `v2/develop` erst nach dem
Abschluss-Review und mit OK des Nutzers.

## Entscheidungen des Nutzers (2026-11-12)

- **Eine Seite ist eine Zusammenfassung der Zusammenfassungen.** Chats und ihre Zusammenfassungen
  überschneiden sich so stark, dass man nicht jede einzeln lesen soll. Kern der Seite ist Fließtext
  in Abschnitten nach Gesichtspunkten, die das LLM je Thema wählt.
- **Oben steht ein Überblick**, dessen Länge sich nach dem Thema richtet. Darunter folgen „Hängt
  zusammen mit“ und ein Inhaltsverzeichnis. Der Nutzer will in den ersten Sekunden sehen, was das
  Thema ist, womit es zusammenhängt und was die Seite enthält.
- **Elternseiten verweisen nur.** Je Unterseite stehen ein Satz und der Link, nicht deren Inhalt.
  Ihr eigener Text kommt aus ihren eigenen Chats und denen der Unterthemen ohne eigene Seite.
- **Die KI teilt zu große Seiten selbst auf, automatisch, und die Tiefe ist offen.** Verworfen:
  Aufteilen von Hand in `topics.toml` und ein Vorschlag in `review.md`, den der Nutzer bestätigt.
  `topics.toml` bleibt die Datei des Nutzers und gewinnt immer. Die KI schreibt die Labels in den
  Chat-Dateien um.
- **Der Relabel-Befehl gehört in M3** (Wunsch aus M2).
- **Lesen über den knowledge-proxy heißt: Agenten lesen die Wiki.** spine selbst liest nie über den
  Proxy. M3 macht das Repo dafür tauglich (`wiki-schema.toml`, `SCHEMA.md`, Konventionen) und prüft
  es mit `kp validate`.
- **Schnitt:** M3a (dieser Plan) baut die Seiten; M3b baut Forgejo und die Schalter. Mehrere Wikis
  nebeneinander bekommen danach einen eigenen Meilenstein. Eigene Wiki und Team-Wiki sind derselbe
  Sink mit anderen Schaltern. Ein Autor-Ordner für Team-Wikis entfällt, und zum Trennen nach Themen
  reichen die Bereiche (`tags`).
- **Tor mit echten Daten:** `~/m1-gate` (SSOT-Kopie `m2b.db`, die Test-Wiki `wiki2` mit den drei
  Korrekturen, das gehostete LLM), so realistisch wie möglich.

## Weitere Festlegungen (von Claude; beim Lesen prüfen)

- **Ein Verfahren für alles.** Das LLM bekommt die aktuelle Seite als JSON (leer bei einer neuen)
  und die nächsten Chat-Dateien in Datumsreihenfolge, so viele, wie in `page_batch_tokens` passen.
  Es gibt die ganze neue Seite als JSON zurück.
  - Fortschreiben: die neuen Chats auf die bestehende Seite.
  - Neuerzeugen: dasselbe ab leerer Seite über alle Quellen.
  - Backfill: der erste Lauf, der jede Seite neu erzeugt.
  - Verworfen: ein Aufruf je Chat und Seite (für die 350 Test-Chats etwa dreimal so teuer) und
    ein eigener Neuerzeugen-Pfad mit allen Quellen in einem Aufruf (bei `ai/hermes-agent` über
    100K Tokens Eingabe).
- **Die LLM-Inhalte einer Seite liegen als JSON neben ihr**, in `_meta/pages/<thema>.json`. Dort
  stehen auch ihre Quellen mit dem Fingerprint je Chat. Daran erkennt der Plan, was eingeflossen ist
  (Spec §5.5: „steht in deren Quellen“). Die Markdown-Seite rendert der Code bei jedem Lauf neu,
  sodass die mechanischen Teile immer stimmen: Verbindungen, Unterseiten, Inhaltsverzeichnis,
  Quellen. Verworfen wurden zwei Alternativen:
  - nur Markdown, mit den Fingerprints als HTML-Kommentar und dem Zurücklesen der Seite: Das ist
    brüchig, und die mechanischen Teile veralten zwischen zwei LLM-Läufen;
  - das JSON als Kommentar in der Seite: Es landet in der Suche des Proxys.
- **Wann eine Seite neu erzeugt wird:** wenn ihre Quellen nicht mehr passen. Die Fälle sind:
  - eine Quelle ist weg (gelöscht, umbenannt, aufgeteilt, relabelt);
  - eine Quelle hat sich geändert (Fingerprint);
  - ein neuer Chat liegt vor der jüngsten Quelle;
  - der Befehl `spine wiki regen`;
  - das JSON ist unlesbar.

  Das umfasst die vier Fälle der Spec und dazu Änderungen am Mapping (§5.5.1).
- **Gleichstand im Datum** entscheidet `chat_id`, nicht der SSOT-Offset. Die Wiki kennt keine
  Offsets; `chat_id` ist ebenso deterministisch.
- **Bearbeitete Zusammenfassungen** fließen ein, sobald die Seite neu erzeugt wird; sofort mit
  `spine wiki regen <thema>` (wie in der Spec).
- **Quellen zitiert das LLM als Marke `[2026/hermes-c80d2500]`**, also mit dem Pfad der Chat-Datei
  ohne `chats/` und `.md`. Der Code macht daraus Links. Eine Marke, die auf keine Quelle der Seite
  zeigt, macht die Antwort ungültig, und es folgt eine Reparatur-Runde.
- **Aufbau der Seite** aus einer Vorlage mit deutschen Überschriften (`templates/page.md`, eigene
  über `page_template`). Die festen Abschnitte stehen immer da; ohne Inhalt zeigen sie `—`. Der
  Verlauf steht mit dem neuesten Eintrag zuerst.
- **„Hängt zusammen mit“** zeigt, in dieser Reihenfolge:
  - das Elternthema;
  - die `see_also`-Einträge aus `topics.toml` (Datei im Repo oder Thema mit Seite);
  - bis zu `related_limit` Themen mit Seite, die mindestens `related_min_shared` Chats teilen.
    Ausgenommen sind dabei Vorfahren und Nachkommen.
- **Aufteilen:**
  - Auslöser: Der LLM-Inhalt einer Seite ist größer als `split_tokens`.
  - Ein Aufruf bildet Gruppen aus den Chats der Seite.
  - Gruppen, die nach den Promotion-Regeln keine Seite bekämen, verwirft der Code.
  - In den übrigen Chats ersetzt er die Labels, die den Chat auf diese Seite bringen, durch
    `<thema>/<slug>`.
  - Höchstens eine Runde je Lauf. Ein neuer Versuch folgt erst, wenn die Seite um `promote_chats`
    Quellen gewachsen ist.
  - Das hebt den Grundsatz „Roh-Labels werden nie verändert“ (§5.5.1) auf, ebenso der
    Relabel-Befehl. Die Originale bleiben in der SSOT als Zwischenspeicher der Anreicherung.
- **Offene Tiefe:** Themenpfade dürfen in Chat-Dateien, `topics.toml` und `mapping.toml` beliebig
  tief sein. Die Anreicherung darf mehr als drei Segmente nur für ein Label aus dem Vokabular
  liefern; erfundene tiefe Pfade waren in M1 der häufigste Fehler. Die Prüfung wird damit nur
  lockerer, `ENRICH_VERSION` bleibt 3.
- **Relabel** ersetzt nur die `topics`-Zeile im Front Matter, und nur dort, wo die gespeicherte
  Anreicherung zum Fingerprint der Datei passt. Danach folgt ein Wiki-Lauf.
- **Index und Jahreslisten:** `README.md` zeigt je Bereich einen Baum der Seiten mit Titel und
  Beschreibung; die Chats je Thema stehen jetzt auf den Seiten. `chats/<jahr>/README.md` listet
  alle Chats eines Jahres. So ist jede Datei von einem `README.md` aus verlinkt (Regel `INDEX` des
  Proxys).
- **`SCHEMA.md` und `wiki-schema.toml`** schreibt spine bei jedem Lauf, wörtlich aus zwei
  mitgelieferten Dateien. `_meta/**`, `SCHEMA.md` und `notes/**` stehen unter `ignore`. Die
  Pflichtabschnitte prüft spine selbst (`validate_page`), nicht der Proxy. So besteht auch eine
  eigene Seite unter `pages/` dessen Prüfung, wenn sie Front Matter mit `type` und `title` hat.
  Eigene Seiten gehören trotzdem am besten nach `notes/`.
- **Eine Seite, deren LLM-Aufruf scheitert, bleibt, wie sie war.** Der Lauf meldet
  `PAGE FAILED <thema>: <grund>`, endet mit rc 2, und der nächste Lauf versucht es erneut. Die
  anderen Seiten laufen weiter.
- **Namenskollision:** Ist `<source>-<8 Zeichen>.md` von einem anderen Chat belegt, kommen
  12 Zeichen, dann die ganze ID. `upsert` sucht unter allen drei Namen.
- **Löschen in der Wiki:** `delete()` entfernt die Chat-Datei und committet. Seiten mit der
  gelöschten Quelle erzeugt der nächste Lauf neu (Spec §5.7).
- **Eigene Seiten sind keine Ziele für Chats.** Ein Chat fließt am nächsten Vorfahren mit eigener
  Seite vorbei in die nächste *generierte* Seite. Index und Elternseiten verlinken eigene Seiten
  trotzdem.
- **Verlinkt wird nur, was es nach dem Lauf gibt:** Seiten, deren `.md` existiert oder in diesem
  Lauf gerendert wird, und vorhandene Dateien. Alles andere erscheint als Text ohne Link. So hat
  auch der erste Lauf keine toten Links.
- **Aufteilungen überleben Relabel und wachsende Chats.** Schreibt spine die Labels einer
  Chat-Datei aus der Anreicherung neu, behält es ein Label der Datei, dessen Thema unter dem Thema
  eines neuen Labels liegt.
- **Fortschritt bleibt bei einem Abbruch:** Nach jedem Stapel wird das JSON der Seite mit den
  bisher gefalteten Quellen geschrieben. Ein Lauf, der mitten im Neuerzeugen abbricht, setzt beim
  nächsten Mal als einfaches Fortschreiben fort.
- **Handänderungen an generierten Seiten** gehen beim nächsten Lauf verloren, weil die Seite jedes
  Mal neu gerendert wird. `SCHEMA.md` und `docs/wiki.md` sagen das.

## Nicht in M3a

- Push, Pull, Pull Requests, Token, Bearbeiten-Links, `mode`, `approval = "manual"` und
  `maintain_pages` für die Wiki (M3b).
- Mehrere Wiki-Sinks, die Heimat der Zusammenfassungen, das gemeinsame Vokabular (eigener
  Meilenstein nach M3b).
- Neuerzeugung als Prüfung und Verdichtung des Verlaufs (M4). `sources_since_regen` wird schon
  gezählt.
- Hindsight mit `content = "summary"`.

## Global Constraints

- Der Kern bleibt ohne Zusatzpakete: kein YAML-, TOML-Schreib-, git- oder HTTP-Paket.
- `events` bleibt unverändert, und es gibt keine neue Tabelle. Die Wiki hat keine eigene
  Datenbank; ihr ganzer Zustand liegt im Repo (§5.5).
- `topics.toml` schreibt nur der Nutzer; es gewinnt immer.
- Prompts, Vorlagen und Schwellen sind Dateien oder Konfiguration am `[[sink]]`, kein Code.
  Mechanik bleibt im Code: Aufbau der Nachrichten, die Reparatur-Runde, das Antwort-Schema.
- Keine Migrations-Shims und keine Migrationshinweise im Repo.
- Laut scheitern: Eine ungültige Konfiguration, Vorlage oder Prompt-Datei, ein ungültiges
  `topics.toml` und ein falscher Repo-Pfad ergeben eine klare Meldung und rc 2, nie einen
  Traceback und nie einen Commit an falscher Stelle.
- Struktur ist immer Englisch (JSON-Schlüssel, Front Matter, Dateinamen, Slugs, `review.md`,
  Index, CLI). Der Fließtext der Seiten steht in `[enrich] language`, die Überschriften kommen aus
  der Vorlage.
- Abgeleitete Dateien tragen kein heutiges Datum, außer `regenerated` einer Seite, die ohnehin neu
  geschrieben wird. Ein Lauf ohne Änderung erzeugt keinen Commit und keinen LLM-Aufruf.
- Jede Datei, die spine schreibt, wird atomar geschrieben (temporäre Datei im selben Ordner, dann
  `os.replace`), und nur, wenn sich ihr Inhalt ändert.
- `spine/wiki` importiert aus `spine.enrich` nur Untermodule (`spine.enrich.llm`,
  `spine.enrich.schema`, `spine.enrich.store`, `spine.enrich.vocabulary`), nie
  `from spine.enrich import …`. `spine.sink` importiert `spine.sink.wiki` nicht.
- Code-Kommentare und die englischen Docs (`README.md`, `docs/*.md`, `spine.toml.example`) auf
  Englisch; jede Aufgabe aktualisiert die Docs, die sie betrifft.
- V2 läuft nur auf dem Laptop gegen SSOT-Kopien und Test-Repos (§5.10).

## Review Focus

1. **Eine Zusammenfassung wurde von Hand bearbeitet**, dann läuft `spine sync` ohne Chat-Änderung.
   Erwartung: Chat-Datei und Seite bleiben unverändert, es gibt keinen LLM-Aufruf und keinen
   Commit. Nach `spine wiki regen <thema>` steht die Korrektur auf der Seite und übersteht den
   nächsten Lauf. → Test in Task 8 (das Tor von M3).
2. **Das LLM zitiert eine Quelle, die die Seite nicht hat**, oder liefert zweimal ungültiges
   JSON. Erwartung: Seite und JSON bleiben unverändert, `PAGE FAILED`, rc 2. Die anderen Seiten
   werden geschrieben, und der nächste Lauf versucht es erneut. → Tests in Task 5 und Task 8.
3. **Unter `pages/<thema>.md` liegt eine eigene Seite** (ohne `synthesized: true`), oder das JSON
   einer Seite ist kaputt. Erwartung: Die eigene Seite wird nie angefasst. Bei kaputtem JSON wird
   die Seite neu erzeugt, und `review.md` nennt den Grund. → Tests in Task 7.
4. **Das Aufteilen bringt nichts Brauchbares** (Gruppen zu klein, fremde Quellen) oder scheitert.
   Erwartung: Keine Chat-Datei wird geändert. Der nächste Versuch folgt erst nach
   `promote_chats` neuen Quellen; „Large pages“ in `review.md` zeigt die Seite. → Tests in
   Task 6 und Task 7.
5. **Ein Lauf bricht mitten in den Seiten ab** (LLM weg, Prozess beendet). Erwartung: Die schon
   geschriebenen Seiten gelten. Der nächste Lauf faltet nur, was fehlt, und keine Quelle steht
   doppelt. Halb geschriebene Dateien gibt es nicht. → Tests in Task 1 und Task 7.

## Dateien

| Datei | Aufgabe |
|---|---|
| `spine/wiki/repo.py` | git-Umgebung, `write_file` (atomar), `WIKI_PATHS` |
| `spine/wiki/chatfile.py` | Namenskollision, `parse_front_matter`, `rewrite_topics`, `relabel_chats`, `ChatRecord.content_fp` |
| `spine/enrich/schema.py`, `spine/enrich/prompts/enrich.md`, `merge.md` | offene Tiefe, Prompt-Feinschliff |
| `spine/wiki/topics.py` | offene Tiefe im Themenmodell |
| `spine/wiki/pagefile.py` (neu) | Seiten-JSON, Rendern, Inhaltsverzeichnis, Validator, `wiki-schema.toml` |
| `spine/wiki/templates/page.md`, `SCHEMA.md`, `wiki-schema.toml` (neu) | Vorlagen |
| `spine/wiki/plan.py` (neu) | Quellen je Seite, Aktion je Seite, Verbindungen, `see_also`, Split-Regeln |
| `spine/wiki/synth.py` (neu), `spine/wiki/prompts/page.md`, `split.md` (neu) | LLM: Seiten falten, Aufteilen vorschlagen |
| `spine/wiki/pages.py` (neu) | der Seiten-Schritt im `finish` |
| `spine/wiki/report.py` | Index als Seitenbaum, Jahreslisten, neue Abschnitte in `review.md` |
| `spine/sink/wiki.py` | `finish` mit Seiten, `regenerate`, `relabel`, `delete` |
| `spine/config.py`, `spine/cli.py` | Wiki-Schlüssel, LLM für die Wiki, `spine wiki regen/relabel`, `PAGE FAILED` |
| `docs/wiki.md`, `docs/enrichment.md`, `docs/architecture.md`, `docs/deleting.md`, `README.md`, `spine.toml.example`, `pyproject.toml` | Docs, Beispiel, Paketdaten |

---

### Task 1: Reste aus M2

**Files:**
- Modify: `spine/wiki/repo.py`, `spine/wiki/chatfile.py`, `spine/wiki/topics.py` (`ChatRecord`),
  `spine/sink/wiki.py` (`upsert`, `finish` schreiben über `write_file`),
  `spine/enrich/prompts/enrich.md`, `spine/enrich/prompts/merge.md`, `docs/wiki.md`
- Test: `tests/test_wiki_repo.py`, `tests/test_wiki_chatfile.py`, `tests/test_sink_wiki.py`

**Interfaces:**
- Produces (in `spine/wiki/repo.py`):
  - Jeder git-Aufruf entfernt aus der Umgebung `GIT_DIR`, `GIT_WORK_TREE`, `GIT_INDEX_FILE`,
    `GIT_LITERAL_PATHSPECS`, `GIT_GLOB_PATHSPECS`, `GIT_NOGLOB_PATHSPECS` und
    `GIT_ICASE_PATHSPECS`.
  - `write_file(path: Path, text: str) -> bool`: legt fehlende Ordner an und schreibt atomar
    (temporäre Datei im selben Ordner, `os.replace`). Hat die Datei schon genau diesen Text,
    schreibt sie nichts und gibt `False` zurück, sonst `True`. Scheitert das Schreiben, bleibt die
    alte Datei unverändert, und es bleibt keine temporäre Datei liegen.
- Produces (in `spine/wiki/topics.py`): `ChatRecord` bekommt als letztes Feld
  `content_fp: str = ""`.
- Produces (in `spine/wiki/chatfile.py`):
  - `chat_paths(document_id: str, first_ts: str) -> tuple[str, ...]`: die Namen
    `chats/<jahr>/<source>-<rest[:8]>.md`, `…-<rest[:12]>.md`, `…-<rest>.md`, ohne Doppelte bei
    kurzem `rest`. `chat_path` bleibt und liefert den ersten.
  - `ChatFile` bekommt als letztes Feld `fallbacks: tuple[str, ...] = ()`: die weiteren Namen.
  - `parse_front_matter(text: str) -> dict`: das bisherige Lesen ohne die Chat-Prüfungen (für
    Seiten). `read_front_matter` ruft es auf und prüft wie bisher.
  - `scan_chats` überspringt Dateien namens `README.md` und füllt `ChatRecord.content_fp`.
- Produces (in `spine/sink/wiki.py`), `upsert` nach den Namen in Reihenfolge:
  - Ein Name, unter dem eine Datei dieses Chats liegt, ist seine Datei (`unchanged` oder
    `rewritten` wie bisher).
  - Ein unlesbarer Name ist der bisherige `RuntimeError`.
  - Ein Name mit einem anderen Chat wird übersprungen.
  - Gibt es keine Datei des Chats, schreibt `upsert` unter den ersten freien Namen (`new`).
  - Sind alle Namen von anderen Chats belegt, folgt
    `RuntimeError(f"{item.path}: every name is taken by another chat ({', '.join(paths)})")`.
- Prompts (Wortlaut frei, Englisch):
  - `merge.md` übernimmt die geschärfte Regel aus `enrich.md`: Ein bekanntes Thema passt nur, wenn
    es den Gegenstand des Chats nennt; nur verwandt reicht nicht.
  - `enrich.md` sagt: Handelt ein Chat von einem Teil eines bekannten Themas, ist ein Unterthema
    `bereich/thema/unterthema` besser als ein neuer Pfad.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_wiki_repo.py
def test_pathspec_magic_variables_are_ignored(tmp_path, monkeypatch): ...
    # GIT_LITERAL_PATHSPECS=1: a new chats/2026/x.md is still committed by commit_all
def test_write_file_skips_identical_text(tmp_path): ...       # second call False, mtime_ns unchanged
def test_write_file_keeps_the_old_file_when_replace_fails(tmp_path, monkeypatch): ...
    # os.replace raises OSError -> old text intact, no other file left in the folder

# tests/test_wiki_chatfile.py
def test_chat_paths_grow_8_12_full(): ...
    # ("claude-chat:2a21698805195c577c94d3598c245269", "2026-…") -> 8, 12 and 32 chars; "src:abc" -> one name
def test_scan_skips_readme_files(tmp_path): ...
def test_records_carry_the_content_fingerprint(tmp_path): ...
def test_parse_front_matter_has_no_chat_checks(): ...         # "---\ntype: \"topic\"\n---\n" -> {"type": "topic"}

# tests/test_sink_wiki.py
def test_colliding_chat_gets_the_longer_name(tmp_path): ...
    # replaces test_other_chat_on_the_same_path_fails_loudly: another chat's file under the
    # 8-char name -> the new chat is written under the 12-char name, both files stay;
    # the next sync of the new chat finds it there -> chats_unchanged
def test_chat_is_found_under_its_longer_name_after_the_short_one_is_gone(tmp_path): ...
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_wiki_repo.py tests/test_wiki_chatfile.py tests/test_sink_wiki.py -v`
Expected: FAIL (`ImportError: cannot import name 'write_file'`)

- [ ] **Step 3: Implement** the interfaces. `upsert` und `finish` schreiben nur noch über
  `write_file`. `docs/wiki.md` beschreibt die Namen bei einer Kollision.

- [ ] **Step 4: Run the full suite**

Run: `pytest -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add spine/ tests/ docs/wiki.md
git commit -m "fix(wiki): atomic writes, longer names on a collision, pathspec env, prompt tuning"
```

---

### Task 2: Offene Tiefe

**Files:**
- Modify: `spine/enrich/schema.py`, `spine/enrich/prompts/enrich.md`, `spine/wiki/topics.py`,
  `docs/enrichment.md`, `docs/wiki.md`
- Test: `tests/test_enrich_schema.py`, `tests/test_wiki_topics.py`, `tests/test_wiki_model.py`

**Interfaces:**
- Produces (in `spine/enrich/schema.py`):
  - `TOPIC_PATH` lässt zwei und mehr Segmente zu: einen Bereich, dann beliebig viele Segmente,
    jedes kebab-case.
  - `NEW_TOPIC_SEGMENTS = 3`.
  - `validate_result`: Ein `raw` mit mehr als `NEW_TOPIC_SEGMENTS` Segmenten ist nur gültig, wenn
    es in `vocabulary.labels` steht. Sonst gilt, wörtlich:
    `f"topics[{i}].raw: {raw!r} is not a topic path area/topic[/subtopic] (at most three segments; deeper only for a known topic)"`.
  - Der Hauptprompt sagt: Bekannte Themen dürfen tiefer sein und werden so übernommen; einen
    tieferen Pfad nie selbst erfinden.
- Produces (in `spine/wiki/topics.py`):
  - `ancestors(topic_id: str) -> tuple[str, ...]`: die Vorfahren vom nächsten bis zum Thema mit
    zwei Segmenten, ohne das Thema selbst. `Topic.parent` ist der nächste oder `None`.
  - **Zählen:** Ein Chat zählt für das Thema jedes seiner Labels und für jeden Vorfahren davon.
  - **Bekannte Themen:** `_Known.add` nimmt das Thema und alle Vorfahren auf.
  - **Unterthemen:** `_under(parent, last)` ist immer `f"{parent}/{last}"`. Die M2-Regel, nach der
    ein Unterthema in einem dreigliedrigen Elternthema aufgeht, entfällt; der Test dazu kehrt sich
    um. Die Unterthema-Regel 3.5 gilt für Labels ab drei Segmenten, mit dem Label ohne letztes
    Segment als Elternlabel. Das Elternlabel wird **rekursiv** nach allen Regeln aufgelöst,
    einschließlich 3.5, nicht nur über `_match`. Sonst findet `ai/hindsight/tags/x` nicht über
    `ai/hindsight/tags` zu `homelab/hindsight/tags/x`.
  - **`canonical(target, topics)`:** Erst kommt `topics.lookup(target)`. Sonst wird der längste
    echte Präfix mit mindestens zwei Segmenten gesucht, der ein Alias ist (`lookup(p)` nicht
    `None` und ungleich `p`). Gibt es ihn, ist das Ergebnis `canonical(lookup(p) + Rest)`, also
    rekursiv: Ein verschobener tiefer Pfad kann sonst unter einem weiteren Alias landen. Die
    Rekursion endet, weil `parse_topics` keinen Vorfahren einer ID als Alias zulässt. Sonst bleibt
    `target`. (So umgesetzt in Task 2; im Review bestätigt.)
  - **`parse_topics`:** Eine ID, deren *irgendein* Vorfahr ein Alias ist, ist ein Fehler:
    `f"{where}: {topic_id!r} sits under {ancestor!r}, which is an alias of {owner!r}"`.
  - **`_merges`:** Paare, von denen eines Vorfahr des anderen ist, entfallen.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_enrich_schema.py
def test_known_deep_topic_is_valid(): ...           # Vocabulary((("ai/a/b/c", ()),)); raw "ai/a/b/c" -> known True
def test_unknown_deep_topic_is_invalid(): ...       # match "deeper only for a known topic"

# tests/test_wiki_topics.py
def test_deep_subtopic_follows_its_mapped_ancestor(): ...
    # mapping {"ai/hindsight": "homelab/hindsight"}; label ai/hindsight/tags/x -> homelab/hindsight/tags/x
def test_rename_moves_deep_subtopics(): ...
    # aliases homelab/caddy -> homelab/reverse-proxy; mapping "homelab/caddy/tls/acme" -> itself
    # -> homelab/reverse-proxy/tls/acme
def test_subtopic_of_a_three_segment_topic_gets_four_segments(): ...   # reverses the M2 swallow test
def test_topics_file_refuses_an_id_under_an_alias_ancestor(): ...      # four-segment id, grandparent is an alias

# tests/test_wiki_model.py
def test_deep_chats_count_for_every_ancestor(): ...   # three chats ai/x/a/b over 14 days -> ai/x/a and ai/x promoted
def test_no_merge_between_ancestor_and_descendant(): ...
```

  Bestehende Tests, die sich ändern:
  - in `tests/test_enrich_schema.py`: `test_topic_must_be_a_slug_path` (`"ai/a/b/c"` ist ohne
    Vokabular weiter ungültig, aber aus einem anderen Grund) und
    `test_four_segments_say_at_most_three` (neue Meldung);
  - `tests/test_wiki_chatfile.py:187` (ein Label mit vier Segmenten ist jetzt lesbar);
  - `tests/test_wiki_topics.py:90` (der Alias `"ai/x/y/z"` ist jetzt gültig);
  - `test_a_parent_renamed_to_a_subtopic_takes_its_subtopics_in` (kein Aufgehen mehr).

- [ ] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_enrich_schema.py tests/test_wiki_topics.py tests/test_wiki_model.py -v`
Expected: FAIL

- [ ] **Step 3: Implement** the interfaces. `docs/enrichment.md` nennt die Tiefenregel,
  `docs/wiki.md` die offene Tiefe (Zählen für alle Vorfahren, Umbenennen samt tiefer
  Unterthemen).

- [ ] **Step 4: Run the full suite**

Run: `pytest -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add spine/ tests/ docs/
git commit -m "feat(wiki): topic paths of any depth; the enrichment goes deeper only for known topics"
```

---

### Task 3: Seiten-Format, Vorlage und Validator

**Files:**
- Create: `spine/wiki/pagefile.py`, `spine/wiki/templates/page.md`,
  `spine/wiki/templates/SCHEMA.md`, `spine/wiki/templates/wiki-schema.toml`
- Test: `tests/test_wiki_pagefile.py` (neu)

**Interfaces:**
- Consumes: `ChatRecord` (Task 1), `TOPIC_PATH`, `parse_front_matter` (Task 1)
- Produces (in `spine/wiki/pagefile.py`):
  - Datenklassen (frozen):
    - `Statement(text: str, sources: tuple[str, ...])`;
    - `Dated(date: str, text: str, sources: tuple[str, ...])`;
    - `Rejection(option: str, reason: str, sources: tuple[str, ...])`;
    - `Section(heading: str, text: str)`.
  - `PageContent(title: str, description: str, overview: str, state: tuple[Statement, ...], sections: tuple[Section, ...], decisions: tuple[Dated, ...], rejected: tuple[Rejection, ...], history: tuple[Dated, ...])`.
    Dazu `PageContent.empty(topic_id)`: als Titel das letzte Segment mit Leerzeichen statt `-`,
    jedes Wort großgeschrieben; alles andere leer.
  - `PageData(topic: str, content: PageContent, sources: dict[str, str], regenerated: str, reason: str, since_regen: int, split_checked: int | None = None, split_on: str | None = None, split_into: tuple[str, ...] = ())`.
    `sources` bildet Ref auf `content_fingerprint` ab.
  - `class PageDataError(ValueError)`, `class PageTemplateError(ValueError)`
  - `ref_of(path: str) -> str` (`"chats/2026/x.md"` → `"2026/x"`), `path_of(ref: str) -> str`,
    `page_path(topic_id) -> str` (`f"pages/{topic_id}.md"`),
    `data_path(topic_id) -> str` (`f"_meta/pages/{topic_id}.json"`)
  - `REF = r"\d{4}/[a-z0-9][a-z0-9-]*"`: das eine Muster einer Ref (Jahr, `/`, Name der Datei ohne
    `.md`; die Namen aus `chat_paths` passen darauf, sonst ist die Datei kein Chat).
    `CITE = re.compile(rf"\[({REF})\]")` ist eine Quellenmarke im Text. `parse_page_data`,
    `validate_page_content` und `CITE` nutzen dasselbe Muster.
  - `dump_page_data(data: PageData) -> str`: JSON mit `indent=1`, `ensure_ascii=False`, den
    Schlüsseln in der Reihenfolge der Felder, Zeilenende am Schluss
  - `parse_page_data(text: str, where: str) -> PageData`: `PageDataError` mit `where`, wenn etwas
    nicht passt (JSON, Schlüssel, Typen, Ref-Format, Datum `YYYY-MM-DD`)
  - `content_chars(content: PageContent) -> int`: die Summe der Längen aller Textfelder; das Maß
    fürs Aufteilen
  - `@dataclass(frozen=True) class Link: title: str; path: str | None; note: str = ""` (`path`
    relativ zum Repo; `None` heißt: nur Text, kein Link)
  - `@dataclass(frozen=True) class PageContext: status: str; parent: Link | None; see_also: tuple[Link, ...]; related: tuple[Link, ...]; subtopics: tuple[Link, ...]; chats: Mapping[str, ChatRecord]`
    (`chats`: Ref → Datensatz aller Quellen der Seite)
  - `DEFAULT_PAGE_TEMPLATE = Path(__file__).parent / "templates" / "page.md"`
  - `load_page_template(path) -> str`:
    - Platzhalter: `$title`, `$overview`, `$chat_count`, `$first`, `$last`, `$related`,
      `$contents`, `$state`, `$sections`, `$subtopics`, `$decisions`, `$rejected`, `$history`,
      `$sources`.
    - Pflicht: `$overview`, `$state`, `$sections`, `$sources`.
    - Fehler (`PageTemplateError`) wie bei `load_chat_template`, wörtlich:
      `f"{path}: invalid placeholder (use $overview, $state, …; $$ for a literal $)"`,
      `f"{path}: unknown placeholder(s): {names}; allowed: {allowed}"` und
      `f"{path}: ${name} is missing"`.
  - `template_headings(template: str) -> tuple[str, ...]`: die wörtlichen Zeilen `## …` der
    Vorlage, ohne `## `
  - `slug(heading: str, seen: dict[str, int]) -> str`: Anker wie Forgejo und der Proxy:
    `"-".join(re.findall(r"\w+", heading)).lower()`, Wiederholungen `-1`, `-2`. Gezählt werden
    alle Überschriften der Seite in Reihenfolge, die H1 eingeschlossen (wie `slugs()` im Proxy).
  - `render_page(data: PageData, ctx: PageContext, template: str) -> str`
  - `validate_page(text: str, headings: Sequence[str], exists: Callable[[str], bool], page: str) -> list[str]`:
    Befunde, leer heißt gültig
  - `SCHEMA_MD: Path` und `WIKI_SCHEMA: Path`: beide Dateien werden wörtlich ins Repo übernommen

**Front Matter einer Seite** (eine Zeile `key: <JSON>` je Schlüssel, in dieser Reihenfolge):

```text
type: "topic"
topic_id: "ai/hermes-agent"
title: "Hermes Agent"
description: "Der selbst gehostete Agent auf dem Mini: Betrieb, Gedächtnis, Skills."
area: "ai"
parent: null
status: "active"            # Topic.status "topic" -> "active", "dormant" -> "dormant"
updated: "2026-09-10"       # date of the newest source
synthesized: true
sources: 89
sources_since_regen: 3
regenerated: "2026-11-13"
regen_reason: "new"
```

**Rendern (`render_page`)**, die Vorlage zweistufig gefüllt:
1. Links: Ein Pfad relativ zum Repo wird relativ zur Seite (`posixpath.relpath` zum Ordner der
   Seite) und URL-kodiert (`quote`). Linktexte maskieren `\ [ ] < >` und Backticks wie
   `report._link`. Ein `Link` ohne `path` wird nur sein Titel.
2. Quellenmarken: Eine Folge von Marken, nur durch Leerraum getrennt, wird zu einem
   ` ([2026-08-31](../../chats/2026/hermes-c80d2500.md), [2026-09-06](…))`. Der Linktext ist das
   Datum des Chats. Fehlt zu einer Ref der Datensatz in `ctx.chats`, ist der Linktext die Ref und
   das Ziel `path_of(ref)`; `validate_page` meldet dann den toten Link.
3. Die Platzhalter:
   - `$state`: `- text (Links)`;
   - `$decisions`: `- 2026-07-14 text (Links)`;
   - `$rejected`: `- ~~option~~: reason (Links)`;
   - `$history`: `- 2026-09-06 text (Links)`, nach Datum absteigend, sonst in der gegebenen
     Reihenfolge;
   - `$sections`: je Abschnitt `## heading`, Leerzeile, Text; ohne Abschnitte leer;
   - `$subtopics`: `- [Titel](…): Beschreibung (n)` je Link;
   - `$related`: Teile mit ` · ` verbunden, und zwar in dieser Reihenfolge:
     `↑ [Titel](…)` für das Elternthema, `[Titel](…)` je `see_also`-Eintrag,
     `[Titel](…) (n)` je verwandtem Thema;
   - `$sources`: `- 2026-09-10 [Titel](…)`, neueste zuerst;
   - `$chat_count`, `$first`, `$last`: Zahl und Datumsspanne der Quellen.
   - Eine leere Liste und ein leeres `$related` werden zu `—`.
4. `$contents`: Die Vorlage wird genau einmal mit `Template.substitute` gefüllt, `$contents` dabei
   mit einem Platzhalter-Text, der sonst nicht vorkommt. Danach wird dieser Text mit
   `str.replace` durch das Inhaltsverzeichnis ersetzt. Ein zweiter `Template`-Durchgang über den
   Text des LLM ist verboten: Er würde an `$5` scheitern und `$title` im Fließtext ersetzen. Das
   Verzeichnis enthält je Zeile `## …` des Textes, in Reihenfolge, `[Überschrift](#slug)`, mit
   ` (n)`, wenn der Abschnitt eine Liste oder `—` ist (n = Zahl der Zeilen `- ` auf oberster
   Ebene). Alles mit ` · ` verbunden.
5. Drei und mehr Zeilenumbrüche werden zu zwei, am Ende steht genau einer.

**Die mitgelieferte Vorlage** (`templates/page.md`):

```text
# $title

$overview

$chat_count Chats · $first – $last

**Hängt zusammen mit:** $related

**Inhalt:** $contents

## Aktueller Stand

$state

$sections

## Unterthemen

$subtopics

## Entscheidungen

$decisions

## Verworfen

$rejected

## Verlauf

$history

## Quellen

$sources
```

**`validate_page`** meldet:
- kein Front Matter, `type` ungleich `topic` oder `synthesized` ungleich `true`;
- nicht genau eine H1, oder die H1 ist nicht die erste Überschrift;
- eine Überschrift aus `headings`, die nicht genau einmal vorkommt;
- einen relativen Link, dessen Ziel `exists(pfad_relativ_zum_repo)` nicht kennt;
- einen Anker `#…`, den keine Überschrift der Seite ergibt.

Links mit Schema (`https:` usw.) prüft er nicht.

**`wiki-schema.toml`** (für `kp validate` des Proxys, wörtlich übernommen):

```toml
# wiki-schema.toml – written by spine on every wiki run, for the knowledge-proxy's wiki check
base = 1
ignore = ["_meta/**", "SCHEMA.md", "notes/**"]

[types.chat]
paths = ["chats/*/*.md"]
frontmatter = { required = ["type", "chat_id", "source", "chat_date", "content_fingerprint", "topics"], properties = { type = { const = "chat" } } }

[types.topic]
paths = ["pages/**/*.md"]
frontmatter = { required = ["type", "title"], properties = { type = { const = "topic" } } }
```

`README.md`-Dateien prüft der Proxy als Indexseiten, ohne Front Matter. `SCHEMA.md` (Englisch)
beschreibt:
- das Layout;
- dass Chat-Dateien einmal geschrieben und nur bei geändertem Chat neu geschrieben werden, also
  bearbeitbar sind;
- dass Seiten generiert werden, Handänderungen an ihnen beim nächsten Lauf verloren gehen und an
  den Zusammenfassungen korrigiert wird;
- dass eigene Seiten nach `notes/` gehören;
- `topics.toml`;
- wie Quellen zitiert werden.

- [ ] **Step 1: Write the failing tests** in `tests/test_wiki_pagefile.py`

```python
def test_page_data_roundtrip(): ...
def test_page_data_errors_name_the_file(): ...      # bad JSON, missing key, ref "x", date "2026-13-01"
def test_render_front_matter_and_template_order(): ...
def test_citations_become_links_relative_to_the_page():
    # page ai/x/y -> "../../../chats/2026/a.md"; "[2026/a] [2026/b]" -> one parenthesis, two links
def test_empty_lists_render_a_dash_and_no_sections_render_nothing(): ...
def test_history_is_newest_first(): ...
def test_contents_lists_headings_with_counts_and_forgejo_anchors():
    # "Aktueller Stand (2)" -> "#aktueller-stand"; a prose section has no count;
    # heading "Überblick" -> "#überblick"; a repeated heading -> "-1"
def test_related_line_parent_see_also_related_and_subtopics(): ...
def test_page_template_errors(tmp_path): ...       # unknown $foo; missing $sources; stray "$ "
def test_template_headings_are_the_literal_h2_lines(): ...
def test_validate_page_finds_missing_heading_dead_link_and_bad_anchor(): ...
def test_validate_page_wants_one_h1_first(): ...
def test_rendered_page_is_valid(): ...             # render_page -> validate_page == []
def test_dollar_signs_in_llm_text_survive_rendering(): ...   # "costs $5, see $title" stays as written
def test_link_without_path_is_plain_text(): ...
def test_cited_ref_without_record_renders_and_is_reported(): ...   # no KeyError; validate_page names it
def test_shipped_schema_files_parse(): ...         # tomllib.loads(WIKI_SCHEMA.read_text())
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_wiki_pagefile.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'spine.wiki.pagefile'`)

- [ ] **Step 3: Implement** `spine/wiki/pagefile.py` and the three templates; `pyproject.toml`
  gets `"spine.wiki" = ["templates/*.md", "templates/*.toml", "prompts/*.md"]`. `parse_page_data`
  liest auch die Felder, die das Falten nach jedem Stapel schreibt (Task 7).

- [ ] **Step 4: Run the tests to verify they pass**

Run: `pytest tests/test_wiki_pagefile.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add spine/wiki/ pyproject.toml tests/test_wiki_pagefile.py
git commit -m "feat(wiki): page data, page template, rendering and validation"
```

---

### Task 4: Was jede Seite braucht

**Files:**
- Create: `spine/wiki/plan.py`
- Test: `tests/test_wiki_plan.py` (neu)

**Interfaces:**
- Consumes: `TopicModel`, `Topic`, `Rules`, `ChatRecord`, `normalize_label`, `ancestors`
  (Tasks 1–2); `PageData`, `Link`, `ref_of`, `page_path` (Task 3)
- Produces (in `spine/wiki/plan.py`):
  - `@dataclass(frozen=True) class PageRules: batch_tokens: int = 20000; split_tokens: int = 4000; related_limit: int = 5; related_min_shared: int = 2; split_excerpt_chars: int = 600`
  - `page_topics(model: TopicModel) -> list[str]`: die Themen mit Status `topic` oder `dormant`,
    nach ID
  - `owner(topic: str, pages: Collection[str]) -> str | None`: das Thema selbst oder sein nächster
    Vorfahr, der in `pages` liegt. `pages` sind hier die *generierten* Seiten; eine eigene Seite
    ist kein Ziel.
  - `wanted(model: TopicModel, chats: Sequence[ChatRecord], pages: Collection[str]) -> dict[str, dict[str, ChatRecord]]`:
    je Seite Ref → Datensatz der Chats, die in sie fließen. Ein Chat fließt über jedes seiner
    Labels in `owner(Ziel des Labels)`, also auch in mehrere Seiten.
  - `labels_into(chat: ChatRecord, topic: str, model: TopicModel, pages: Collection[str]) -> tuple[str, ...]`:
    die Labels des Chats (wie geschrieben), die ihn auf die Seite `topic` bringen
  - `@dataclass(frozen=True) class Action: topic: str; kind: str; reason: str; chats: tuple[ChatRecord, ...]`.
    `kind` ist `"fold"` (auf die bestehende Seite), `"rebuild"` (ab leerer Seite) oder `"keep"`.
    `chats` sind die zu faltenden Chats nach `(chat_date, chat_id)`.
  - `plan_page(topic: str, data: PageData | None, want: Mapping[str, ChatRecord], forced: str | None) -> Action`.
    `forced` ist `None`, `"command"`, `"split"` oder `"invalid data"`.
  - `orphans(data_topics: Iterable[str], pages: Collection[str]) -> list[str]`: Themen mit JSON,
    die keine Seite mehr haben
  - `related(topic: str, model: TopicModel, pages: Collection[str], rules: PageRules, exclude: Collection[str]) -> list[tuple[str, int]]`
  - `resolve_see_also(topic: str, entries: Sequence[str], topics: TopicsFile, pages: Collection[str], exists: Callable[[str], bool]) -> tuple[list[tuple[str, str]], list[str]]`:
    die gültigen Einträge als `("file", pfad)` oder `("page", thema)`, und die Befunde
  - `split_due(data: PageData, want_count: int, content_chars: int, chars_per_token: float, page_rules: PageRules, rules: Rules) -> bool`
  - `keep_promotable(topic: str, groups: Mapping[str, Sequence[str]], chats: Mapping[str, ChatRecord], rules: Rules, topics: TopicsFile, pages: Collection[str]) -> dict[str, tuple[str, ...]]`

**`plan_page`**, der erste passende Fall gewinnt; `key(c) = (c.chat_date, c.chat_id)`:

| Fall | `kind` | `reason` | `chats` |
|---|---|---|---|
| `forced` ist gesetzt | `rebuild` | `forced` (`"command"` oder `"split"`) | alle aus `want` |
| `data` ist `None` | `rebuild` | `"new"` | alle aus `want` |
| eine Quelle aus `data.sources` fehlt in `want` | `rebuild` | `"source removed"` | alle |
| eine Quelle hat einen anderen Fingerprint als in `want` | `rebuild` | `"changed chat"` | alle |
| ein neuer Chat liegt (nach `key`) vor der jüngsten Quelle | `rebuild` | `"late chat"` | alle |
| es gibt neue Chats | `fold` | `""` | die neuen |
| sonst | `keep` | `""` | `()` |

Weitere Regeln:
- **`related`:** Themen aus `pages` außer `topic`, seinen Vorfahren, seinen Nachkommen und
  `exclude`, mit mindestens `related_min_shared` gemeinsamen Chats (`Topic.chats`). Sortiert nach
  der Zahl gemeinsamer Chats absteigend, dann nach ID, höchstens `related_limit`.
- **`resolve_see_also`:**
  - Ein Eintrag auf `.md` ist ein Pfad relativ zum Repo. Fehlt die Datei, lautet der Befund
    `f"see_also {entry!r} of {topic!r}: no such file"`.
  - Jeder andere Eintrag wird normalisiert, über `canonical(…, topics)` aufgelöst und ist ein
    Thema. Hat es keine Seite, lautet der Befund
    `f"see_also {entry!r} of {topic!r}: no page for this topic"`.
- **`split_due`:** wahr, wenn `content_chars / chars_per_token > split_tokens` und entweder
  `data.split_checked is None` oder `want_count >= data.split_checked + rules.promote_chats`.
- **`keep_promotable`:**
  - Eine Gruppe entfällt, wenn `canonical(f"{topic}/{slug}", topics)` nicht unter `topic` liegt
    (etwa ein Alias in `topics.toml`, der zurück auf das Thema zeigt).
  - Eine Gruppe, deren Ziel schon eine Seite hat, bleibt immer.
  - Jede andere bleibt, wenn ihre Chats nach den Promotion-Regeln eine Seite bekämen: mindestens
    `promote_chats` Chats über mindestens `promote_days` Tage.

- [ ] **Step 1: Write the failing tests** in `tests/test_wiki_plan.py` (Modelle über
  `build_model` aus `record(...)`; `record` bekommt `content_fp`)

```python
def test_chats_flow_into_the_nearest_ancestor_with_a_page(): ...
    # pages ai/x and ai/x/b; ai/x/a has none: a chat with ai/x/a -> ai/x; a chat with ai/x/b -> ai/x/b only
def test_chat_with_two_topics_flows_into_both_pages(): ...
def test_new_page_rebuilds_from_all_wanted_in_date_order(): ...
def test_new_chats_after_the_newest_source_are_folded(): ...
def test_late_chat_rebuilds(): ...            # incl. same date, smaller chat_id
def test_changed_fingerprint_rebuilds(): ...
def test_removed_source_rebuilds(): ...
def test_forced_rebuilds_and_unchanged_keeps(): ...
def test_orphans_are_topics_without_a_page(): ...
def test_labels_into_names_the_labels_that_bring_the_chat(): ...   # an alias label (homelab/hermes) included
def test_related_by_shared_chats_without_family_and_see_also(): ...
def test_see_also_files_and_topics_with_findings(): ...
def test_split_due_waits_for_new_sources(): ...
def test_groups_that_would_not_promote_are_dropped(): ...
def test_small_group_for_an_existing_subpage_stays(): ...
def test_group_resolving_back_to_the_topic_is_dropped(): ...
def test_own_pages_are_no_owners(): ...
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_wiki_plan.py -v`
Expected: FAIL (`ModuleNotFoundError`)

- [ ] **Step 3: Implement** `spine/wiki/plan.py`.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `pytest tests/test_wiki_plan.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add spine/wiki/plan.py tests/test_wiki_plan.py tests/wiki_helpers.py
git commit -m "feat(wiki): what each page needs – sources, fold or rebuild, related topics, split rules"
```

---

### Task 5: Seiten schreiben lassen

**Files:**
- Create: `spine/wiki/synth.py`, `spine/wiki/prompts/page.md`
- Test: `tests/test_wiki_synth.py` (neu)

**Interfaces:**
- Consumes: `ChatClient`, `Completion`, `FakeChatClient` (`spine.enrich.llm`); `PageContent` und
  die Datenklassen, `CITE` (Task 3); `ChatRecord`
- Produces (in `spine/wiki/synth.py`):
  - `DEFAULT_PAGE_PROMPT = Path(__file__).parent / "prompts" / "page.md"`
  - `class PromptFileError(ValueError)`
  - `load_wiki_prompt(path, *, required: frozenset[str]) -> str`:
    - erlaubt ist nur `$language`;
    - Fehler, wörtlich: `f"{path}: invalid placeholder (use $language; $$ for a literal $)"`,
      `f"{path}: unknown placeholder(s): {names}; allowed: $language"` und
      `f"{path}: $language is missing (the model must know the language of the page)"`.
  - `PAGE_PROMPT_REQUIRED = frozenset({"language"})`
  - `@dataclass(frozen=True) class SourceChat: ref: str; record: ChatRecord; body: str; labels: tuple[str, ...]`
    (`body`: die Chat-Datei ohne Front Matter; `labels`: die Labels, die den Chat auf die Seite
    bringen)
  - `@dataclass class LLMTally: calls: int = 0; repairs: int = 0; input_tokens: int = 0; output_tokens: int = 0`
  - `class PageError(Exception)`, `class PageResultError(ValueError)`
  - `page_format() -> dict`: das `response_format` (`json_schema`, `strict`) zum JSON unten
  - `validate_page_content(data: object, allowed: Collection[str], reserved: Collection[str]) -> PageContent`
  - `class PageWriter`:
    `__init__(self, client: ChatClient, *, language: str = "German", prompt: str | None = None, chars_per_token: float = 3.0, batch_tokens: int = 20000, reserved: Collection[str] = ())`.
    Ohne `prompt` gilt die mitgelieferte Datei. `reserved` sind die Überschriften der Vorlage.
  - `PageWriter.fold(self, topic: str, current: PageContent | None, sources: Mapping[str, ChatRecord], chats: Sequence[SourceChat], tally: LLMTally, checkpoint: Callable[[PageContent, tuple[str, ...]], None] | None = None) -> PageContent`.
    Beim Neuerzeugen ist `current = None` und `sources = {}`. `checkpoint(inhalt, refs)` wird nach
    jedem erfolgreichen Stapel aufgerufen, mit den Refs aller bis dahin gefalteten Chats dieses
    Aufrufs.

**Antwort des LLM** (alle Schlüssel Pflicht, Listen dürfen leer sein):

```json
{"title": "Hermes Agent",
 "description": "Ein Satz.",
 "overview": "Fließtext, Länge je nach Thema, Marken wie [2026/hermes-c80d2500] erlaubt.",
 "state": [{"text": "…", "sources": ["2026/hermes-c80d2500"]}],
 "sections": [{"heading": "Betrieb", "text": "Fließtext mit Marken"}],
 "decisions": [{"date": "2026-07-14", "text": "…", "sources": ["…"]}],
 "rejected": [{"option": "…", "reason": "…", "sources": ["…"]}],
 "history": [{"date": "2026-09-06", "text": "…", "sources": ["…"]}]}
```

**`validate_page_content`** (`PageResultError`, die Meldung nennt die Stelle wie
`state[2].sources`):
- `title` und `description` sind nicht leer und einzeilig; eine Zeile in `description` wird
  nicht stillschweigend zusammengezogen, sondern ist ein Fehler.
- Texte von Listeneinträgen (`state`, `decisions`, `rejected`, `history`) und
  Abschnittsüberschriften enthalten keinen Zeilenumbruch.
- Keine Zeile in `overview`, Abschnittstexten oder Einträgen beginnt mit `#`, gefolgt von
  Leerzeichen (`^#{1,6} `), sonst `f"{where}: no headings inside the text"`. Eine zweite H1 oder
  eine doppelte Vorlagen-Überschrift kann so nicht entstehen.
- Jede `sources`-Liste ist nicht leer, und jede Ref liegt in `allowed`, sonst
  `f"{where}: {ref!r} is not a source of this page"`.
- Jede Marke in `overview`, den Abschnitten und allen Texten liegt in `allowed`, sonst dieselbe
  Meldung.
- Daten sind `YYYY-MM-DD`.
- Abschnittsüberschriften sind nicht leer, ohne Groß/Klein-Unterschied eindeutig und keine aus
  `reserved`, sonst `f"sections[{i}].heading: {heading!r} is taken by the page template"`.
- Unbekannte Schlüssel fallen weg.

**`fold`:**
1. Ohne `chats` kommt `current` zurück (bei `None`: `PageContent.empty(topic)`), ohne Aufruf.
2. Die Chats werden in Reihenfolge zu Stapeln gepackt: so viele, dass die Summe von `len(body)`
   höchstens `batch_tokens * chars_per_token` ist, mindestens einer je Stapel.
3. Je Stapel folgt ein Aufruf mit einer Reparatur-Runde (wie `Enricher._ask`). Den `REPAIR`-Text
   schreibt `synth.py` gleichlautend selbst hin, statt ihn aus `spine.enrich.enricher` zu
   importieren. `allowed` sind die Refs aus `sources` und aus allen bisher gesehenen Chats
   dieses `fold`. Das Ergebnis eines Stapels ist die aktuelle Seite des nächsten.
4. `finish_reason == "length"` →
   `PageError("output cut off (finish_reason=length); raise [enrich] max_output_tokens")`.
5. Nach dem zweiten ungültigen Versuch oder einem gescheiterten Aufruf folgt `PageError` mit dem
   Grund. Nichts Halbes kommt zurück.

**Die Nachricht an das LLM** (Aufbau im Code, Englisch):

```text
Topic: ai/hermes-agent
Current page (JSON, or "none" for a new page):
<json.dumps(current) or none>
Sources already on the page (ref · date · title):
- 2026/hermes-c80d2500 · 2026-08-31 · Hindsight Memory Alternativen …
New chats, oldest first:
### 2026/hermes-2c592a4e · 2026-09-06 · Prüfung des wöchentlichen …
Labels for this topic: ai/hermes-agent
<body>
```

**Prompt `prompts/page.md`** (Englisch, Wortlaut frei), Regeln:
- Die Seite fasst die Zusammenfassungen zusammen. Überschneidungen werden verdichtet, nicht Chat
  für Chat aufgezählt.
- Späteres löst Früheres ab, außer es wurde ausdrücklich verworfen. Was abgelöst ist, kommt in den
  Verlauf.
- Jede Aussage trägt ihre Quellen.
- `overview`: zwei bis vier Sätze bei kleinen Themen, bis zu drei Absätze bei großen.
- `description`: ein Satz.
- `sections`: Gesichtspunkte des Themas als Fließtext. Keine Abschnitte bei sehr kleinen Themen,
  sonst etwa zwei bis sechs.
- `decisions`: nur, was noch gilt. `rejected`: mit Grund. `history`: datiert, eine Zeile je
  Änderung.
- Die bestehende Seite fortführen, nicht neu formulieren, wo nichts Neues kommt.
- Nur aus den Zusammenfassungen schöpfen, nichts erfinden.
- Fließtext in `$language`.

- [ ] **Step 1: Write the failing tests** in `tests/test_wiki_synth.py` (mit `FakeChatClient`)

```python
def test_fold_sends_topic_current_page_sources_and_new_chats_in_order(): ...
def test_batches_follow_the_token_budget(): ...   # 3 chats, budget for 2 -> 2 calls; call 2 gets reply 1 as its page
def test_unknown_source_triggers_one_repair_then_fails(): ...   # PageError, tally.repairs == 1, calls == 2
def test_citation_markers_in_text_are_checked(): ...
def test_section_heading_may_not_take_a_template_heading(): ...
def test_length_cut_is_a_page_error(): ...
def test_no_chats_returns_the_current_content_without_a_call(): ...
def test_tally_sums_tokens_over_calls(): ...
def test_checkpoint_after_every_batch(): ...       # second batch fails -> checkpoint called once, PageError
def test_headings_and_newlines_in_items_are_invalid(): ...
def test_page_prompt_placeholders(tmp_path): ...   # unknown $foo; missing $language
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_wiki_synth.py -v`
Expected: FAIL (`ModuleNotFoundError`)

- [ ] **Step 3: Implement** `spine/wiki/synth.py` and `prompts/page.md`.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `pytest tests/test_wiki_synth.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add spine/wiki/ tests/test_wiki_synth.py
git commit -m "feat(wiki): the LLM folds chat summaries onto a page, in budgeted batches"
```

---

### Task 6: Aufteilen durch das LLM

**Files:**
- Modify: `spine/wiki/synth.py`, `spine/wiki/chatfile.py`
- Create: `spine/wiki/prompts/split.md`
- Test: `tests/test_wiki_split.py` (neu)

**Interfaces:**
- Consumes: `load_wiki_prompt`, `LLMTally`, `SourceChat`, `PageError` (Task 5); `keep_promotable`,
  `labels_into` (Task 4)
- Produces (in `spine/wiki/synth.py`):
  - `DEFAULT_SPLIT_PROMPT`, `SPLIT_PROMPT_REQUIRED = frozenset()`
  - `class Splitter`: `__init__(self, client: ChatClient, *, prompt: str | None = None, excerpt_chars: int = 600)`
  - `Splitter.propose(self, topic: str, content: PageContent, chats: Sequence[SourceChat], existing: Sequence[tuple[str, str]], tally: LLMTally) -> dict[str, tuple[str, ...]]`
    gibt Slug → Refs zurück. `existing` sind die direkten Unterthemen im Modell, mit und ohne
    Seite, als `(ID, Beschreibung)`; ohne Seite ist die Beschreibung leer.
  - Die Antwort hat die Form `{"subtopics": [{"slug": "skills", "chats": ["2026/…"]}]}`.
    Ungültig ist sie, wenn ein Slug kein kebab-case-Segment ist, ein Slug doppelt vorkommt, eine
    Ref nicht unter den gegebenen Chats ist oder eine Ref in zwei Gruppen steht. Es folgt eine
    Reparatur-Runde, dann `PageError`. Eine leere Liste ist gültig.
- Produces (in `spine/wiki/chatfile.py`):
  - `rewrite_topics(text: str, labels: Sequence[str]) -> str`: Die Zeile `topics:` des Front
    Matters wird `f"topics: {json.dumps(list(labels), ensure_ascii=False)}"`. Alles andere bleibt
    Byte für Byte. `FrontMatterError` ohne Front Matter oder ohne `topics`-Zeile.
  - `split_labels(labels: Sequence[str], replaced: Collection[str], new: str) -> list[str]`: Die
    ersetzten Labels fallen weg, `new` steht an der Stelle des ersten von ihnen, ohne Doppelte.
  - `keep_split_labels(new: Sequence[str], old: Sequence[str], topic_of: Callable[[str], str]) -> list[str]`:
    die Labels `new` aus der Anreicherung, wobei jedes durch ein Label aus `old` ersetzt wird,
    dessen Thema unter dem Thema des neuen liegt (`topic_of(f).startswith(topic_of(l) + "/")`).
    Jedes alte Label wird höchstens einmal verwendet, und es entstehen keine Doppelten. So
    überlebt eine Aufteilung Relabel und wachsende Chats (Task 8).

**Nachricht an das LLM:**
- Thema, Überblick der Seite und die vorhandenen Unterthemen;
- je Chat `ref · Datum · Titel` und die ersten `excerpt_chars` Zeichen des Körpers.

**Prompt `prompts/split.md`** (Englisch):
- 2–6 Unterthemen nach Gegenstand bilden, nicht nach Ort oder Zeit;
- Slugs auf Englisch in kebab-case;
- ein passendes vorhandenes Unterthema wiederverwenden;
- Chats, die nirgends passen, keiner Gruppe geben.

- [ ] **Step 1: Write the failing tests** in `tests/test_wiki_split.py`

```python
def test_split_message_has_overview_existing_subtopics_and_excerpts(): ...
def test_split_reply_is_validated_with_one_repair(): ...   # bad slug, ref twice, unknown ref
def test_empty_split_is_valid(): ...
def test_rewrite_topics_keeps_everything_else_byte_for_byte(tmp_path): ...  # hand-edited body, YAML-style title line
def test_rewrite_topics_without_topics_line_is_an_error(): ...
def test_split_labels_replaces_in_place_without_duplicates(): ...
def test_keep_split_labels_keeps_deeper_file_labels(): ...
    # new ["ai/hermes-agent", "ai/x"], old ["ai/hermes-agent/skills", "ai/y"] -> ["ai/hermes-agent/skills", "ai/x"]
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_wiki_split.py -v`
Expected: FAIL

- [ ] **Step 3: Implement** the interfaces and `prompts/split.md`.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `pytest tests/test_wiki_split.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add spine/wiki/ tests/test_wiki_split.py
git commit -m "feat(wiki): the LLM proposes subtopics for a large page; labels are rewritten in place"
```

---

### Task 7: Der Seiten-Schritt, Index und `review.md`

**Files:**
- Create: `spine/wiki/pages.py`
- Modify: `spine/wiki/report.py`
- Test: `tests/test_wiki_pages.py` (neu), `tests/test_wiki_report.py`

**Interfaces:**
- Consumes: Tasks 1–6; `WikiState`, `read_state` (`spine/wiki/state.py`)
- Produces (in `spine/wiki/pages.py`):
  - `@dataclass(frozen=True) class PageStatus: topic: str; title: str; description: str; path: str; own: bool; regenerated: str | None; reason: str | None; split_on: str | None; split_into: tuple[str, ...]; tokens: float | None; split_checked: int | None; behind: int`
    (`behind`: Chats, die nach dem Lauf noch nicht auf der Seite stehen)
  - `@dataclass class PagesReport`: `new`, `folded`, `rebuilt`, `deleted`, `splits` (int, Vorgabe 0),
    `failures: list[tuple[str, str]]`, `problems: list[str]`, `statuses: dict[str, PageStatus]`
    und `tally: LLMTally`, alle mit `field(default_factory=…)`
  - `ALL = object()`: `force` für alle Seiten
  - `update_pages(root: Path, state: WikiState, rules: Rules, page_rules: PageRules, *, writer: PageWriter | None, splitter: Splitter | None, template: str, today: str, chars_per_token: float, force: Collection[str] | object = (), progress: Callable[[str], None] | None = None) -> tuple[PagesReport, WikiState]`.
    Zurück kommt auch der Zustand nach einer Aufteilung.
- Produces (in `spine/wiki/report.py`):
  - `render_index(model: TopicModel, chats: Sequence[ChatRecord], pages: Mapping[str, PageStatus]) -> str`
  - `render_year_index(year: str, chats: Sequence[ChatRecord]) -> str`
  - `render_review(model, chats, unreadable, rules, pages: Mapping[str, PageStatus], problems: Sequence[str]) -> str`

**`update_pages`:**
1. **Seiten:** `pages = page_topics(model)`.
   - *Eigen* ist eine Seite, deren `pages/<thema>.md` existiert und kein `synthesized: true` im
     Front Matter hat. Eine unlesbare `.md` gilt auch als eigen und ergibt den Befund
     `f"{path}: cannot read its front matter ({exc}); spine leaves it alone"`.
   - Eigene Seiten fasst der Schritt nie an.
2. **Seiten-JSON:** Alle `_meta/pages/**/*.json` werden gelesen. Ein `PageDataError` ergibt den
   Befund `f"{path}: {exc}; the page is rebuilt"`, und die Seite wird mit `forced = "invalid
   data"` neu erzeugt.
3. **Falten:** je generierter Seite `plan_page(…)`, dann `writer.fold(…)` mit einem `checkpoint`.
   - Der Körper jedes Chats kommt frisch aus seiner Datei, also mit Bearbeitungen.
   - Nach jedem Stapel schreibt der `checkpoint` das JSON neu (`write_file`):
     - `sources` sind die bisherigen Quellen (bei `rebuild` keine) plus die gefalteten Chats mit
       ihrem Fingerprint;
     - bei `rebuild` setzt der erste Stapel `regenerated = today`, `reason` und
       `since_regen = 0`;
     - `fold` erhöht `since_regen` um die Zahl der gefalteten Chats.
   - `PageError` ergibt `failures.append((thema, grund))`. Was bis dahin gefaltet ist, bleibt im
     JSON; der nächste Lauf faltet den Rest.
   - Ohne `writer`, aber mit Arbeit, lautet der Grund `"no LLM client"`.
   - `progress` bekommt vor jedem Falten `f"page {topic}: {kind} {reason} ({n} chats)"`.
4. **Aufteilen**, einmal je Lauf:
   - Kandidat ist jede generierte Seite mit `split_due(…)`.
   - `splitter.propose` liefert Gruppen, `keep_promotable` siebt sie.
   - In jeder Chat-Datei einer Gruppe ersetzen `split_labels`/`rewrite_topics` die
     `labels_into(…)` durch `f"{topic}/{slug}"` (`write_file`).
   - Ohne Gruppen kommt ins JSON der Seite nur `split_checked = len(want)`.
   - Gab es Gruppen:
     - `read_state` neu;
     - die Schritte 1–3 ein zweites Mal für **alle** Seiten. Neue Unterseiten entstehen dabei als
       `new`. `forced = "split"` gilt nur für die aufgeteilten Seiten; ein `force` des Aufrufs
       (etwa `ALL` aus `regen --all`) gilt nur im ersten Durchgang;
     - danach bekommt das JSON jeder aufgeteilten Seite `split_checked` = Zahl ihrer Quellen
       *nach* dem zweiten Durchgang, `split_on = today` und `split_into`.
   - Ein `PageError` beim Aufteilen ist ein Fehlschlag der Seite. Das JSON bleibt, also wird es
     beim nächsten Lauf erneut versucht.
5. **Verwaiste Seiten:** Zu jedem Thema aus `orphans(…)` löscht der Schritt das JSON und die
   `.md`, wenn diese `synthesized: true` trägt oder fehlt.
6. **Rendern:**
   - *Verlinkbar* sind die generierten Seiten mit JSON, die eigenen Seiten und die vorhandenen
     Dateien. Links auf alles andere werden zu `Link(title, None)`; das gilt für Elternthema,
     Unterseiten, Verwandte und `see_also`.
   - Jede generierte Seite mit JSON wird gerendert (`PageContext` aus Modell, `topics.toml` und
     Plan) und mit `validate_page` geprüft. `exists` kennt dabei die Dateien auf der Platte und
     die Seiten, die in diesem Schritt gerendert werden.
   - Ist sie gültig, wird sie mit `write_file` geschrieben.
   - Sonst kommt `failures.append((thema, "invalid page: " + "; ".join(befunde)))`, und die alte
     `.md` bleibt.
   - Die `see_also`-Befunde kommen in `problems`.

**Index (`README.md`):**
- Kopfzeile wie bisher, mit `{p} pages` nach `{t} topics`.
- Verlinkt werden nur verlinkbare Seiten (siehe Schritt 6); ein befördertes Thema ohne Seite
  steht als Text.
- Je Bereich ein Baum der Seiten, eingerückt nach Tiefe:
  `- [Titel](pages/…md) — Beschreibung · n chats · first – last`, bei `dormant` mit ` · dormant`.
  Eine eigene Seite erscheint als `- [id](pages/…md)`.
- Der Rest bleibt wie in M2: Kandidaten, Einzel-Kandidaten. Die Chat-Listen je Thema entfallen.

**`render_year_index`:** `# Chats {year}`, dann je Chat, neueste zuerst,
`- [YYYY-MM-DD Titel](<dateiname>)`. `year` ist der Ordner im Pfad der Chat-Datei, nicht das Jahr
von `chat_date`.

**`review.md`** bekommt nach den sieben Abschnitten aus M2:
8. `Pages written`: `- <regenerated> **topic** (<reason>)`, neueste zuerst;
9. `Split`: `- <split_on> **topic** → a, b`;
10. `Large pages`: `- **topic** (~<tokens> tokens, checked at <split_checked> chats)`;
11. `Pages behind`: `- **topic**: <behind> chats not yet on the page`;
12. `Page problems`: jeder Befund vollständig.

Die Abschnitte 8–11 sind wie die anderen gekappt.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_wiki_pages.py  (a wiki folder without git: chat files written by a helper,
#                            read_state, FakeChatClient replies built from the allowed refs)
def test_first_run_writes_page_and_data_for_every_promoted_topic(tmp_path): ...
def test_unchanged_wiki_needs_no_llm_call(tmp_path): ...
def test_new_chat_is_folded_with_one_call(tmp_path): ...
def test_late_chat_rebuilds_the_page(tmp_path): ...
def test_edited_summary_reaches_the_page_only_on_force(tmp_path): ...        # Review Focus 1
def test_failed_page_keeps_its_old_files_and_others_are_written(tmp_path): ...  # Review Focus 2
def test_own_page_is_never_touched(tmp_path): ...                           # Review Focus 3
def test_broken_page_data_rebuilds_the_page(tmp_path): ...                  # Review Focus 3
def test_renamed_topic_moves_its_page(tmp_path): ...    # alias rename in topics.toml: old page + data gone
def test_large_page_is_split_into_subpages(tmp_path): ...                   # Review Focus 4
    # labels rewritten, subpage written, parent rebuilt with reason "split", data has split_into
def test_unusable_split_changes_no_chat_file_and_waits(tmp_path): ...       # Review Focus 4
def test_interrupted_run_continues_without_double_sources(tmp_path): ...    # Review Focus 5
    # client raises on the second page; next run: first page "keep", second page written
def test_parent_page_lists_subpages_with_their_description(tmp_path): ...
def test_first_run_links_only_pages_that_exist_after_it(tmp_path): ...
    # parent and subpage both new: both valid; a page whose fold failed appears as plain text
def test_failed_rebuild_keeps_the_batches_done_and_continues_as_fold(tmp_path): ...
def test_split_pass_two_rebuilds_only_the_split_page_and_creates_subpages(tmp_path): ...
def test_split_checked_counts_the_sources_after_the_split(tmp_path): ...
def test_see_also_links_and_findings(tmp_path): ...

# tests/test_wiki_report.py
def test_index_is_a_tree_of_pages_with_descriptions(): ...
def test_year_index_lists_every_chat_newest_first(): ...
def test_review_has_the_page_sections(): ...
```

  Bestehende Tests des Index aus M2 (Chats unter den Themen) werden auf den Seitenbaum umgestellt.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_wiki_pages.py tests/test_wiki_report.py -v`
Expected: FAIL

- [ ] **Step 3: Implement** `spine/wiki/pages.py` and the report changes.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `pytest tests/test_wiki_pages.py tests/test_wiki_report.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add spine/wiki/ tests/
git commit -m "feat(wiki): the page step – fold, rebuild, split, orphans; index as a page tree, review sections"
```

---

### Task 8: Wiki-Sink: Seiten im Lauf, Neuerzeugen, Relabel, Löschen

**Files:**
- Modify: `spine/sink/wiki.py`, `spine/wiki/repo.py` (`WIKI_PATHS`), `spine/wiki/chatfile.py`
  (`relabel_chats`), `spine/sink/base.py` (Docstring: `delete` der Wiki)
- Test: `tests/test_sink_wiki.py`, `tests/test_wiki_repo.py`

**Interfaces:**
- Consumes: `update_pages`, `ALL`, `PagesReport` (Task 7); `PageWriter`, `Splitter` (Tasks 5–6);
  `render_year_index`, `SCHEMA_MD`, `WIKI_SCHEMA`; `keep_split_labels` (Task 6)
- Produces (in `spine/wiki/repo.py`): `WIKI_PATHS` bekommt `":(glob)pages/**/*.md"`,
  `":(glob)_meta/pages/**/*.json"`, `"SCHEMA.md"` und `"wiki-schema.toml"`.
- Produces (in `spine/wiki/chatfile.py`):
  `relabel_chats(root: Path, enrichment_of: Callable[[str], Enrichment | None], topic_of: Callable[[str], str]) -> dict[str, int]`.
  - Die Zählwerte sind `relabeled`, `unchanged` und `skipped`.
  - Je lesbarer Chat-Datei: Fehlt die Anreicherung, hat sie einen anderen `content_fp` als die
    Datei oder eine ältere `enrich_version` als `ENRICH_VERSION` → `skipped`.
  - Sonst sind die neuen Labels `keep_split_labels(Labels der Anreicherung, topics der Datei,
    topic_of)` (primäre zuerst, wie `render_chat_file`). Unterscheiden sie sich von `topics` der
    Datei → `rewrite_topics` und `relabeled`.
- Produces (in `spine/sink/wiki.py`), `WikiSink`:
  - Neue Konstruktor-Argumente:
    `client: ChatClient | None = None, language: str = "German", chars_per_token: float = 3.0, page_rules: PageRules = PageRules(), page_template: str | None = None, page_prompt: str | None = None, split_prompt: str | None = None, progress: Callable[[str], None] | None = None`.
    Die Texte sind geprüft; `None` heißt mitgeliefert.
  - `finish(self) -> dict` ruft `_finish(force=())`; `regenerate` ruft `_finish(force=…)`.
    `_finish`:
    1. `check_repo` und `read_state`.
    2. `update_pages`.
    3. Mit dem Zustand danach schreiben: `mapping.toml`, `README.md`, `chats/<jahr>/README.md`
       je Jahr mit Chats, `review.md`, `SCHEMA.md`, `wiki-schema.toml`, alle über `write_file`.
       Ein `chats/<jahr>/README.md` eines Jahres ohne Chat-Dateien wird gelöscht.
    4. Committen mit
       `f"spine: {new} new, {rewritten} rewritten chats; {written} pages written; {topics} topics, {candidates} candidates"`
       (`written` = neu + gefaltet + neu erzeugt).
    5. Zurück kommen die Schlüssel aus M2 und zusätzlich `pages`, `pages_new`, `pages_folded`,
       `pages_rebuilt`, `pages_deleted`, `pages_failed`, `splits`, `page_calls`,
       `page_input_tokens`, `page_output_tokens` und `page_failures`. `page_failures` ist eine
       Liste `f"{topic}: {reason}"`, die die CLI zeilenweise ausgibt.
  - `upsert` behält beim Neuschreiben einer gewachsenen Chat-Datei Aufteilungen: Die Labels der
    neuen Datei sind `keep_split_labels(neu, alt, topic_of)`, eingesetzt mit `rewrite_topics`.
    `topic_of` bildet ein Label auf sein Thema ab; der Sink baut es einmal je Lauf beim ersten
    Bedarf aus `read_state` (Zuordnungen des Modells, sonst `canonical` auf `topics.toml`).
  - `regenerate(self, topics: Sequence[str] | None) -> dict`:
    - `None` heißt alle Seiten. Themen werden normalisiert und über `canonical` aufgelöst.
    - Ein Thema ohne Seite ist vorher ein
      `ValueError(f"{topic!r} has no page (only promoted topics have one)")`.
    - Danach folgt `finish` mit `force`.
  - `relabel(self) -> dict`: `relabel_chats` mit `enrichment_of`, dann `finish`. Die Zählwerte
    stehen als `relabeled`, `relabel_unchanged` und `relabel_skipped` im Ergebnis.
  - `delete(self, document_ids: list[str]) -> None`:
    - Erst `check_repo`: `spine delete` baut die Sinks ohne `_prepare_wiki`, und sonst landete der
      Commit womöglich in einem umgebenden Repo.
    - `document_ids` sind die Zweig-IDs des Chats. Der Hauptzweig trägt die `document_id` selbst,
      deshalb genügt der Vergleich mit `chat_id`.
    - Entfernt jede lesbare Chat-Datei, deren `chat_id` unter den IDs ist.
    - Liegt unter einem der Namen aus `chat_paths` einer ID (in jedem Jahresordner) eine
      unlesbare Datei, folgt
      `RuntimeError(f"{path}: cannot read its front matter; fix or delete it by hand, then re-run")`.
    - Committet `f"spine: delete {n} chat file(s)"`.
    - Eine ID ohne Datei gilt als erledigt.
    - Seiten fasst `delete` nicht an; der nächste Lauf erzeugt sie neu.

- [ ] **Step 1: Write the failing tests** (`SinkRunner` über ein echtes Log, `put_enrichment` mit
  Themen, `init_repo`, `FakeChatClient`)

```python
# tests/test_sink_wiki.py
def test_sync_writes_pages_index_year_lists_schema_files_and_commits(tmp_path): ...
    # one promoted topic; pages/…, _meta/pages/…, chats/2026/README.md, SCHEMA.md,
    # wiki-schema.toml in the commit; validate_page(...) == []
def test_second_sync_without_changes_calls_no_llm_and_commits_nothing(tmp_path): ...
def test_edited_summary_flows_in_on_regenerate_and_survives_a_plain_sync(tmp_path): ...  # Review Focus 1
    # edit the summary in the chat file; sync -> no call, page unchanged; regenerate([topic])
    # -> the page cites the edited text's chat and the fake saw the edited body; sync -> no commit
def test_page_failures_are_in_the_details(tmp_path): ...
def test_regenerate_unknown_topic_is_an_error_before_any_call(tmp_path): ...
def test_relabel_rewrites_only_the_topics_line_and_rebuilds_pages(tmp_path): ...
def test_delete_removes_the_chat_file_and_the_next_sync_rebuilds_the_page(tmp_path): ...
def test_delete_refuses_a_folder_inside_another_repo(tmp_path): ...
def test_delete_with_an_unreadable_file_of_the_chat_fails(tmp_path): ...
def test_grown_chat_keeps_its_split_label(tmp_path): ...
def test_relabel_keeps_split_labels_and_skips_old_versions(tmp_path): ...

# tests/test_wiki_repo.py
def test_commit_all_includes_pages_page_data_and_schema_files(tmp_path): ...
```

  `tests/test_sink_wiki.py:90` prüft das genaue `finish`-Ergebnis und bekommt die neuen
  Schlüssel.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_sink_wiki.py tests/test_wiki_repo.py -v`
Expected: FAIL

- [ ] **Step 3: Implement** the interfaces.

- [ ] **Step 4: Run the full suite**

Run: `pytest -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add spine/ tests/
git commit -m "feat(wiki): pages in every wiki run; regenerate, relabel and delete"
```

---

### Task 9: Konfiguration, CLI und Docs

**Files:**
- Modify: `spine/config.py`, `spine/cli.py` (`_prepare_wiki`, `SINK_BUILDERS["wiki"]`,
  `_cmd_sync`, neuer Befehl `wiki`), `spine/sink/__init__.py`
- Modify: `docs/wiki.md`, `docs/architecture.md`, `docs/deleting.md`, `README.md`,
  `spine.toml.example`
- Test: `tests/test_config.py`, `tests/test_cli.py`

**Interfaces:**
- Consumes: `WikiSink` (Task 8), `PageRules`, `load_page_template`, `load_wiki_prompt`,
  `DEFAULT_PAGE_TEMPLATE`, `DEFAULT_PAGE_PROMPT`, `DEFAULT_SPLIT_PROMPT`, `PageTemplateError`,
  `PromptFileError`
- Produces (in `spine/config.py`):
  - `_SINK_KEYS` bekommt `page_template`, `page_prompt`, `split_prompt` (Pfade, verankert wie
    `repo`) und `page_batch_tokens`, `split_tokens`, `related_limit`, `related_min_shared`,
    `split_excerpt_chars`.
  - `SinkConfig.page_template`, `page_prompt`, `split_prompt: str | None = None` und
    `page_rules: dict` (nur die angegebenen Werte, unter den Namen von `PageRules`:
    `page_batch_tokens` → `batch_tokens`).
  - Fehler, wörtlich: `f"[[sink]] {name!r}: {key} must be a positive integer"` und
    `f"[[sink]] {name!r}: {key} must be a non-empty string"`.
  - Die neuen Schlüssel an einem anderen Provider ergeben die bestehende Meldung
    `only provider 'wiki' takes …`.
- Produces (in `spine/cli.py`):
  - `_prepare_wiki` lädt zusätzlich, je mit eigener Meldung und rc 2 für diesen Sink:
    - die Seitenvorlage (`f"sink {name!r}: the page template {path!r} cannot be read ({reason})"`,
      `f"sink {name!r}: the page template is invalid: {exc}"`);
    - den Seiten-Prompt und den Split-Prompt (`… the page prompt …`, `… the split prompt …`).
  - Mit `[enrich]` baut es `args.wiki_client = _build_llm_client(cfg.enrich)` und setzt
    `language` und `chars_per_token` aus `[enrich]`. `args.wiki_progress = print`. Vorher prüft es
    den Provider wie `_enrich_setup`; ein unbekannter ergibt
    `f"sink {name!r}: unknown LLM provider {provider!r}; valid: …"` statt eines `KeyError`.
  - `SINK_BUILDERS["wiki"]` reicht all das an `WikiSink` weiter; ohne die Werte (etwa beim Bau
    für `spine delete`) gelten die Vorgaben.
  - `_cmd_sync`: Gibt es in `finish_details` den Schlüssel `page_failures`, nimmt der Befehl ihn
    heraus. Er druckt je Eintrag `PAGE FAILED {entry}`, danach die Zeile `finish:` mit den
    übrigen Werten, und endet mit rc 2.
  - **Neuer Befehl `spine wiki`** mit den Unterbefehlen:
    - `regen [TOPIC ...] [--all] [--sink NAME]`;
    - `relabel [--sink NAME]`.

    Beide gehen so vor:
    1. Ohne Wiki-Sink: `f"wiki: no [[sink]] with provider 'wiki' in spine.toml"`, rc 2.
    2. Ohne `[enrich]`: `"wiki: needs [enrich] in spine.toml (the pages are written by the LLM)"`,
       rc 2.
    3. Sie bauen die Wiki wie `sync` (`_resolve_one_sink`, `_prepare_wiki`).
    4. `regen` braucht Themen oder `--all`, nicht beides; sonst
       `"wiki regen: name topics or pass --all"`. Ein `ValueError` aus `regenerate` wird zu
       `f"wiki regen: {exc}"`, rc 2.
    5. Ein `WikiRepoError` oder `TopicsFileError` aus `regenerate`/`relabel` wird zu
       `FINISH FAILED: {exc}` und rc 2, nie zu einem Traceback.
    6. `relabel` druckt zuerst `relabel: relabeled=… unchanged=… skipped=…`.
    7. Danach drucken beide `PAGE FAILED …` und `finish: …` wie `sync`.
    8. rc 0, bei Seitenfehlern rc 2.

    Der Lauf steht im Laufprotokoll unter dem Befehl `wiki`.
  - `spine delete` listet die Wiki jetzt ohne „(cannot delete)“; das ergibt sich aus `delete()`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_config.py
def test_wiki_page_keys_parse_and_anchor(tmp_path): ...
def test_wiki_page_rule_errors(tmp_path): ...          # split_tokens = 0, page_prompt = ""
def test_page_keys_on_another_provider_are_an_error(tmp_path): ...

# tests/test_cli.py  (monkeypatch spine.cli._build_llm_client -> FakeChatClient)
def test_cli_sync_writes_pages_and_prints_finish(tmp_path, monkeypatch, capsys): ...
def test_cli_sync_prints_page_failed_and_returns_2(tmp_path, monkeypatch, capsys): ...
def test_cli_wiki_regen_all_and_one_topic(tmp_path, monkeypatch, capsys): ...
def test_cli_wiki_regen_unknown_topic_is_rc2(tmp_path, monkeypatch, capsys): ...
def test_cli_wiki_regen_needs_topics_or_all(tmp_path, capsys): ...
def test_cli_wiki_without_enrich_is_rc2(tmp_path, capsys): ...
def test_cli_wiki_relabel_prints_counts(tmp_path, monkeypatch, capsys): ...
def test_cli_bad_page_template_or_prompt_skips_the_wiki(tmp_path, capsys): ...
def test_cli_delete_lists_the_wiki_as_deletable(tmp_path, capsys): ...   # replaces the M2 "cannot delete" test
```

  `test_example_config_loads_with_every_commented_key_enabled` deckt die neuen Schlüssel mit ab.
  Bestehende Tests, die sich ändern:
  - `tests/test_cli.py:1645-1669` befördert ein Thema und braucht jetzt ein gepatchtes
    `_build_llm_client`, sonst ginge ein echter HTTP-Aufruf hinaus;
  - `tests/test_cli.py:1796` erwartet „(cannot delete)“ und wird ersetzt.

```python
def test_cli_wiki_regen_repo_error_is_finish_failed(tmp_path, monkeypatch, capsys): ...
def test_cli_wiki_unknown_llm_provider_is_rc2(tmp_path, capsys): ...
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_config.py tests/test_cli.py -v`
Expected: FAIL

- [ ] **Step 3: Implement** the interfaces. Die Docs:
  - `docs/wiki.md` beschreibt:
    - die Seiten: Aufbau, wann sie geschrieben, gefaltet und neu erzeugt werden, das JSON
      daneben;
    - Bearbeiten: korrigiert wird an der Zusammenfassung, dann `spine wiki regen`;
    - eigene Seiten in `notes/` und `see_also`;
    - Aufteilen und offene Tiefe;
    - `spine wiki regen` und `relabel`, mit Kosten-Hinweis;
    - die neuen Schwellen mit Vorgaben in der Tabelle;
    - das Löschen;
    - `SCHEMA.md`, `wiki-schema.toml` und Jahreslisten;
    - das Lesen über den knowledge-proxy, mit einem Beispielblock `[sources.wiki]`
      (`type = "wiki"`, `repo_url`, `web_url`, `trust = "conversational"`, nur lesen);
    - „Not yet (M3b)“.
  - `docs/deleting.md`: Die Wiki löscht jetzt.
  - `docs/architecture.md`: der Seiten-Schritt im Sink-Pfad.
  - `README.md`: Komponenten.
  - `spine.toml.example`: die neuen Schlüssel auskommentiert.

- [ ] **Step 4: Run the full suite**

Run: `pytest -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add spine/ tests/ docs/ README.md spine.toml.example
git commit -m "feat(cli): wiki pages in sync; spine wiki regen and relabel"
```

---

### Task 10: Tor von M3a gegen echte Daten

Keine neue Produktivlogik. Nachweis des Tors aus Spec §5.9, Zeile M3, soweit es ohne Forgejo
geht:
- Der Stand stimmt.
- Quellenlinks führen zum richtigen Chat.
- Eine bearbeitete Zusammenfassung fließt ein und überlebt einen Lauf ohne Chat-Änderung.

Dazu kommen das Fortschreiben, das Neuerzeugen in seinen Fällen, das Aufteilen von
`ai/hermes-agent`, Löschen, Relabel und `kp validate`.

Den Lauf führt der Controller durch:
- `$W = ~/m1-gate`. Die Pipeline läuft aus dem Worktree mit `PYTHONPATH=$WT`; prüfen, dass
  `spine.__file__` `.claude/worktrees/` enthält.
- `export SSL_CERT_FILE=/etc/ssl/cert.pem`.
- Lange Läufe gehen mit `nohup` in ein Log, und der Controller wartet auf ihr Ende.
- Hilfsskripte liegen in `$W`, nicht im Repo. Der `api_key` wird nie ausgegeben.

Was nur der Nutzer beurteilen kann (Step 9), bereitet der Controller als Datei vor.

- [ ] **Step 1: Full suite green**

Run: `pytest -q`
Expected: PASS

- [ ] **Step 2: SSOT, Wiki und Konfiguration**

```bash
sqlite3 "$W/m2b.db" ".backup '$W/m3.db'"
git clone -q --no-hardlinks "$W/wiki2" "$W/wiki3" && git -C "$W/wiki3" remote remove origin
cp "$W/wiki2/_meta/topics.toml" "$W/wiki3/_meta/topics.toml"
grep -q '"homelab/hermes"' "$W/wiki3/_meta/topics.toml"
```

`_meta/topics.toml` ist in `wiki2` nie committet worden (spine committet es nie); ohne die Kopie
liefe das Tor ohne die drei Korrekturen.

`$W/m3.toml` entsteht per Heredoc aus `$W/m2b.toml` (`chmod 600`, `api_key` aus
`$W/.llm-token`). Darin stehen `db = "m3.db"`, `[enrich]` wie in M2 und ein `[[sink]]` mit
`name = "wiki"`, `provider = "wiki"` und `repo = "wiki3"`. Alle Schwellen bleiben auf den Vorgaben.

- [ ] **Step 3: Chats für das Fortschreiben zurückhalten**

`$W/hold.py` verschiebt die Chat-Dateien der Chats aus `$W/w5.ids` (September, 26) nach
`$W/held/`. Dazu kommt ein Chat aus `$W/w3.ids` (Juli), der auf einem Thema mit Seite liegt, nach
`$W/held-late/`. Danach `git -C "$W/wiki3" commit -qam "gate: hold back"`.

- [ ] **Step 4: Backfill**

```bash
nohup env PYTHONPATH="$WT" SSL_CERT_FILE=/etc/ssl/cert.pem python3 -u -m spine wiki regen --all --config "$W/m3.toml" > "$W/regen-all.log" 2>&1 &
```

Expected:
- `finish:` mit `pages` gleich der Zahl der beförderten Themen;
- `pages_failed=0` (sonst einmal `spine wiki regen` mit den gescheiterten Themen);
- `splits` ≥ 1 (`ai/hermes-agent`). Bleibt die Seite unter `split_tokens`, folgt ein Lauf mit
  `split_tokens = 2000` in einer Kopie `m3s.toml`, damit das Aufteilen gegen echte Daten geprüft
  ist. Die Abweichung wird festgehalten.

Festhalten: Aufrufe, Tokens und Dauer aus der Zeile `finish:`.

- [ ] **Step 5: Prüfskript**

`$W/m3check.py` liest `wiki3` und schreibt `$W/m3check.md`:
- je Seite `validate_page`, Zahl der Quellen, Aussagen und Abschnitte, Größe in Tokens;
- jede Quellenmarke und jeder Quellenlink zeigt auf eine vorhandene Chat-Datei, die unter den
  Quellen der Seite steht;
- 15 zufällige Aussagen mit Quelle (`random.Random(20261113)`), je Aussage mit Titel und
  Zusammenfassung des zitierten Chats, als Stichprobe für den Nutzer in `$W/m3sample.md`.

Dazu im Checkout des Proxys:

```bash
cd ~/PycharmProjects/knowledge-proxy && uv run kp validate "$W/wiki3"
```

Expected: 0 Fehler. Warnungen werden gezählt und festgehalten.

- [ ] **Step 6: Fortschreiben und später Chat**

Die Dateien aus `$W/held/` gehen zurück nach `wiki3`. Danach
`spine sync --sink wiki --config "$W/m3.toml"` nach `$W/sync-fold.log`. Die Anreicherungen in
`m3.db` sind Version 2 und damit veraltet, also wartet jeder Chat (`deferred`). `finish` läuft
trotzdem über die Arbeitskopie.

Expected:
- `pages_folded` > 0 und `pages_rebuilt` = 0, außer bei Seiten, die neu befördert werden, und
  bei Elternseiten neu beförderter Unterthemen (`source removed`);
- jede gefaltete Seite hat die September-Chats unter ihren Quellen.

Dann geht die Datei aus `$W/held-late/` zurück, und es folgt ein weiterer `sync`. Expected: Die
Seiten dieses Chats werden mit `late chat` neu erzeugt (`review.md` → `Pages written`).

- [ ] **Step 7: Bearbeitete Zusammenfassung**

In einer Chat-Datei einer kleinen Seite wird ein unverwechselbarer Satz in die Zusammenfassung
geschrieben. Danach:
- `spine sync --sink wiki`. Expected: kein LLM-Aufruf, `committed=True` nur für die Bearbeitung
  selbst; die Seite ist unverändert.
- `spine wiki regen <thema>`. Expected: Die Seite gibt den Inhalt des Satzes wieder (grep oder
  Durchsicht).
- `spine sync --sink wiki` noch einmal. Expected: `committed=False`; Chat-Datei und Seite sind
  unverändert.

- [ ] **Step 8: Löschen und Relabel**

- **Löschen:** `spine delete <id> --yes --config "$W/m3.toml"` für einen Chat einer Seite. Dann
  `spine sync --sink wiki`. Expected:
  - die Chat-Datei ist weg und committet;
  - die Seite ist mit `source removed` neu erzeugt;
  - kein Link und keine Marke auf den Chat bleibt (grep über `pages/` und `_meta/pages/`).
- **Relabel:** `nohup … spine enrich --all $(cat "$W"/w[1-5].ids) --config "$W/m3.toml"` nach
  `$W/enrich-all.log`. Die IDs begrenzen den Lauf auf die 350 Chats der Wiki; ohne sie liefe er
  über alle 736 der SSOT.
  Danach `spine wiki relabel` nach `$W/relabel.log` und dann `spine sync --sink wiki`. Expected:
  - die Zeile `relabel:` nennt die geänderten Dateien;
  - betroffene Seiten werden neu erzeugt;
  - der `sync` danach liefert alle Chats aus, schreibt aber keine Chat-Datei neu
    (`chats_rewritten=0`).

  `m3check.py` vergleicht die Themen vorher und nachher (Zahl der Seiten und Kandidaten, die
  größte Seite). Danach laufen `m3check.py` und `kp validate` noch einmal.

- [ ] **Step 9: Durchsicht mit dem Nutzer**

Der Nutzer liest `README.md`, `ai/hermes-agent` mit seinen Unterseiten, eine Garten- oder
Backseite und eine kleine Seite sowie `$W/m3sample.md`. Die Fragen:
- „Stimmt der Stand?“
- „Führen die Links zum richtigen Chat?“
- „Taugt die Aufteilung?“

Festhalten: das Urteil und gewünschte Nachschärfungen (Prompt, Schwellen).

- [ ] **Step 10: Ergebnisse festhalten**

Die Ergebnisse kommen unter diesen Task: Ablauf, Zahlen, Kosten, Befunde, Abweichungen. In Spec
§5.9 wird das Tor von M3a vermerkt.

- [ ] **Step 11: Commit**

```bash
git add docs/superpowers/specs/2026-11-10-v2-wiki-team-app-design.md docs/superpowers/plans/2026-11-12-v2-m3a-themenseiten.md
git commit -m "docs(spec): Tor von M3a gegen echte Daten"
```

**Ergebnis (2026-11-13): Tor bestanden.** Die automatischen Teile liefen in der Nacht, das Urteil des Nutzers (Step 9) kam am selben Tag.

**Ablauf.** `$W = ~/m1-gate`, SSOT-Kopie `m3.db` (aus `m2b.db`), Test-Wiki `wiki3` (Klon von `wiki2` mit den drei Korrekturen in `topics.toml`), gehostetes LLM wie in M2. Die LLM-Läufe liefen aus einer festen Kopie des Codes (`git archive` von 38c8aca, nach der Korrekturrunde von 8b13910), damit Commits der laufenden Umsetzung keinen Lauf mittendrin verändern.

| Schritt | Ergebnis | Aufrufe | Input / Output |
|---|---|---|---|
| 4 Backfill (`max_output_tokens` 8192) | 36 von 38 Seiten; `homelab/podman` in 5 Unterseiten geteilt; gescheitert: `ai/hermes-agent` und `homelab/apple-container` (Ausgabe abgeschnitten), `ai/llm-wiki` (Timeout) | 54 | 608K / 174K |
| Fortsetzen mit der Korrektur 8b13910 | `homelab/apple-container` nach abgeschnittenem Falten in 4 Unterseiten geteilt; `ai/hermes-agent` und `ai/llm-wiki` schon innerhalb eines Stapels abgeschnitten | 11 | 177K / 51K |
| Fortsetzen mit `max_output_tokens` 16384 | `ai/hermes-agent` in 6, `ai/llm-wiki` in 5 Unterseiten geteilt; 55 Seiten, 0 gescheitert | 25 | 393K / 131K |
| 6 Fortschreiben (26 September-Chats) | 18 Seiten gefaltet, 10 neu, 5 neu erzeugt, 4 Aufteilungen; 65 Seiten | 47 | 417K / 177K |
| 6 später Chat (ein Juli-Chat) | genau `ai/openwebui` und `homelab/podman` mit `late chat` neu erzeugt | 2 | 18K / 6K |
| 7 bearbeitete Zusammenfassung | siehe unten: bestanden | 1 | 4K / 2K |
| 8 Löschen | Chat-Datei entfernt und committet, Seite mit `source removed` neu erzeugt, kein Verweis bleibt | 1 | 4K / 2K |
| 8 Relabel (nach `enrich --all` über 349 Chats, 5,6M / 0,5M, 48 min) | 288 Chat-Dateien neu gelabelt, 61 unverändert; 75 Seiten (17 neu, 56 neu erzeugt, 7 gelöscht), 4 Aufteilungen; Kandidaten 327 → 90 | 109 | 1,34M / 388K |

**Tor-Kriterium „bearbeitete Zusammenfassung fließt ein und überlebt“:** In `chats/2026/claude-chat-62bbd17b.md` wurde von Hand ein Satz ergänzt (Kübel K-4711). `spine sync` danach: kein LLM-Aufruf, Seite unverändert. `spine wiki regen garden/blueberries`: Die Seite gibt den Satz wieder, mit Link auf genau diese Chat-Datei. `spine sync` danach: kein Aufruf, `committed=False`, Chat-Datei und Seite byte-gleich. Die Bearbeitung überstand auch Löschen und Relabel.

**Prüfungen am Ende:** `m3check.py`: 75 Seiten, 0 Befunde (jede Quellenmarke und jeder Link zeigt auf eine vorhandene Chat-Datei unter den Quellen der Seite), 1364 Aussagen. `kp validate`: 0 Fehler, 4 Warnungen (Platzhalter wie `<wan-port>` und `TODO` im Text von Zusammenfassungen). Ein `sync` nach dem Relabel lieferte alle 349 Chats aus, schrieb keine Chat-Datei neu und machte keinen Commit. Seiten nach Tiefe: 30 mit zwei Segmenten, 34 mit drei, 11 mit vier.

**Befunde:**
- **Zu große Seiten.** Mit den Vorgaben (`split_tokens` 4000, `page_batch_tokens` 20000) und `[enrich] max_output_tokens` 8192 kann schon ein Stapel eine Seite über die Ausgabegrenze treiben, bevor das Aufteilen greift. Das Abschlussreview hatte dazu die Lücke gefunden, dass eine abgeschnittene Seite nie geteilt wurde (behoben in 8b13910: geteilt wird nach dem gespeicherten Inhalt, auch nach einem Fehlschlag). Für große Themen braucht es zusätzlich `max_output_tokens` 16384; `docs/wiki.md` nennt die Faustregel (`split_tokens` etwa ein Drittel von `max_output_tokens`). Offen: Ein Thema, dessen erster Stapel schon abgeschnitten wird, hat noch keine Daten und wird nicht geteilt.
- **Kosten der Aufteilung.** Ein Lauf mit 26 neuen Chats kostete 47 Aufrufe, vor allem durch Aufteilungen und die Neuerzeugungen, die sie auslösen. Im Wochenbetrieb mit 10–15 Chats und bereits aufgeteilten Themen ist weniger zu erwarten; das zeigt erst M4 im Betrieb.
- **Relabel räumt auf:** Die Kandidaten fielen von 327 auf 90, weil die frühen Chats ohne Vokabular angereichert waren.
- Die Stichprobe für den Nutzer liegt in `$W/m3sample.md` (15 Aussagen mit ihren Quellen).

**Urteil des Nutzers (Step 9, 2026-11-13): bestanden.** Wörtlich: „Als erste Version ganz ansehnlich. Ich denke, langfristig kann man es noch optimieren, aber erstmal passt es.“ Stand, Links und Aufteilung taugen für die erste Version; langfristig optimierbar. Konkrete Nachschärfungen an Prompt oder Schwellen wurden nicht verlangt.

**Abweichungen vom Plan:**
- Die LLM-Läufe liefen aus einer festen Kopie des Codes statt aus dem Worktree (Grund oben).
- `max_output_tokens` wurde für die Fortsetzung auf 16384 gesetzt (Befund oben).
- Der Backfill fand den Fehler „abgeschnittene Seite wird nie geteilt“ auf echten Daten; die Korrektur kam mit dem Abschlussreview (8b13910).
