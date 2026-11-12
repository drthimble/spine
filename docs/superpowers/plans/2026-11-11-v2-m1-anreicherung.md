# V2 M1: Anreicherung ersetzt den Tagger – Implementierungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ein LLM-Aufruf pro Chat liefert Titel, Bereiche, Themen, Zusammenfassung, Entscheidungen,
Zustandsänderungen, Verworfenes, offene Fragen und harte Fakten (Spec §5.2). Er ersetzt `spine tag`,
den `[tagger]`-Block und `spine/tagger/`. Die Sinks warten auf eine aktuelle Anreicherung statt auf
gesetzte Tags, und Hindsight bekommt die Bereiche als Tags.

**Architecture:** Neues Paket `spine/enrich/` mit Bereichsliste, Ergebnis-Schema samt
handgeschriebener Prüfung, einem LLM-Adapter mit Registry (`LLM_PROVIDERS`, erster Adapter:
OpenAI-kompatibles `/chat/completions`), dem `Enricher` (jüngster Zweig, Prompt, Wiederholung,
Aufteilen und Zusammenführen langer Chats) und dem `EnrichRunner`. Das Ergebnis liegt je Chat in
einer Tabelle `enrichments` der SSOT-Datei, mit `content_fingerprint` und `enrich_version`; es
gehört nicht in den Export. Im Sink-Pfad ersetzt die Vorbedingung `EnrichmentCurrent` das heutige
`TagsSettled`. Wartende Chats bleiben wie in M0 auf der Wiederholliste (`sink_failures`).

**Tech Stack:** Python ≥ 3.11, nur Standardbibliothek (`sqlite3`, `urllib`, `json`, `re`), pytest.

**Spec:** `docs/superpowers/specs/2026-11-10-v2-wiki-team-app-design.md` (M1 in §5.9; Anreicherung
§5.1; Schema §5.2; Bereiche §5.3; Sinks §5.4; Nicht-LLM-Modus §5.6; Export §5.8; Entwicklung §5.10).
Die Entscheidungen unten sind dort mit diesem Plan nachgetragen.

**Arbeitszweig:** `v2/enrichment`, abgezweigt von `v2/develop`, in eigenem Worktree. Zurück nach
`v2/develop` erst nach dem Abschluss-Review.

## Entscheidungen des Nutzers (2026-11-11)

- **Keine fortlaufende Nummer der Anreicherung.** Ein erweiterter Chat bringt neue Events mit und
  geht damit ohnehin neu durch. Ein Chat, dessen Anreicherung beim Sync noch nicht aktuell ist,
  wartet dauerhaft wie in M0 auf der Wiederholliste (`sink_failures`); `enqueue` aus T bleibt.
  Doppelt zustellen schadet nicht. Nach einer Neu-Anreicherung ohne Chat-Änderung (`enrich --all`,
  geänderte Bereichsliste) lädt der Nutzer ausdrücklich neu hoch: `spine sync --replay --sink NAME`.
  Verworfen:
  - eine append-only-Tabelle `changes` mit zweitem Cursor je Sink (eine Tabelle nur für
    Vorübergehendes, die der Nutzer nicht will);
  - eine Spalte `seq` in `enrichments` mit zweitem Cursor (löst nur den seltenen Fall
    „Neu-Anreicherung ohne Chat-Änderung“, den ein Replay genauso abdeckt).
- **Speicher:** eine Tabelle `enrichments`, eine Zeile je Chat, das geprüfte Ergebnis als JSON.
  Titel, Bereiche und Themen liest der Code aus dem JSON. Verworfen: eigene Spalten neben dem JSON
  (doppelt gespeichert), normalisierte Tabellen wie heute `document_tags` (mehr SQL, für 736 Zeilen
  ohne Nutzen), Dateien neben der Datenbank (keine Transaktion mit der SSOT).
- **Kein Themen-Vokabular in M1.** Die Anreicherung liefert nur Roh-Labels. Ob sich Themen
  einpendeln, wird nach M2 gemessen, wenn die Wiki das Vokabular liefert; M1 hält die
  Label-Verteilung als Ausgangswert fest. `topics[].known` kommt mit dem Vokabular in M2.
- **Lange Chats:** Aufteilen und Zusammenführen oberhalb einer konfigurierbaren Schwelle
  (`max_input_tokens`), wie in der Spec.
- **Sprache:** konfigurierbar (`[enrich] language`), Standard `"German"`.
- **Endpunkt:** das gehostete LLM hinter LiteLLM. URL, Modell und Kontextgröße hält der Spike
  (Task 1) fest.
- **Tor wie in der Spec:** Lauf 1 über die 40 neuesten Chats, Lauf 2 über die letzten zwei Monate
  der SSOT-Kopie (Stand 10.09., also ab 2026-07-10: 110 Chats, ~1,3 Mio. geschätzte Tokens), dazu
  die zwei längsten Chats für Aufteilen und Zusammenführen. Stichprobe: 50 Zusammenfassungen.

## Weitere Festlegungen (von Claude; beim Lesen prüfen)

- Eine geänderte Bereichsliste macht Anreicherungen nicht veraltet. Neu angereichert wird
  ausdrücklich (`spine enrich --all`, auf Wunsch mit `--since` oder einzelnen IDs), danach folgt das
  Replay.
- Ein Sink-Filter `tags = [...]` muss Bereiche aus der Bereichsliste nennen; ein unbekannter Bereich
  ist ein Konfigurationsfehler dieses Sinks. Sonst schlösse etwa ein altes `tags = ["Medical"]` still
  alles aus. Die Schlüssel heißen weiter `tags` und `include_untagged`, weil die Bereiche als
  Hindsight-Tags ankommen.
- Prüfen statt raten: Unbekannte Schlüssel in der LLM-Antwort werden verworfen. Falsche Typen,
  unbekannte Bereiche und Themen außerhalb der Bereichsliste gelten als ungültig. Darauf folgt genau
  eine Reparatur-Runde mit der Fehlermeldung. `finish_reason = "length"` scheitert sofort, weil eine
  Wiederholung am abgeschnittenen Output nichts ändert.
- Die Bereiche der Themen werden in `areas` ergänzt; ein Chat mit dem Thema `ai/hindsight` trägt
  also auch den Bereich `ai`.
- Tokens werden ohne Tokenizer geschätzt: Zeichen / 3 (vorsichtig; der Spike misst das echte
  Verhältnis).
- `extra_body` (TOML-Tabelle) geht unverändert in jeden Request und gewinnt gegen die Standardfelder.
  Darüber laufen Endpunkt-Eigenheiten wie `chat_template_kwargs` oder ein anderes `response_format`.
- `[tagger]`, `spine tag`, `--tag` und `tags.txt.example` entfallen ohne eigene Fehlermeldung:
  `[tagger]` ist dann ein unbekannter Schlüssel (rc 2), `spine tag` ein unbekannter Befehl.

## Global Constraints

- Der Kern bleibt ohne Zusatzpakete: kein `jsonschema`, kein Tokenizer.
- `events` bleibt unverändert. Die Anreicherung liegt in einer eigenen Tabelle der SSOT-Datei und
  gehört nicht in den V2-Export (§5.8: „Die Anreicherung gehört nicht in den Export“).
- Keine Migrations-Shims und keine Migrationshinweise im Repo.
- Laut scheitern statt still ignorieren: Ungültige oder nicht erfüllbare Konfiguration ergibt eine
  klare Meldung und rc 2, nie einen Traceback.
- Nicht-LLM-Modus (§5.6): Ohne `[enrich]` läuft keine Anreicherung; Hindsight und radar liefern
  sofort. Ein Sink, der eine Anreicherung voraussetzt, meldet das beim Start von `sync`/`run`
  (rc 2, wird übersprungen, die anderen Sinks laufen). `ingest`, `import` und `delete` blockiert das
  nicht.
- „Ein Aufruf pro Chat, ganzer Chat, ein Modell“ (§5.1), auf dem Zweig mit dem jüngsten Blatt;
  oberhalb der Schwelle ein Aufruf je Teil plus ein Zusammenführungs-Aufruf.
- Aktuell ist eine Anreicherung, wenn `content_fingerprint` und `enrich_version` passen; ein
  Modellwechsel macht sie nicht veraltet (§5.1).
- Struktur immer Englisch (JSON-Schlüssel, Slugs); aller Fließtext in `[enrich] language`.
  `summary`: „Prose, 150-400 words, chronological within the chat“; Zielgröße 1–2k Tokens pro Chat
  (§5.2).
- Der Inhalt des Hindsight-Renderings bleibt bitgleich; nur die Tags kommen jetzt aus den Bereichen.
- Code-Kommentare und die englischen Docs (`README.md`, `docs/architecture.md`, `docs/extending.md`,
  `spine.toml.example`) auf Englisch; jede Aufgabe aktualisiert die Docs, die sie betrifft.
- V2 läuft nur auf dem Laptop, mit SSOT-Kopien und nur in eigene Test-Banken (§5.10).

## Review Focus

1. **Ein Chat wächst, nachdem er angereichert und zugestellt wurde.** Erwartung: Der nächste
   `sync` stellt Hindsight nichts zu und parkt den Chat. Nach `spine enrich` liefert der folgende
   `sync` den gewachsenen Chat mit den neuen Bereichen; `run --enrich` erledigt beides in einem
   Lauf. → Tests in Task 7 und Task 8.
2. **Das LLM antwortet mit kaputtem JSON, einem unbekannten Bereich oder abgeschnittenem Output.**
   Erwartung: höchstens eine Reparatur (bei `length` keine). Danach gilt der Chat als gescheitert
   und wird gemeldet, mit rc 2; die anderen Chats laufen weiter, der nächste Lauf versucht ihn
   erneut. Die Tokens der gescheiterten Versuche zählen zu den Kosten. → Tests in Task 5 und Task 6.
3. **Ein Chat liegt über der Schwelle, und ein einzelner Turn ist größer als ein Teil** (etwa ein
   riesiger Anhang). Erwartung: Teile an Turn-Grenzen, der übergroße Turn wird zerschnitten, jeder
   Teil hält das Budget ein, die Teile bleiben in Reihenfolge; danach ein Zusammenführungs-Aufruf.
   → Test in Task 5.
4. **Ein Sink-Filter nennt einen Bereich, den es nicht gibt** (altes `tags = ["Medical"]` nach dem
   Umstieg). Erwartung: Konfigurationsfehler für diesen Sink mit rc 2 und der Liste der Bereiche;
   die anderen Sinks laufen. → Test in Task 7.
5. **Die Bereichsliste fehlt oder ist ungültig** (bei `spine enrich`, `--enrich` und `sync` mit
   Filter). Erwartung: klare Meldung mit rc 2, kein Traceback; bisher bricht `spine tag` hier mit
   rc 1 ab. → Tests in Task 7 und Task 8.

## Dateien

| Datei | Aufgabe |
|---|---|
| `spine/enrich/areas.py` | Bereichsliste laden (ersetzt `spine/tagger/taxonomy.py`) |
| `spine/enrich/schema.py` | `ENRICH_VERSION`, `ENRICHMENT_PARTS`, Prüfung, `response_format` |
| `spine/enrich/llm.py` | `ChatClient`, `OpenAIChatClient`, `FakeChatClient`, `LLM_PROVIDERS` |
| `spine/enrich/enricher.py` | jüngster Zweig, Prompt, Reparatur, Aufteilen und Zusammenführen |
| `spine/enrich/store.py` | Tabelle `enrichments`, `is_current` |
| `spine/enrich/runner.py` | `EnrichRunner`: welche Chats, Zählwerte, Kosten |
| `spine/log.py` | bekommt `content_fingerprint` (aus `spine/tagger/store.py`) |
| `spine/sink/preconditions.py` | `EnrichmentCurrent` ersetzt `TagsSettled` |
| `spine/sink/runner.py`, `spine/cli.py`, `spine/config.py`, `spine/delete.py` | Umstellung |
| `spine/tagger/`, `tags.txt.example`, `tests/test_tagger_*.py`, `tests/test_cli_tag_prune.py` | entfallen |

---

### Task 1: Spike gegen das gehostete LLM (mit dem Nutzer)

Den Spike führt der Controller mit dem Nutzer durch, kein Subagent. Ins Repo kommen nur die
Ergebnisse in diesem Plan. Er prüft das Risiko aus Spec §10 („JSON vom gehosteten LLM unzuverlässig“)
und liefert die Werte für `[enrich]` in Task 9. Der Token erscheint nie im Chat: Der Nutzer legt ihn
in `$W/.llm-token` ab und führt die Befehle im `!`-Modus aus.

- [x] **Step 1: Arbeitsordner**

```bash
export WT=<Worktree auf v2/enrichment>
export MAIN=/Users/me/PycharmProjects/knowledge-pipeline
export W=$HOME/m1-gate; mkdir -p "$W"; chmod 700 "$W"      # der Nutzer legt $W/.llm-token an
cp -p "$MAIN"/knowledge/spine-new.db* "$W/"
```

Der Nutzer nennt die Basis-URL (`$LLM`, endet auf `/v1`) und den Modellnamen (`$MODEL`).

- [x] **Step 2: Spike-Skript** `$W/spike.py`, außerhalb des Repos und nur mit der
  Standardbibliothek. Es läuft mit `PYTHONPATH=$WT` und prüft, dass `spine.__file__`
  `.claude/worktrees/` enthält. Das Skript rendert den jüngsten Zweig eines Chats aus
  `$W/spine-new.db` als `User: …` und `Assistant: …` und schickt ihn an `$LLM/chat/completions`. Der
  Payload enthält `model`, `temperature: 0`, `max_tokens: 8192`, eine Systemnachricht mit den
  Prompt-Regeln aus Task 5 (Entwurf) und `response_format` als `json_schema` nach §5.2. Je nach Probe
  kommt auf oberster Ebene `chat_template_kwargs: {"enable_thinking": false}` dazu. Ausgegeben werden
  HTTP-Status, `finish_reason`, `usage`, die Dauer und die ersten 300 Zeichen der Antwort.

- [x] **Step 3: Vier Proben**, das Ergebnis jeder Probe festhalten:
  - a) kleiner Chat `claude-chat:2a21698805195c577c94d3598c245269` mit `response_format` und
    `chat_template_kwargs`. Erwartet: 200, `finish_reason` `stop`, das JSON parst, kein `<think>`,
    kein `reasoning_content`.
  - b) wie a, ohne `chat_template_kwargs`: Kommt das Denken sonst ins JSON? Verschluckt LiteLLM den
    Schlüssel, sehen a und b gleich aus.
  - c) wie a, ohne `response_format`: Kommt das JSON auch nur über den Prompt sauber?
  - d) der größte Chat `claude-chat:be0ea724e8da352f2d6f157ac5f5cc29` (~216K geschätzte Tokens).
    Festhalten: `usage.prompt_tokens` im Verhältnis zur Zeichenzahl (das echte Verhältnis
    Zeichen/Token), die Dauer und die Ausgabe-Tokens pro Sekunde. Bei einem 400 die Meldung
    festhalten.

- [x] **Step 4: Werte festlegen und eintragen** (unter diesem Task):
  - Basis-URL und Modell, ohne Token;
  - Kontextgröße und echtes Verhältnis Zeichen/Token;
  - `extra_body`: das, was in Probe a das Denken abschaltet. Scheitert `response_format`, kommt
    `response_format = { type = "json_object" }` dazu, oder es fällt weg, wenn c sauber war;
  - `max_input_tokens` = (Kontext − 2 × `max_output_tokens` − 4096) × min(1, Verhältnis / 3).
    Die Reparatur-Runde schickt den Chat samt fehlerhafter Antwort noch einmal und erwartet eine
    neue Antwort. Ist das echte Verhältnis kleiner als 3, unterschätzt die Schätzung Zeichen / 3
    die Tokens;
  - `timeout` ≥ 2 × die Dauer von Probe d.

  **Abbruch:** Kommt weder in a noch in c gültiges JSON, oder lässt sich das Denken nicht
  abschalten, entscheidet der Nutzer vor Task 2 über Modell oder Endpunkt.

- [x] **Step 5: Commit**

```bash
git add docs/superpowers/plans/2026-11-11-v2-m1-anreicherung.md
git commit -m "docs(plan): M1-Spike gegen das gehostete LLM"
```

**Ergebnis (2026-11-11, Skript `$W/spike.py`, Prompt-Entwurf aus Task 5, Bereiche aus §5.3):**

| Probe | Chat | HTTP | `finish_reason` | Prompt / Ausgabe | Dauer | Befund |
|---|---|---|---|---|---|---|
| a | `2a216988…` (9.841 Zeichen) | 200 | `stop` | 2.255 / 672 | 2,7 s | JSON parst, alle 9 Schlüssel, kein `<think>`, kein `reasoning_content`, `reasoning_tokens` 0 |
| b | wie a, ohne `chat_template_kwargs` | 200 | `stop` | 2.291 / 5.035 | 20,1 s | Das Modell denkt (4.417 `reasoning_tokens`), aber nur in `reasoning_content`; das JSON in `content` parst trotzdem. LiteLLM reicht den Schlüssel also durch. |
| c | wie a, ohne `response_format` | 200 | `stop` | 2.255 / 454 | 2,2 s | JSON parst, aber `open_questions` fehlt: ohne `response_format` fehlen Schlüssel. |
| d | `be0ea724…` (648.086 Zeichen, 7 Zweige, 127 Turns im jüngsten) | 200 | `stop` | 159.203 / 2.427 | 18,0 s | JSON parst, kein Denken, Zusammenfassung 200 Wörter. Passt ganz in den Kontext. |

Festgelegte Werte für `[enrich]` (Task 9):
- `base_url = "https://litellm.example.com/v1"`, `model = "ExampleLLM"` (laut LiteLLM
  `/model/info`: `openai/Qwen` auf vLLM). Den Token liest die Config aus `$W/.llm-token`.
- Kontext: 262.144 Tokens (`max_input_tokens` in `/model/info`). Echtes Verhältnis Zeichen/Token:
  4,07 (größter Chat) bis 4,36 (kleiner Chat). Die Schätzung Zeichen / 3 überschätzt die Tokens
  also um etwa 35–45 % und bleibt damit vorsichtig.
- `extra_body = { chat_template_kwargs = { enable_thinking = false } }`. `response_format` bleibt der
  Standard (`json_schema`, strict), weil c ohne ihn einen Schlüssel verliert.
- `max_input_tokens = 241664` = (262.144 − 2 × 8.192 − 4.096) × min(1, 4,07 / 3). Der größte Chat
  (geschätzt 216K) passt damit ungeteilt; mit `max_input_tokens = 80000` (Task 9, Step 5) wird er
  dreigeteilt.
- `max_output_tokens = 8192` (Standard). Ohne Denken kamen höchstens 2.427 Ausgabe-Tokens.
- `timeout`: der Standard 900 s reicht (≥ 2 × 18 s); Reserve für Warteschlangen am geteilten
  Endpunkt.
- Laptop: Das python.org-Python 3.13 bringt keine CA-Liste mit
  (`CERTIFICATE_VERIFY_FAILED`, das Zertifikat ist Let's Encrypt). Läufe gegen den Endpunkt
  brauchen `SSL_CERT_FILE=/etc/ssl/cert.pem`. Das ist eine Eigenheit dieser Python-Installation,
  keine Aufgabe für den Code.

---

### Task 2: Bereichsliste und `[enrich]`-Konfiguration

**Files:**
- Create: `spine/enrich/__init__.py`, `spine/enrich/areas.py`, `areas.txt.example`
- Modify: `spine/config.py`, `spine.toml.example` (auskommentierter `[enrich]`-Block)
- Test: `tests/test_enrich_areas.py` (neu), `tests/test_config.py`

**Interfaces:**
- Produces (in `spine/enrich/areas.py`):
  - `AREA_SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")`
  - `@dataclass(frozen=True) class AreaList: names: tuple[str, ...]; prompt_block: str`
  - `class AreaListError(ValueError)`
  - `load_areas(path) -> AreaList`. Format wie heute `tags.txt`: eine Zeile je Bereich, optional
    `name: hint`; Leerzeilen und `#`-Zeilen zählen nicht. `prompt_block` ist `- name: hint` bzw.
    `- name` je Zeile. `OSError` und `UnicodeDecodeError` gehen unverändert nach oben. Fehler,
    wörtlich:
    - `f"{path}:{lineno}: area {name!r} is not a lowercase slug (a-z, 0-9, '-')"`
    - `f"{path}:{lineno}: duplicate area {name!r}"`
    - `f"{path}: no areas"`
- Produces (in `spine/config.py`):
  - `@dataclass(frozen=True) class EnrichConfig: base_url: str; model: str; areas: str; provider: str = "openai"; api_key: str | None = None; language: str = "German"; max_input_tokens: int = 100_000; max_output_tokens: int = 8192; timeout: float = 900.0; extra_body: dict = field(default_factory=dict)`
  - `Config.enrich: EnrichConfig | None = None`; `"enrich"` in `_TOP_LEVEL_KEYS`, die Schlüssel
    oben als `_ENRICH_KEYS`. `areas` wird wie heute `taxonomy` am Verzeichnis der Config-Datei
    verankert. `[tagger]` bleibt bis Task 8.
  - Fehler (`ConfigError`), wörtlich:
    - `"[enrich] must be a table"`
    - `f"[enrich] {key} must be a non-empty string"` für `base_url`, `model`, `areas`,
      `provider` und `language`
    - `"[enrich] api_key must be a string"`
    - `f"[enrich] {key} must be a positive integer"` für `max_input_tokens` und
      `max_output_tokens`
    - `"[enrich] timeout must be a positive number (seconds)"`
    - `"[enrich] extra_body must be a table"`
  - Der Provider wird hier nicht geprüft, sondern beim Bau des Clients (Task 8), wie bei den Sinks.

- [x] **Step 1: Write the failing tests**

```python
# tests/test_enrich_areas.py
def test_load_areas_reads_names_hints_and_skips_comments(tmp_path):
    p = tmp_path / "areas.txt"
    p.write_text("# areas\nhomelab: servers, network\n\nai\n", encoding="utf-8")
    a = load_areas(p)
    assert a.names == ("homelab", "ai")
    assert a.prompt_block == "- homelab: servers, network\n- ai"

def test_area_must_be_a_lowercase_slug(tmp_path): ...   # "Medical" -> AreaListError, message has ":1:" and "lowercase slug"
def test_duplicate_area_is_an_error(tmp_path): ...      # "ai\nai" -> ":2: duplicate area 'ai'"
def test_empty_area_list_is_an_error(tmp_path): ...     # only comments -> "no areas"
```

In `tests/test_config.py`:

```python
def test_enrich_block_parses_with_defaults(tmp_path):
    p = tmp_path / "spine.toml"
    p.write_text('[enrich]\nbase_url = "http://llm/v1"\nmodel = "m"\nareas = "areas.txt"\n',
                 encoding="utf-8")
    e = load_config(p).enrich
    assert (e.provider, e.language, e.max_input_tokens, e.max_output_tokens, e.timeout,
            e.extra_body) == ("openai", "German", 100_000, 8192, 900.0, {})
    assert e.areas == str(tmp_path / "areas.txt")

def test_enrich_extra_body_is_passed_through(tmp_path): ...       # extra_body = { chat_template_kwargs = { enable_thinking = false } }
def test_enrich_missing_model_is_an_error(tmp_path): ...          # "[enrich] model must be a non-empty string"
def test_enrich_rejects_bad_numbers(tmp_path): ...                # max_input_tokens = 0, max_output_tokens = true, timeout = -1
def test_enrich_unknown_key_is_an_error(tmp_path): ...            # max_chars = 4000 -> "[enrich]: unknown key(s): max_chars"
def test_sink_key_that_lands_in_enrich_is_an_error(tmp_path): ... # approval = "manual" after [enrich] -> unknown key
def test_no_enrich_block_means_none(tmp_path): ...
```

Bestehend anpassen: `test_unknown_top_level_key_is_an_error` erwartet jetzt
`"valid: author, db, enrich, knowledge, sink, tagger"`.

- [x] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_enrich_areas.py tests/test_config.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'spine.enrich'`)

- [x] **Step 3: Implement.** Den Parser von `load_areas` aus `spine/tagger/taxonomy.py`
  übernehmen; das Original bleibt bis Task 8. `areas.txt.example` zeigt den Aufbau mit den Bereichen
  aus §5.3 (`homelab`, `ai`, `garden`, `medai`, `baking`, je mit Hinweis). Der Kopf erklärt: ein
  Bereich je Zeile, Slug, optionaler Hinweis, etwa 8–12 Einträge, mehrere Bereiche je Chat erlaubt.
  `spine.toml.example` bekommt einen auskommentierten `[enrich]`-Block mit allen Schlüsseln und
  einem Kommentar je Schlüssel. Bei `max_input_tokens` steht: Kontext des Modells minus zweimal
  `max_output_tokens` (Reparatur-Runde) minus etwa 4K für den Prompt, geschätzt als Zeichen / 3;
  größere Chats werden aufgeteilt. Bei `extra_body` steht das Qwen-Beispiel
  `{ chat_template_kwargs = { enable_thinking = false } }`.

- [x] **Step 4: Run the tests to verify they pass**

Run: `pytest tests/test_enrich_areas.py tests/test_config.py -v`
Expected: PASS

- [x] **Step 5: Commit**

```bash
git add spine/enrich/ spine/config.py spine.toml.example areas.txt.example tests/test_enrich_areas.py tests/test_config.py
git commit -m "feat(enrich): area list and the [enrich] config block"
```

---

### Task 3: Ergebnis-Schema und Prüfung

**Files:**
- Create: `spine/enrich/schema.py`, `tests/enrich_helpers.py`
- Test: `tests/test_enrich_schema.py` (neu)

**Interfaces:**
- Consumes: `AreaList` (Task 2)
- Produces (in `spine/enrich/schema.py`):
  - `ENRICH_VERSION = 1`: bei jeder Änderung an Prompts oder Schema erhöhen; das macht jede
    Anreicherung veraltet.
  - `SCHEMA_VERSION = 1`
  - `ENRICHMENT_PARTS = frozenset({"areas", "topics", "summary"})`: die Namen, die Sinks in
    `requires`/`uses` verwenden dürfen; alle stammen aus demselben Aufruf.
  - `TOPIC_PATH = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*(?:/[a-z0-9]+(?:-[a-z0-9]+)*){1,2}$")`
  - `class ResultError(ValueError)`
  - `validate_result(data: object, areas: AreaList) -> dict`
  - `response_format(areas: AreaList) -> dict`: `{"type": "json_schema", "json_schema":
    {"name": "chat_enrichment", "strict": True, "schema": ...}}`. Das Schema ist ein Objekt mit
    allen Schlüsseln außer `schema_version`, alle `required`, `additionalProperties: false`.
    `areas.items` hat `enum: list(areas.names)`, `topics.items` ist `{raw: string, role: enum
    ["primary", "secondary"]}`, `supersedes` ist `["string", "null"]`, alle anderen Felder sind
    Strings. Wegen `strict` gilt das auch für jedes verschachtelte Objekt: alle Schlüssel in
    `required`, `additionalProperties: false`.
- Produces (in `tests/enrich_helpers.py`): `AREAS = AreaList(("ai", "homelab"), "- ai\n- homelab")`;
  `valid_result(**overrides) -> dict` liefert das Beispiel aus §5.2 mit `areas = ["ai"]`, ohne
  `known` und ohne `schema_version`.

Regeln von `validate_result`. Das Ergebnis hat die Schlüssel in dieser Reihenfolge:
`schema_version` (immer `SCHEMA_VERSION`), `title`, `areas`, `topics`, `summary`, `decisions`,
`state_changes`, `rejected`, `open_questions`, `hard_facts`.
- Kein Objekt → `"result: not a JSON object"`; ein fehlender Schlüssel → `f"{key}: missing"`.
  Unbekannte Schlüssel, auf oberster Ebene wie in Unterobjekten, werden verworfen. Ein
  `schema_version` vom LLM wird ignoriert.
- `title` und `summary`: Strings, nach `strip()` nicht leer → sonst `f"{key}: must be a non-empty string"`.
- `areas`: Liste von Strings aus `areas.names` → sonst `f"areas[{i}]: unknown area {a!r}"`;
  Doppelte fallen weg, die Reihenfolge bleibt.
- `topics`: Liste von Objekten `{raw, role}`. `raw` passt auf `TOPIC_PATH`, sonst
  `f"topics[{i}].raw: {raw!r} is not a lowercase slug path area/topic[/subtopic]"`. Sein erstes
  Segment ist ein Bereich, sonst `f"topics[{i}].raw: {segment!r} is not an area"`. `role` ist
  `"primary"` oder `"secondary"`, sonst `f"topics[{i}].role: must be 'primary' or 'secondary'"`.
  Bei gleichem `raw` gewinnt das erste. Danach werden die ersten Segmente aller Themen, die noch
  fehlen, hinten an `areas` angehängt.
- `decisions` `{topic, text, supersedes}`, `state_changes` `{topic, before, after}`, `rejected`
  `{topic, option, reason}`, `hard_facts` `{topic, kind, key, value}`: Listen von Objekten mit
  String-Feldern. `text` ist nicht leer, `supersedes` darf `None` sein. Ein `value` als Zahl
  (nicht `bool`) wird zu `str(value)`. Fehler: `f"{key}[{i}]: not an object"` bzw.
  `f"{key}[{i}].{field}: must be a string"` (bei `supersedes`: `"a string or null"`).
- `open_questions`: Liste von Strings, sonst `f"open_questions[{i}]: must be a string"`.
- Jeder andere Typfehler auf oberster Ebene → `f"{key}: must be a list"`.

- [x] **Step 1: Write the failing tests** in `tests/test_enrich_schema.py`

```python
def test_valid_result_is_normalised_in_schema_order():
    out = validate_result(valid_result(), AREAS)
    assert list(out) == ["schema_version", "title", "areas", "topics", "summary", "decisions",
                         "state_changes", "rejected", "open_questions", "hard_facts"]
    assert out["schema_version"] == SCHEMA_VERSION

def test_topic_areas_are_added_to_areas():
    data = valid_result(areas=["ai"], topics=[{"raw": "homelab/caddy", "role": "primary"}])
    assert validate_result(data, AREAS)["areas"] == ["ai", "homelab"]

def test_unknown_area_is_an_error(): ...              # areas=["medical"] -> match "areas\\[0\\]: unknown area 'medical'"
def test_topic_outside_the_area_list_is_an_error(): ... # raw "garden/tomatoes" -> "'garden' is not an area"
def test_topic_must_be_a_slug_path(): ...             # "AI/Topic Layer", "ai", "ai/a/b/c" each raise
def test_unknown_keys_are_dropped(): ...              # top-level "mood", topics[0]["known"] -> gone
def test_missing_key_and_wrong_types_raise(): ...     # no "summary"; decisions[0].text = 3; open_questions = "x"
def test_numeric_hard_fact_value_becomes_a_string(): ... # value 30009 -> "30009"; value True -> error
def test_duplicates_are_dropped(): ...                # areas ["ai","ai"], two topics with the same raw
def test_empty_areas_and_topics_are_valid(): ...      # a chat no area fits
def test_response_format_constrains_areas_and_roles():
    s = response_format(AREAS)["json_schema"]["schema"]
    assert s["properties"]["areas"]["items"]["enum"] == ["ai", "homelab"]
    assert s["additionalProperties"] is False and "schema_version" not in s["required"]
```

- [x] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_enrich_schema.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'spine.enrich.schema'`)

- [x] **Step 3: Implement** `spine/enrich/schema.py` by the rules above.

- [x] **Step 4: Run the tests to verify they pass**

Run: `pytest tests/test_enrich_schema.py -v`
Expected: PASS

- [x] **Step 5: Commit**

```bash
git add spine/enrich/schema.py tests/enrich_helpers.py tests/test_enrich_schema.py
git commit -m "feat(enrich): result schema with a hand-written validator"
```

---

### Task 4: LLM-Adapter

**Files:**
- Create: `spine/enrich/llm.py`
- Modify: `docs/extending.md` (neuer Abschnitt „Adding an LLM provider“)
- Test: `tests/test_enrich_llm.py` (neu)

**Interfaces:**
- Consumes: `EnrichConfig` (Task 2)
- Produces (in `spine/enrich/llm.py`):
  - `@dataclass(frozen=True) class Completion: content: str; finish_reason: str | None; input_tokens: int | None; output_tokens: int | None`
  - `class ChatClient(Protocol): model: str; def complete(self, messages: list[dict], response_format: dict | None) -> Completion: ...`
  - `class OpenAIChatClient`: `__init__(self, base_url: str, model: str, *, api_key: str | None = None, timeout: float = 900.0, max_output_tokens: int = 8192, extra_body: dict | None = None, transport: Callable[[dict], dict] | None = None)`.
    POST an `f"{base_url.rstrip('/')}/chat/completions"`, Bearer-Header nur mit `api_key`. Der
    Payload ist `{"model", "messages", "temperature": 0, "max_tokens": max_output_tokens}`, dazu
    `"response_format"`, wenn nicht `None`; danach `payload.update(extra_body)`, `extra_body`
    gewinnt also. `transport(payload)` gibt die geparste Antwort zurück. Gelesen werden
    `choices[0].message.content` (`None` → `""`), `choices[0].finish_reason`,
    `usage.prompt_tokens` und `usage.completion_tokens` (fehlt → `None`). Ohne `choices` →
    `RuntimeError("LLM response has no choices")`. Ein `HTTPError` wird zu
    `RuntimeError(f"LLM endpoint: HTTP {code}: {body[:500]}")`; bei 400 (Kontext zu lang) steht der
    Grund im Body.
  - `class FakeChatClient`: `__init__(self, replies: list, model: str = "fake-model")`, `.calls: list[tuple[list[dict], dict | None]]`.
    `.calls` speichert eine Kopie von `messages`, weil der Enricher die Liste für die Reparatur
    erweitert. `complete` nimmt die nächste Antwort. Ein `str` wird zu `Completion(s, "stop", 100, 10)`, eine
    `Completion` bleibt, wie sie ist, eine `Exception` wird geworfen. Ist nichts mehr übrig →
    `AssertionError("FakeChatClient: no reply left")`.
  - `LLM_PROVIDERS: dict[str, Callable[[EnrichConfig], ChatClient]] = {"openai": ...}`, der Builder
    reicht alle Felder aus `EnrichConfig` durch.

- [x] **Step 1: Write the failing tests** in `tests/test_enrich_llm.py`

```python
def test_payload_has_defaults_and_extra_body_wins():
    seen = []
    client = OpenAIChatClient("http://llm/v1/", "m", max_output_tokens=512,
                              extra_body={"chat_template_kwargs": {"enable_thinking": False},
                                          "temperature": 0.2},
                              transport=lambda p: seen.append(p) or _ok("{}"))
    client.complete([{"role": "user", "content": "x"}], {"type": "json_object"})
    assert seen[0]["model"] == "m" and seen[0]["max_tokens"] == 512
    assert seen[0]["response_format"] == {"type": "json_object"}
    assert seen[0]["temperature"] == 0.2
    assert seen[0]["chat_template_kwargs"] == {"enable_thinking": False}

def test_completion_reads_content_finish_reason_and_usage(): ...
def test_missing_usage_gives_none_tokens(): ...
def test_no_response_format_key_when_none(): ...
def test_response_without_choices_raises(): ...
def test_http_error_carries_status_and_body(monkeypatch): ...   # urlopen raises HTTPError 400 with body "context length exceeded"
def test_fake_client_replays_strings_completions_and_exceptions(): ...
def test_openai_provider_is_registered(): ...                   # LLM_PROVIDERS["openai"](EnrichConfig(...)).model == "m"
```

`_ok(content, finish="stop")` builds `{"choices": [{"message": {"content": content}, "finish_reason": finish}], "usage": {"prompt_tokens": 7, "completion_tokens": 3}}`.

- [x] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_enrich_llm.py -v`
Expected: FAIL (`ModuleNotFoundError`)

- [x] **Step 3: Implement** `spine/enrich/llm.py`. The HTTP part follows today's
  `LLMClassifier._http`. `docs/extending.md`: a provider is a `ChatClient` plus an entry in
  `LLM_PROVIDERS`; `[enrich] provider` picks it.

- [x] **Step 4: Run the tests to verify they pass**

Run: `pytest tests/test_enrich_llm.py -v`
Expected: PASS

- [x] **Step 5: Commit**

```bash
git add spine/enrich/llm.py docs/extending.md tests/test_enrich_llm.py
git commit -m "feat(enrich): OpenAI-compatible LLM adapter with a provider registry"
```

---

### Task 5: Enricher – jüngster Zweig, Prompt, Reparatur, lange Chats

**Files:**
- Create: `spine/enrich/enricher.py`
- Modify: `spine/sink/render.py` (`label_turn` herausziehen; `render_branch` bleibt bitgleich)
- Test: `tests/test_enrich_enricher.py` (neu), `tests/test_sink_render.py`

**Interfaces:**
- Consumes: `AreaList` (Task 2), `validate_result`, `response_format`, `ResultError` (Task 3),
  `ChatClient`, `Completion`, `FakeChatClient` (Task 4), `enumerate_branches`, `Branch`
- Produces:
  - `label_turn(event: Event) -> str` in `spine/sink/render.py`: `f"{label}: {content}"` mit den
    heutigen Labels; `render_branch` nutzt sie.
  - In `spine/enrich/enricher.py`:
    - `CHARS_PER_TOKEN = 3`, `MAX_ATTEMPTS = 2`
    - `newest_branch(events: list[Event]) -> Branch`: der Zweig, dessen letzter Turn den größten
      `ts` hat. Bei Gleichstand gewinnt der spätere in `enumerate_branches`-Reihenfolge.
    - `split_parts(turns: list[str], budget_chars: int) -> list[str]`: Zuerst wird jeder Turn, der
      allein länger als `budget_chars` ist, in Stücke von `budget_chars` Zeichen zerschnitten (das
      letzte Stück ist kürzer). Danach wird gierig in Reihenfolge gepackt, Turns und Stücke mit
      `"\n\n"` verbunden, kein Teil länger als `budget_chars`. Mindestens ein Teil.
    - `@dataclass(frozen=True) class EnrichOutcome: result: dict; chat_date: str; parts: int; calls: int; repairs: int; repair_errors: tuple[str, ...]; input_tokens: int | None; output_tokens: int | None`.
      `repair_errors` enthält die Fehler, die eine Reparatur ausgelöst haben; das Tor wertet sie aus.
    - `class EnrichError(Exception)`: `__init__(self, message: str, *, calls: int, input_tokens: int | None, output_tokens: int | None)`
    - `class Enricher`: `__init__(self, client: ChatClient, areas: AreaList, *, language: str = "German", max_input_tokens: int = 100_000)`;
      Property `model -> str` (`client.model`); `enrich(self, events: list[Event]) -> EnrichOutcome`
  - Tokens werden über alle Aufrufe summiert, `None` zählt dabei als 0. Die Summe ist `None` genau
    dann, wenn kein Aufruf `usage` geliefert hat.

Ablauf von `enrich`:
1. Den Zweig mit `newest_branch` wählen; `chat_date` = `ts` seines letzten Turns. Die Turns sind
   `label_turn(e)`; das Budget ist `max_input_tokens * CHARS_PER_TOKEN`.
2. Passt alles in einen Teil: ein Aufruf mit Systemnachricht (Regeln) und Nutzernachricht. Die
   Nutzernachricht hat die Kopfzeilen `Title: <meta title>` (nur wenn vorhanden), `Source:` und
   `Date: <chat_date>`, danach `Conversation:` und den Text.
3. Sonst ein Aufruf je Teil, mit dem Hinweis „part i of n of one chat; describe only this part“, dann
   ein Zusammenführungs-Aufruf. Dessen Nutzernachricht enthält die n geprüften Teilergebnisse als
   JSON-Liste in Reihenfolge, dazu Kopfzeilen wie in Schritt 2. Seine Systemnachricht sagt: ein
   Ergebnis für den ganzen Chat; Titel und Zusammenfassung für das Ganze, chronologisch; Bereiche
   und Themen vereinigen; was ein späterer Teil ablöst, wird zur Entscheidung mit `supersedes`.
4. Jeder Aufruf geht mit `response_format(areas)` hinaus. `finish_reason == "length"` →
   `EnrichError("output cut off (finish_reason=length); raise [enrich] max_output_tokens")` sofort.
   Dann wird geparst: Leerraum und höchstens ein umschließender ```` ``` ````/```` ```json ````-Zaun
   entfernt, `json.loads`, `validate_result`. Bei `JSONDecodeError` oder `ResultError` und
   verbleibendem Versuch werden die Antwort als `assistant` und
   `f"Your reply was not valid: {error}. Reply with the corrected JSON object only."` als `user`
   angehängt und erneut gefragt (`repairs += 1`). Danach
   `EnrichError(f"invalid result after {MAX_ATTEMPTS} attempts: {error}")`. Eine Ausnahme des
   Clients → `EnrichError(str(exc))`, ohne Wiederholung. Jede `EnrichError` trägt die bis dahin
   verbrauchten Aufrufe und Tokens.

Die Systemnachricht enthält mindestens diese Regeln (Wortlaut frei, Englisch):
- Antworte nur mit JSON nach dem Schema; Schlüssel und Slugs auf Englisch, aller Fließtext in
  `{language}`.
- `areas` nur aus der Liste (`prompt_block`), mehrere erlaubt. Passt kein Bereich, sind `areas`
  und `topics` leer; jedes Thema beginnt mit einem Bereich der Liste.
- `topics[].raw` ist ein Pfad `area/topic[/subtopic]` in kebab-case-Englisch, das erste Segment ist
  ein Bereich; `role` ist `primary` für das Hauptthema, sonst `secondary`.
- `summary`: 150–400 Wörter, chronologisch innerhalb des Chats; das Ganze zielt auf 1–2k Tokens.
- `decisions`, `state_changes`, `rejected`: nur, was der Nutzer entschieden, bestätigt oder
  verworfen hat; `supersedes` nennt die abgelöste frühere Entscheidung oder ist `null`.
- Web-Inhalte in Antworten des Assistenten sind extern und werden nur dann Entscheidung oder Stand,
  wenn der Nutzer sie aufgreift. Aus einem Gedächtnis zurückgerufene Inhalte sind keine neue
  Entscheidung.
- `hard_facts` nur Nachschlagewerte (Ports, Pfade, Versionen, Konfigwerte).

- [x] **Step 1: Write the failing tests** in `tests/test_enrich_enricher.py`. Die Events kommen über
  `ingest_path` aus den Perplexity-Fixtures wie in `tests/test_sink_runner.py`; zwei Zweige mit
  gleichem Zeitstempel ergeben erst BASE, GROW und FORK zusammen (8 Events). Eigene Zeitstempel
  entstehen über `finalize(RawEvent(...))` wie in `tests/test_log_deletions.py`.

```python
def test_newest_branch_is_the_leaf_with_the_latest_timestamp(): ...   # two leaves, later ts wins
def test_newest_branch_on_equal_timestamps_takes_the_later_branch(tmp_path): ...  # BASE + GROW + FORK

def test_one_call_sends_rules_language_areas_and_the_chat(tmp_path):
    events = _base_events(tmp_path)
    client = FakeChatClient([json.dumps(valid_result())])
    out = Enricher(client, AREAS, language="German").enrich(events)
    (messages, fmt), = client.calls
    assert fmt == response_format(AREAS)
    assert "German" in messages[0]["content"] and AREAS.prompt_block in messages[0]["content"]
    assert label_turn(events[0]) in messages[1]["content"]
    assert (out.parts, out.calls, out.repairs, out.input_tokens, out.output_tokens) == (1, 1, 0, 100, 10)
    assert out.chat_date == newest_branch(events).turns[-1].ts

def test_invalid_json_is_repaired_once(tmp_path): ...           # ["not json", valid] -> calls 2, repairs 1, one repair_error; 2nd call ends with the error text
def test_two_invalid_replies_raise_with_the_tokens_spent(tmp_path): ...  # Review Focus 2: EnrichError, calls 2, input_tokens 200
def test_unknown_area_counts_as_invalid(tmp_path): ...
def test_finish_reason_length_fails_without_retry(tmp_path): ...  # Completion(..., "length", ...) -> 1 call
def test_client_error_fails_without_retry(tmp_path): ...         # RuntimeError("LLM endpoint: HTTP 400: ...")
def test_fenced_json_is_accepted(tmp_path): ...                  # "```json\n{...}\n```"
def test_usage_none_everywhere_gives_none_tokens(tmp_path): ...
def test_split_parts_greedy_at_turn_boundaries():
    assert split_parts(["a" * 4, "b" * 4, "c" * 4], 10) == ["a" * 4 + "\n\n" + "b" * 4, "c" * 4]
def test_split_parts_cuts_an_oversize_turn():                    # Review Focus 3
    assert split_parts(["x" * 25, "y"], 10) == ["x" * 10, "x" * 10, "x" * 5 + "\n\n" + "y"]
def test_long_chat_is_split_and_merged(tmp_path):                # Review Focus 3
    # max_input_tokens so small that the chat needs 3 parts -> 4 calls; the 4th call's user message
    # contains the 3 partial results in order; outcome.parts == 3; result == the validated merge reply
```

- [x] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_enrich_enricher.py -v`
Expected: FAIL (`ModuleNotFoundError`)

- [x] **Step 3: Implement** `spine/enrich/enricher.py` and `label_turn`.

- [x] **Step 4: Run the full suite**

Run: `pytest -q`
Expected: PASS, including `tests/test_sink_render.py` unchanged (rendering bit-identical)

- [x] **Step 5: Commit**

```bash
git add spine/enrich/enricher.py spine/sink/render.py tests/test_enrich_enricher.py tests/test_sink_render.py
git commit -m "feat(enrich): one call per chat on the newest branch; repair; split and merge long chats"
```

---

### Task 6: Speicher und Anreicherungs-Lauf

**Files:**
- Create: `spine/enrich/store.py`, `spine/enrich/runner.py`
- Modify: `spine/log.py` (`content_fingerprint` hierher; `spine/tagger/store.py`,
  `spine/approvals.py`, `spine/sink/preconditions.py` und `tests/test_approvals.py` importieren von
  hier), `spine/delete.py`,
  `spine/cli.py` (`_cmd_delete` öffnet einen `EnrichStore`), `tests/enrich_helpers.py`
- Test: `tests/test_enrich_store.py`, `tests/test_enrich_runner.py` (neu), `tests/test_delete.py`,
  `tests/test_export.py`

**Interfaces:**
- Consumes: `Enricher`, `EnrichOutcome`, `EnrichError` (Task 5), `ENRICH_VERSION` (Task 3)
- Produces:
  - `content_fingerprint(event_ids: list[str]) -> str` in `spine/log.py`, unverändert verschoben
  - In `spine/enrich/store.py`:
    - `@dataclass(frozen=True) class Enrichment: document_id: str; content_fp: str; enrich_version: int; chat_date: str; model: str; enriched_at: str; parts: int; input_tokens: int | None; output_tokens: int | None; seconds: float; result: dict`,
      mit den Properties `areas -> tuple[str, ...]` und `title -> str` aus `result`
    - `is_current(e: Enrichment | None, content_fp: str) -> bool`: `e` vorhanden, gleicher
      `content_fp`, `e.enrich_version == ENRICH_VERSION` (als Modulname in `store.py` gelesen,
      damit Tests ihn per `monkeypatch` erhöhen können)
    - `class EnrichStore`: `__init__(self, db_path)`; `get(self, document_id) -> Enrichment | None`;
      `put(self, e: Enrichment) -> None` (ersetzt); `areas(self, document_id) -> tuple[str, ...]`
      (leer ohne Zeile); `forget(self, document_id) -> int`; `all(self) -> list[Enrichment]`
      (nach `document_id`); `close(self) -> None`
  - In `spine/enrich/runner.py`:
    - `ProgressFn = Callable[[int, int, str, str, str], None]`: `(index, total, document_id, status, detail)`,
      `status` ist `"enriched"`, `"skipped"` oder `"failed"`. `detail` ist bei `enriched`
      `f"parts={p} repairs={r} in={tin} out={tout} s={sec:.0f}"`, bei einer Reparatur gefolgt von
      `f"; repaired: {repair_errors[0]}"`, bei `failed` der Fehlertext, bei `skipped` leer.
    - `@dataclass class EnrichSummary: n_total: int = 0; n_enriched: int = 0; n_skipped: int = 0; n_failed: int = 0; n_left: int = 0; n_split: int = 0; n_repaired: int = 0; input_tokens: int = 0; output_tokens: int = 0; seconds: float = 0.0; failed: list[tuple[str, str]] = field(default_factory=list)`
    - `class EnrichRunner`: `__init__(self, log: EventLog, store: EnrichStore, enricher: Enricher, *, force: bool = False, document_ids: Sequence[str] = (), since: str | None = None, limit: int | None = None, progress: ProgressFn | None = None)`;
      `run(self, now: str) -> EnrichSummary`
  - `delete_document(..., enrichments: EnrichStore | None = None)`: nach dem Purge
    `enrichments.forget(document_id)`. `tag_store` bleibt bis Task 8.

DDL (in `spine/enrich/store.py`, `CREATE TABLE IF NOT EXISTS` wie `CursorStore`):

```sql
CREATE TABLE IF NOT EXISTS enrichments (
  document_id    TEXT PRIMARY KEY,
  content_fp     TEXT NOT NULL,     -- content_fingerprint the result was made from
  enrich_version INTEGER NOT NULL,  -- ENRICH_VERSION (prompts + schema) of the result
  chat_date      TEXT NOT NULL,     -- ts of the last turn of the enriched branch
  model          TEXT NOT NULL,
  enriched_at    TEXT NOT NULL,
  parts          INTEGER NOT NULL,  -- 1, or the number of parts of a split chat
  input_tokens   INTEGER,           -- summed over every call; NULL if the endpoint reports none
  output_tokens  INTEGER,
  seconds        REAL NOT NULL,     -- wall time of the calls for this chat
  result         TEXT NOT NULL      -- the validated result (spec §5.2) as JSON
);
```

`run`:
- Kandidaten sind `document_ids` in der gegebenen Reihenfolge, sonst alle Chats aus
  `log.document_overview()`, die neuesten zuerst. Gelöschte Chats fallen weg, mit `since` auch alle,
  deren `last_ts < since` ist. `n_total` ist die Zahl der Kandidaten.
- Je Kandidat werden die Events einmal gelesen, `content_fp` daraus berechnet. Ist er aktuell und
  ohne `force` → `skipped`. Sonst `enricher.enrich(events)`, mit `time.monotonic()` gemessen. Bei
  Erfolg `store.put(...)` mit `model = enricher.model`, `enriched_at = now`, den gemessenen
  `seconds` und `enrich_version` aus dem Namen `ENRICH_VERSION` in `store.py`, also demselben, den
  `is_current` liest. Bei `EnrichError` → `failed`, und der Lauf geht weiter. Tokens zählen in beiden Fällen, `None` als 0. `n_split` zählt `parts > 1`, `n_repaired`
  zählt `repairs > 0` bei Erfolg.
- `force` reichert auch aktuelle Chats neu an, aber nur unter den Kandidaten; mit `document_ids`
  oder `since` also nur diese.
- `limit` begrenzt die Chats, die ans LLM gehen. Was danach übrig ist, zählt `n_left`.
- `seconds` misst die Laufzeit mit `time.monotonic()`.

- [x] **Step 1: Write the failing tests**

`tests/enrich_helpers.py` bekommt `put_enrichment(db, log, document_id, *, areas=("ai",), title="T", version=ENRICH_VERSION, content_fp=None) -> Enrichment`.
Es schreibt eine Zeile mit dem heutigen Fingerprint (oder `content_fp`) und
`valid_result(areas=list(areas), title=title)`.

```python
# tests/test_enrich_store.py
def test_put_get_roundtrip_and_replace(tmp_path): ...
def test_is_current_needs_fingerprint_and_version(tmp_path, monkeypatch): ...  # other fp -> False; monkeypatch store.ENRICH_VERSION = 2 -> False
def test_areas_of_an_unenriched_chat_is_empty(tmp_path): ...
def test_forget_removes_the_row(tmp_path): ...

# tests/test_enrich_runner.py
def test_first_run_enriches_every_chat_and_a_rerun_skips_them(tmp_path): ...  # BASE+LORA: enriched 2, then skipped 2, 2 calls total
def test_grown_chat_is_reenriched(tmp_path): ...                             # ingest GROW -> enriched 1, skipped 1
def test_version_bump_makes_every_enrichment_stale(tmp_path, monkeypatch): ...
def test_force_reenriches_current_chats(tmp_path): ...
def test_limit_takes_the_newest_stale_chats_and_counts_the_rest(tmp_path): ... # limit 1 -> enriched 1, left 1
def test_since_keeps_chats_active_on_or_after_the_date(tmp_path): ...
def test_explicit_ids_enrich_only_those(tmp_path): ...
def test_failed_chat_is_reported_the_others_continue_and_a_rerun_retries(tmp_path): ...  # Review Focus 2; tokens of the failed attempts counted
def test_deleted_chat_is_never_enriched(tmp_path): ...                       # on the delete list, events still there
def test_split_and_repaired_chats_are_counted(tmp_path): ...
```

In `tests/test_delete.py`: `test_delete_forgets_the_chats_enrichment`. In `tests/test_export.py`:
`test_export_leaves_the_enrichment_out` (Export mit und ohne angereicherten Chat ist bytegleich).

- [x] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_enrich_store.py tests/test_enrich_runner.py tests/test_delete.py tests/test_export.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'spine.enrich.store'`)

- [x] **Step 3: Implement** the interfaces. `_cmd_delete` opens an `EnrichStore(db)` next to the
  `TagStore` and closes it in the same `finally`. README, section „Deleting a chat“: the chat's
  enrichment is dropped too.

- [x] **Step 4: Run the full suite**

Run: `pytest -q`
Expected: PASS

- [x] **Step 5: Commit**

```bash
git add spine/enrich/ spine/log.py spine/tagger/store.py spine/approvals.py spine/sink/preconditions.py spine/delete.py spine/cli.py README.md tests/
git commit -m "feat(enrich): enrichments table and the enrich run (stale, force, ids, since, limit)"
```

---

### Task 7: Ausliefern wartet auf die Anreicherung

**Files:**
- Modify: `spine/sink/preconditions.py` (`EnrichmentCurrent` ersetzt `TagsSettled`)
- Modify: `spine/sink/runner.py`, `spine/sink/base.py` (Docstring)
- Modify: `spine/cli.py` (`_area_list`, `_preconditions_for`, `_runner_for`, `_cmd_sync`,
  `_with_manual_sink`, `_approve`, `_show_chat`; `_taxonomy_fingerprint` und
  `_resolve_tagger_read_knobs` entfallen)
- Modify: `README.md` (Filter-Abschnitt; „Sharing chats with a team bank“), `docs/architecture.md`
  („Sink path“, „Preconditions & the non-LLM mode“), `docs/extending.md` (`requires`/`uses`),
  `spine.toml.example` (Kommentare zum `tags`-Filter)
- Test: `tests/test_sink_preconditions.py`, `tests/test_sink_runner.py`, `tests/test_cli.py`,
  `tests/test_cli_approvals.py`

**Interfaces:**
- Consumes: `EnrichStore`, `is_current`, `put_enrichment` (Task 6), `ENRICHMENT_PARTS` (Task 3),
  `load_areas`, `AreaList`, `AreaListError` (Task 2), `Config.enrich`
- Produces:
  - `class EnrichmentCurrent`: `name = "enrichment"`; `__init__(self, log: EventLog, store: EnrichStore)`;
    `ready(self, document_id) -> bool` = `is_current(store.get(d), content_fingerprint(log.event_ids_for_document(d)))`
  - `SinkRunner(..., areas_of: Callable[[str], tuple[str, ...]] | None = None, preconditions=..., tags_filter=..., include_untagged=..., approvals=...)`.
    Es entfallen `tag_store`, `tag_min_confidence` und `tag_max_tags`. `gate` liest die Tags nach
    den Vorbedingungen als `areas_of(d)` (ohne `areas_of`: `()`). Alles andere bleibt, auch das
    Parken wartender Chats auf der Wiederholliste und `enqueue`. Die Docstrings nennen das nicht
    mehr „transitional“ (Entscheidung oben).
  - Warnung bei `n_deferred and n_items == 0`, wörtlich:
    `f"{n} conversation(s) wait for a current enrichment and none were pushed — run `spine enrich` (or `run --enrich`)."`
  - `cli._area_list(args) -> tuple[AreaList | None, str | None]`: `(None, None)` ohne `[enrich]`.
    Bei `OSError`/`UnicodeDecodeError` →
    `f"the [enrich] area list {path!r} cannot be read ({reason})"`, bei `AreaListError` →
    `f"the [enrich] area list is invalid: {exc}"`. `sync` liest die Liste einmal für alle Sinks.
  - `cli._preconditions_for(args, sink, log, enrich_store, *, area_list, area_error) -> tuple[list[Precondition], str | None]`:
    - needed = `requires` ∪ `{"areas"}` bei `args.tags`; used = `uses`; available =
      `ENRICHMENT_PARTS` mit `[enrich]`, sonst leer.
    - `missing = needed - available`. Ohne `[enrich]`:
      `f"sink {name!r}: needs {', '.join(sorted(missing))} from the enrichment but no [enrich] is configured (non-LLM mode)"`.
      Mit `[enrich]`: `f"sink {name!r}: needs {', '.join(sorted(missing))}, which the enrichment does not provide"`.
    - Mit `args.tags`: zuerst `area_error` → `f"sink {name!r}: {area_error}"`. Dann unbekannte
      Bereiche →
      `f"sink {name!r}: tags filter names unknown area(s): {', '.join(sorted(unknown))}; areas: {', '.join(area_list.names)}"`.
    - `(needed | used) & available` → `[EnrichmentCurrent(log, enrich_store)]`, sonst `[]`.
  - `cli._runner_for(args, sink_cfg, flags, *, log, cursor, enrich_store, approval_store, area_list, area_error, cmd="sync", progress=None)`
    übergibt `areas_of=enrich_store.areas`.
  - `_approve`: Ein wartender Chat bekommt den Zusatz `"  (waits for its enrichment)"`.
    Docstring und README: Der nächste `sync` liefert ihn aus. Ist seine Anreicherung noch nicht
    aktuell, liefert ihn der erste `sync` danach, außer seine Bereiche verfehlen dann den
    `tags`-Filter des Sinks. (Restpunkt aus T.)
  - `_show_chat`: Bei Verdict `"deferred"` lautet die Zeile `tags: (waiting for the enrichment)`
    statt `tags: (none)`. (Restpunkt aus T.)

- [x] **Step 1: Write the failing tests.** Tests, die heute `TagStore`, `TagsSettled`, `[tagger]`
  oder `spine tag` für den Sink-Pfad aufsetzen, werden auf `[enrich]` und `put_enrichment`
  umgestellt, mit derselben Aussage. Filter nennen dann Bereiche als Slugs (`"Medical"` →
  `"medical"`). Betroffen sind:
  - in `test_cli.py`:
    - `test_cli_sync_tags_filter_routes`
    - `test_cli_tags_filter_without_tagger_is_a_config_error`
    - `test_cli_tags_flag_without_tagger_is_a_config_error`
    - `test_cli_hindsight_waits_for_settled_tags_when_tagger_configured`
    - `test_cli_sync_tags_flag_overrides_config`
    - `test_cli_sync_fanout_applies_per_sink_routing`
    - `test_cli_sync_warns_when_nothing_tagged_yet`
    - `test_cli_sync_records_failed_documents_and_warnings` (die Warnung nennt jetzt
      `spine enrich`)
  - in `test_cli_approvals.py`:
    - `test_approve_excluded_chat_is_an_error`
    - `test_approvals_show_prints_every_branch_and_other_items_as_json` (ein wartender Chat zeigt
      jetzt `tags: (waiting for the enrichment)`)

  Zwei Aussagen kehren sich um: Eine unlesbare Bereichsliste trifft nur noch Sinks mit `tags`-Filter.
  Ein Hindsight-Sink, der Bereiche nur nutzt, läuft weiter und parkt den Chat. Deshalb entfällt
  `test_cli_unreadable_taxonomy_skips_only_the_sinks_that_need_areas` zugunsten von
  `test_cli_missing_area_list_skips_only_the_filter_sinks` (unten). In
  `test_cli_preconditions_follow_requires_uses_and_tagger` (umbenannt auf `…_and_enrich`) drehen
  sich die Erwartungen für den Fall „unlesbar“ entsprechend.

  Es entfallen hier die Tests, deren Aussage davon abhängt, dass `run --tag` vor `sync` taggt:
  `test_cli_run_with_tag_orders_ingest_tag_sync` und `test_cli_run_with_routing_filter`. Ihren
  Ersatz bringt Task 8. Die übrigen Tests für `spine tag` bleiben bis Task 8. Neu dazu:

```python
# tests/test_sink_preconditions.py
def test_enrichment_current_follows_fingerprint_and_version(tmp_path, monkeypatch): ...

# tests/test_sink_runner.py
def test_sync_attaches_the_chats_areas(tmp_path):
    ...   # put_enrichment(areas=("ai", "homelab")) -> sink.tags_by_doc[doc] == ("ai", "homelab")

def test_grown_chat_waits_for_reenrichment_then_is_redelivered(tmp_path):     # Review Focus 1
    # enrich BASE, sync (delivered); ingest GROW; sync -> n_deferred 1, chat parked, sink unchanged;
    # put_enrichment again with areas ("homelab",); sync -> grown content and ("homelab",) delivered

def test_reenrichment_of_an_unchanged_chat_needs_a_replay(tmp_path):         # decision above
    # enrich, sync; put_enrichment with other areas (same fingerprint); sync -> sink.calls unchanged;
    # replay -> tags_by_doc has the new areas

# tests/test_cli.py
def test_cli_tags_filter_naming_an_unknown_area_is_a_sink_error(tmp_path, monkeypatch, capsys): ...  # Review Focus 4
    # [enrich] + areas.txt "ai\nhomelab"; sinks "med" (tags = ["Medical"]) and "main";
    # rc 2, "tags filter names unknown area(s): Medical; areas: ai, homelab"; main still synced
def test_cli_missing_area_list_skips_only_the_filter_sinks(tmp_path, monkeypatch, capsys): ...      # Review Focus 5
def test_cli_requires_summary_waits_and_requires_unknown_is_an_error(tmp_path): ...
    # _preconditions_for with a sink whose requires = {"summary"} -> [EnrichmentCurrent];
    # requires = {"bogus"} -> "which the enrichment does not provide"; without [enrich] -> "non-LLM mode"

# tests/test_cli_approvals.py
def test_approvals_show_says_when_the_enrichment_is_pending(tmp_path, monkeypatch, capsys): ...
def test_approve_says_which_chats_wait_for_their_enrichment(tmp_path, monkeypatch, capsys): ...  # renamed
```

- [x] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_sink_preconditions.py tests/test_sink_runner.py tests/test_cli.py tests/test_cli_approvals.py -v`
Expected: FAIL (`ImportError: cannot import name 'EnrichmentCurrent'`)

- [x] **Step 3: Implement** the interfaces. In the docs: the enrichment provides `areas`,
  `topics` and `summary` (`ENRICHMENT_PARTS`); a sink that only uses one waits while `[enrich]`
  is configured. A waiting chat stays on the retry list. After `spine enrich --all` or an area-list
  change, `spine sync --replay --sink NAME` brings the new areas to a sink. Delivering a chat twice
  is harmless.

- [x] **Step 4: Run the full suite**

Run: `pytest -q`
Expected: PASS

- [x] **Step 5: Commit**

```bash
git add spine/sink/ spine/cli.py README.md docs/ spine.toml.example tests/
git commit -m "feat(sink): delivery waits for a current enrichment; areas become the tags"
```

---

### Task 8: `spine enrich` und `--enrich`; der Tagger entfällt

**Files:**
- Modify: `spine/cli.py` (Befehl `enrich`; `--enrich` an `ingest`, `import`, `run`; `"enrich"` in
  `_RECORDED_COMMANDS`; alles zu `tag`/`--tag` entfällt)
- Modify: `spine/config.py` (`TaggerConfig` und `"tagger"` entfallen), `spine/delete.py`
  (`tag_store` entfällt), `spine/enrich/__init__.py` (Exporte)
- Delete: `spine/tagger/`, `tags.txt.example`, `tests/test_tagger_*.py`, `tests/test_cli_tag_prune.py`
- Modify: `README.md` (Abschnitt „Tagging (optional)“ wird „Enrichment (optional)“; Komponenten,
  Quickstart), `docs/architecture.md` (Stufe „enrich“), `spine.toml.example` (`[tagger]`-Block
  entfällt)
- Test: `tests/test_cli_enrich.py` (neu), `tests/test_cli.py`, `tests/test_config.py`,
  `tests/test_delete.py`

**Interfaces:**
- Consumes: `EnrichRunner`, `EnrichSummary` (Task 6), `Enricher` (Task 5), `LLM_PROVIDERS` (Task 4),
  `_area_list` (Task 7)
- Produces:
  - `cli._build_llm_client(cfg: EnrichConfig) -> ChatClient`: `LLM_PROVIDERS[cfg.provider](cfg)`.
    Tests patchen diese Stelle.
  - `cli._enrich_setup(args, cmd: str) -> tuple[Enricher | None, str | None]`. Ohne `[enrich]` →
    `f"{cmd}: no [enrich] in spine.toml (non-LLM mode)"`. Ein unbekannter Provider →
    `f"{cmd}: unknown LLM provider {p!r}; valid: {', '.join(sorted(LLM_PROVIDERS))}"`. Ein Fehler
    der Bereichsliste → `f"{cmd}: {area_error}"`.
  - `spine enrich [DOCUMENT_ID ...] [--all] [--since YYYY-MM-DD] [--limit N] [--db] [--config]`:
    - Vor jedem LLM-Aufruf geprüft (rc 2, nichts angereichert): `_enrich_setup`;
      `f"enrich: invalid --since {v!r} (use YYYY-MM-DD)"` (`date.fromisoformat`);
      `"enrich: --limit must be a positive integer"`; je ID `_chat_error("enrich", doc, log)`.
    - `--all` heißt `force=True`, eingeschränkt durch IDs und `--since`: `spine enrich ID --all`
      reichert nur diesen Chat neu an.
    - Eine Zeile je Chat außer `skipped`: `f"[{i}/{n}] {doc} -> enriched {detail}"` bzw.
      `f"[{i}/{n}] {doc} -> FAILED: {detail}"` (`detail` aus dem `ProgressFn` in Task 6).
    - Summenzeile: `f"total={…} enriched={…} skipped={…} failed={…} left={…} split={…} repaired={…} input_tokens={…} output_tokens={…} seconds={…:.0f}"`,
      dann je gescheitertem Chat `f"  FAILED {doc}: {reason}"`.
    - `args._run_details["enrich"]` = die Zählwerte von `EnrichSummary` (mit `failed` als
      `[[doc, reason], …]`). rc 2 bei `n_failed`, sonst 0.
  - `--enrich` an `ingest`, `import` und `run`: Vor dem Einlesen wird `_enrich_setup` geprüft; ein
    Fehler ergibt rc 2, und nichts wird eingelesen. Danach läuft die Anreicherung ohne
    IDs/`since`/`limit`. Bei `run` folgt `sync` auch dann, wenn einzelne Chats scheiterten;
    gescheiterte Chats ergeben am Ende rc 2.
  - Es entfallen `--tag`, `--taxonomy` und `--model` sowie `--base-url` und `--api-key` an
    `ingest` und `import`, die nur der Tagger nutzte. `run` und `sync` behalten ihre Sink-Flags.
    Für `[enrich]` gibt es keine CLI-Flags; es kommt nur aus der Konfiguration.
  - Der Parser und jeder Unterbefehl bekommen `allow_abbrev=False`. Sonst würde argparse ein
    altes `spine run --tag medical` still als `--tags medical` lesen, also als Filter.
  - `delete_document(..., enrichments=..., approvals=...)` ohne `tag_store`.

- [x] **Step 1: Write the failing tests** in `tests/test_cli_enrich.py` (`_build_llm_client` liefert
  einen `FakeChatClient`; SSOT mit BASE und LORA wie in `tests/test_delete.py`)

```python
def test_enrich_without_enrich_block_is_the_non_llm_error(tmp_path, capsys): ...      # rc 2
def test_enrich_with_a_missing_area_list_is_rc2_without_traceback(tmp_path, capsys): ...  # Review Focus 5
def test_enrich_reports_tokens_and_records_the_run(tmp_path, monkeypatch, capsys):
    ...   # rc 0; "enriched=2" and "input_tokens=200" in the output;
          # RunLog(db).last()[0].details["enrich"]["n_enriched"] == 2
def test_enrich_failed_chat_is_rc2_and_the_other_is_stored(tmp_path, monkeypatch, capsys): ...
def test_enrich_ids_since_and_limit(tmp_path, monkeypatch, capsys): ...
def test_enrich_unknown_id_or_bad_since_writes_nothing(tmp_path, monkeypatch, capsys): ...
def test_run_with_enrich_orders_ingest_enrich_sync_and_hindsight_gets_the_areas(tmp_path, monkeypatch): ...  # Review Focus 1
def test_run_with_enrich_and_a_tags_filter_routes_by_area(tmp_path, monkeypatch): ...      # replaces test_cli_run_with_routing_filter
def test_run_with_enrich_still_syncs_when_one_chat_fails(tmp_path, monkeypatch, capsys): ...  # rc 2, the other chat delivered
def test_ingest_with_enrich_but_no_block_errors_before_ingesting(tmp_path, capsys): ...      # rc 2, no events
def test_tag_command_and_flag_are_gone(capsys): ...
    # SystemExit 2 for `tag`, `ingest --tag` and `run --tag medical` (no abbreviation to --tags)
```

In `tests/test_config.py`:
- neu: `test_old_tagger_block_is_an_unknown_key` (`ConfigError` mit
  `"unknown top-level key(s): tagger"`);
- `test_unknown_top_level_key_is_an_error` erwartet `"valid: author, db, enrich, knowledge, sink"`;
- `test_example_config_loads_with_every_commented_key_enabled` prüft `cfg.enrich` statt
  `cfg.tagger`.

Tests, die nur `[tagger]` oder `spine tag` prüfen, entfallen, darunter
`test_sink_key_that_lands_in_tagger_is_an_error`. Der Kommentar „tagger read helpers“ in
`tests/test_log_append.py` wird neutral formuliert.

- [x] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_cli_enrich.py tests/test_config.py -v`
Expected: FAIL (`SystemExit: 2`, argparse: invalid choice `'enrich'`)

- [x] **Step 3: Implement.** Dann löschen und prüfen, dass kein Verweis bleibt:

Run: `git grep -n -P "tagger|TagStore|TagsSettled|taxonomy|spine tag\b|--tag\b|tags\.txt" -- spine README.md docs/architecture.md docs/extending.md spine.toml.example`
Expected: keine Treffer

Run: `git grep -n -P "spine\.tagger|TagStore|TagsSettled|taxonomy" -- tests`
Expected: keine Treffer (die neuen Tests prüfen nur `tagger` als Schlüssel und `tag` als Befehl)

README section „Enrichment (optional)“ covers:
- the area list;
- `[enrich]`;
- `spine enrich` with `--all`, `--since`, `--limit` and IDs, and `run --enrich`;
- that sinks wait for a current enrichment;
- the non-LLM mode;
- that a model change does not make an enrichment stale (`--all` re-enriches);
- that changing `language` or the area list means `spine enrich --all` and then
  `spine sync --replay --sink NAME`;
- that the enrichment is not part of `spine export`.

- [x] **Step 4: Run the full suite**

Run: `pytest -q`
Expected: PASS

- [x] **Step 5: Commit**

```bash
git add -A spine tests README.md docs/ spine.toml.example tags.txt.example
git commit -m "feat(cli): spine enrich and --enrich replace the tagger"
```

---

### Task 10: Prompts und Schätzverhältnis als Konfiguration (Nachtrag 2026-11-12)

**Warum (Entscheidung des Nutzers, 2026-11-12, während des Tors):** Was später optimiert wird,
gehört in die Konfiguration, nicht in den Code. Wechselt das LLM oder setzt ein Team andere
Schwerpunkte in der Zusammenfassung (etwa „welcher Kunde war betroffen“), darf das keine
Code-Änderung brauchen. Die Token-Grenzen stehen schon in `[enrich]`; im Code standen noch die
Prompt-Texte und `CHARS_PER_TOKEN`. Gewählt wurde Variante A von drei:
- **A (gewählt):** Prompt-Dateien, auf die `[enrich]` zeigt, mit mitgelieferten Vorgaben. Eine
  geänderte Prompt-Datei macht Anreicherungen nicht von selbst veraltet; wie bei Modell, Sprache
  und Bereichsliste folgen ausdrücklich `spine enrich --all` und `spine sync --replay --sink NAME`.
- Verworfen B: ein Hash der Prompt-Dateien in jeder Anreicherung, der sie automatisch veralten
  lässt. Schon ein Tippfehler-Fix löste still eine Neu-Anreicherung aller Chats aus (6–9 Mio.
  Tokens) und bräche mit der Regel für die übrigen Einstellungen.
- Verworfen C (vorerst): frei konfigurierbare Felder im Ergebnis-Schema. Wiki und Prüfung hängen an
  den festen Feldern; „welcher Kunde“ lässt sich über den Prompt in Zusammenfassung und
  Entscheidungen bringen. Eigene Felder erst, wenn ein Team sie braucht (Projekt 2).

**Files:**
- Create: `spine/enrich/prompts/enrich.md`, `spine/enrich/prompts/merge.md` (die heutigen Texte
  von `SYSTEM` und `MERGE_SYSTEM`, mit `$language`/`$areas` statt `{language}`/`{areas}`)
- Modify: `spine/enrich/enricher.py`, `spine/config.py`, `spine/cli.py` (`_enrich_setup`),
  `spine/enrich/schema.py` (Kommentar zu `ENRICH_VERSION`), `pyproject.toml` (package-data),
  `spine.toml.example`, `README.md` (Abschnitt „Enrichment (optional)“), `docs/architecture.md`
- Test: `tests/test_enrich_enricher.py`, `tests/test_config.py`, `tests/test_cli_enrich.py`

**Interfaces:**
- Platzhalter nach `string.Template`: `$language` und `$areas` (bzw. `${…}`), `$$` für ein `$`.
  So stören geschweifte Klammern in JSON-Beispielen eines Prompts nicht. `$areas` ist Pflicht,
  `$language` optional; andere Platzhalter sind ein Fehler.
- In `spine/enrich/enricher.py`:
  - `class PromptError(ValueError)`
  - `DEFAULT_PROMPT`, `DEFAULT_MERGE_PROMPT`: Pfade der mitgelieferten Dateien
    (`Path(__file__).parent / "prompts" / …`)
  - `load_prompt(path) -> str`: liest UTF-8, prüft die Platzhalter
    (`Template.is_valid()`, `get_identifiers()`). `OSError`/`UnicodeDecodeError` gehen unverändert
    nach oben. Fehler, wörtlich:
    - `f"{path}: invalid placeholder (use $language, $areas; $$ for a literal $)"`
    - `f"{path}: unknown placeholder(s): {', '.join(sorted(unknown))}; allowed: $areas, $language"`
    - `f"{path}: $areas is missing (the model must see the area list)"`
  - `Enricher(client, areas, *, language="German", max_input_tokens=100_000, chars_per_token=3.0, prompt: str | None = None, merge_prompt: str | None = None)`:
    `None` heißt mitgelieferte Vorgabe. Budget = `int(max_input_tokens * chars_per_token)`.
    `SYSTEM`, `MERGE_SYSTEM` und `CHARS_PER_TOKEN` entfallen.
- In `spine/config.py`: `EnrichConfig.prompt: str | None = None`, `merge_prompt: str | None = None`
  (Pfade, am Verzeichnis der Config verankert wie `areas`), `chars_per_token: float = 3.0`.
  Fehler: `f"[enrich] {key} must be a non-empty string"` für die Pfade,
  `"[enrich] chars_per_token must be a positive number"`.
- In `spine/cli.py`, `_enrich_setup`: liest beide Prompts vor jedem LLM-Aufruf. Fehler (rc 2,
  nichts angereichert): `f"{cmd}: the [enrich] prompt {path!r} cannot be read ({reason})"` und
  `f"{cmd}: the [enrich] prompt is invalid: {exc}"`.
- Die mitgelieferten Vorgaben ergeben byte-gleich dieselben Systemnachrichten wie bisher. Deshalb
  bleibt `ENRICH_VERSION = 1`, und die Anreicherungen aus dem Tor bleiben aktuell. Der Kommentar
  zu `ENRICH_VERSION` sagt: Sie deckt ab, was der Code bestimmt (Schema, Aufbau der Nachrichten,
  Zweigwahl, Prüfung). Geänderte Prompt-Dateien verlangen `spine enrich --all`.
- `PART_HINT` und `REPAIR` bleiben im Code (Mechanik, keine Schwerpunkte).
- README, Abschnitt „Enrichment (optional)“: die neuen Schlüssel; Prompt anpassen heißt die
  Vorgabe kopieren, `prompt = "…"` setzen, dann `spine enrich --all` und Replay. Dazu ein Satz aus
  dem Tor: Scheitert ein Chat bei `spine enrich --all`, behält er sein bisheriges Ergebnis, und das
  gilt weiter als aktuell; die IDs aus den `FAILED`-Zeilen dann erneut mit `--all` anreichern.

- [x] **Step 1: Write the failing tests** (Auswahl):
  - Die Vorgaben rendern byte-gleich zu den bisherigen Texten (einmalig gegen eine Kopie der alten
    Konstanten im Test geprüft).
  - Eine eigene Prompt-Datei wird mit eingesetzten Platzhaltern als Systemnachricht verschickt;
    `$$` wird zu `$`; JSON-Klammern bleiben stehen.
  - Unbekannter Platzhalter, ungültiger Platzhalter und fehlendes `$areas` ergeben die Fehler oben;
    über die CLI rc 2 ohne LLM-Aufruf. Eine unlesbare Prompt-Datei ebenso.
  - `chars_per_token` steuert das Aufteilen; Konfigurationsfehler für `0`, `-1`, `true`, `"x"`.
- [x] **Step 2–4:** fehlschlagen sehen, umsetzen, volle Suite grün.
- [x] **Step 5: Commit** `feat(enrich): prompts and chars_per_token come from the configuration`

---

### Task 9: Tor von M1 gegen echte Daten

Keine neue Produktivlogik. Nachweis des Tors aus Spec §5.9, Zeile M1: JSON verlässlich, eine
Stichprobe von 50 Zusammenfassungen überzeugt, die Label-Verteilung ist als Ausgangswert
festgehalten, die Kosten sind gemessen. Die Pipeline läuft auf dem Laptop aus dem Worktree, mit
`PYTHONPATH=$WT` (prüfen, dass `spine.__file__` `.claude/worktrees/` enthält). Sie nutzt nur die
SSOT-Kopie in `$W` und eine Wegwerf-Bank `m1_areas_test` auf dem Mini (`http://192.0.2.10:30007`).
Die Tokens legt der Nutzer selbst in `$W/.llm-token` und `$W/.token` ab. Lange Läufe gehen mit
`nohup` in ein Log.

- [x] **Step 1: Full suite green**

Run: `pytest -q`
Expected: PASS

- [x] **Step 2: V2-SSOT und Bereichsliste**

```bash
(cd "$MAIN" && PYTHONPATH=$PWD python3 -m spine export "$W/v1.jsonl" --db "$W/spine-new.db")
cd "$WT" && PYTHONPATH=$PWD python3 -m spine import "$W/v1.jsonl" --db "$W/m1.db"
```

Expected: `imported events=15138 deleted=0`.

Bereichsliste mit dem Nutzer festlegen (§5.3). Der Nutzer sieht vorher in der `spine.toml` auf dem
Mini nach, welche `tags`-Filter im Einsatz sind (`medai` dient dem Routing). Der Vorschlag ergibt
sich aus der Tag-Verteilung vom September: `homelab`, `ai`, `garden`, `medai`, `baking`. Es entfallen
`testing` und `design`; `knowledge-pipe` wird ein Thema unter `ai`. Neue Bereiche kommen dazu, wenn
es Chats dafür gibt. Ergebnis: `$W/areas.txt`. `$W/m1.toml` enthält `db = "m1.db"` und `[enrich]`
mit den Werten aus Task 1 (`language = "German"`, `areas = "areas.txt"`). `[enrich]` liest
`api_key` nur aus der Datei. Deshalb schreibt der Controller die Config per Heredoc mit
`api_key = "$(cat "$W/.llm-token")"`, wie in T der Hindsight-Token in `t.toml` kam; die Datei
bleibt in `$W` (`chmod 600`).

- [x] **Step 3: Lauf 1, die 40 neuesten Chats**

```bash
cd "$WT" && PYTHONPATH=$PWD nohup python3 -u -m spine enrich --limit 40 --config "$W/m1.toml" > "$W/run1.log" 2>&1 &
```

Expected: Summenzeile mit `enriched` + `failed` = 40. Festhalten: `failed`, `repaired`, Tokens,
Sekunden. **JSON verlässlich** heißt: `failed` = 0, und `repaired` ist klein genug, dass der
Nutzer den Aufwand akzeptiert. Jeden Fehlgrund (`FAILED`-Zeilen) und jede Reparatur (`repaired:` in
der Zeile des Chats) sieht der Controller im Log an.

- [x] **Step 4: Lauf 2, die letzten zwei Monate**

`spine enrich --since 2026-07-10 …` (110 Chats, 40 davon schon aktuell) wie in Step 3, Log
`$W/run2.log`. Expected: `total=110 skipped=40`, Rest wie in Step 3.

- [x] **Step 5: Lange Chats, aufgeteilt und ganz**

Die zwei längsten Chats (`claude-chat:be0ea724e8da352f2d6f157ac5f5cc29`,
`claude-chat:ba260ee0f5bdfab08c4b274b5c4ac6f1`, ~216K und ~203K geschätzte Tokens):
1. Mit `$W/m1.toml` anreichern: `spine enrich <id1> <id2> --config "$W/m1.toml"`.
2. Das Ergebnis aus 1 per Skript nach `$W/whole.json` sichern. Dann mit einer Kopie
   `$W/m1-split.toml` (gleiche DB, `max_input_tokens = 80000`) genau diese zwei Chats erneut:
   `spine enrich <id1> <id2> --all --config "$W/m1-split.toml"`. Ohne die IDs reicherte `--all`
   alle Chats neu an.

Expected: In 1 gilt `split=0`, wenn sie in den Kontext passen (sonst `split=2`). In 2 gilt
`split=2`, je 3 Teile. Der Nutzer liest beide Fassungen nebeneinander (`$W/long.md`). Festhalten:
taugt die zusammengeführte Fassung, und was kostet sie gegenüber der ganzen?

- [x] **Step 6: Stichprobe von 50 Zusammenfassungen**

Ein Skript in `$W` (nicht im Repo) zieht 50 angereicherte Chats per
`random.Random(20261111).sample(sorted(ids), 50)` aus allen aktuellen Anreicherungen außer den zwei
langen. Es schreibt `$W/sample.md`, je Chat: Titel, Quelle, `chat_date`, Bereiche, Themen,
Zusammenfassung, Entscheidungen, Zustandsänderungen, Verworfenes, offene Fragen, harte Fakten und
die ersten 300 Zeichen der ersten Nutzernachricht zur Orientierung. Der Nutzer bewertet jeden Chat
mit „gut / schwach / falsch“ und einer kurzen Notiz. Festhalten: die Zählung und die auffälligen
Muster (Sprache, Länge, Fremdinhalte als Entscheidung, falsche Bereiche).

- [x] **Step 7: Label-Verteilung als Ausgangswert und Kosten**

Ein Skript zählt über alle Anreicherungen:
- verschiedene Roh-Labels, wie viele davon nur einmal vorkommen, die 20 häufigsten;
- Chats je Bereich, Chats ohne Bereich, Themen je Chat.

Bei den Kosten zählt es Input- und Output-Tokens gesamt und je Chat (Median, Maximum), dazu die
Sekunden je Chat (Spalte `seconds`). Daraus hochrechnen: einmal alles anreichern (736 Chats) und die Wochenlast
(10–15 neue Chats). Das Einpendeln der Themen misst erst das Tor nach M2.

- [x] **Step 8: Weg bis Hindsight (kurz)**

Ein-Chat-SSOT, damit nur ein Dokument die Bank erreicht. Der Chat ist
`B = claude-chat:85ed2d0345dc8c7dbd20858954bd1356` (2 Events, 1 Zweig, synchron, aus T bekannt):

```bash
export HS=http://192.0.2.10:30007 B=claude-chat:85ed2d0345dc8c7dbd20858954bd1356
python3 -I -c 'import json,sys; [sys.stdout.write(l) for l in open(sys.argv[2],encoding="utf-8") if json.loads(l).get("document_id")==sys.argv[1]]' "$B" "$W/v1.jsonl" > "$W/one.jsonl"
cd "$WT" && PYTHONPATH=$PWD python3 -m spine import "$W/one.jsonl" --db "$W/one.db"
```

`$W/one.toml` hat `db = "one.db"`, denselben `[enrich]`-Block wie `$W/m1.toml` und einen Sink
`own` mit `provider = "hindsight"`, `base_url = "$HS"`, `bank = "m1_areas_test"` und `api_key` aus
`$W/.token`, ohne `async_sources`. Dann nacheinander:
1. `spine sync --config "$W/one.toml"`
2. `spine enrich --config "$W/one.toml"`
3. `spine sync --config "$W/one.toml"`

Expected:
- `imported events=2`.
- Lauf 1: `deferred=1 items=0`, die Warnung nennt `spine enrich`; `GET …/banks/m1_areas_test/documents`
  ist leer oder die Bank existiert nicht.
- Lauf 2: `enriched=1`.
- Lauf 3: `items=1 failed=0`. `GET …/banks/m1_areas_test/documents/<B>` zeigt `tags` gleich den
  Bereichen der Anreicherung.

- [x] **Step 9: Ergebnisse festhalten und aufräumen**

Ergebnisse unter diesem Task eintragen. In Spec §5.9, Zeile M1, das Tor als bestanden vermerken,
mit Datum, Zahlen und den Befunden aus Step 6. Bei einem Befund entscheidet der Nutzer, was
nachgesteuert wird (Prompt, Bereiche, Modell), bevor M2 beginnt. Mit OK des Nutzers die Bank
`m1_areas_test` löschen (`DELETE …/banks/m1_areas_test`) und `rm -rf "$W"` (enthält SSOT-Kopie und
Tokens).

- [x] **Step 10: Commit**

```bash
git add docs/superpowers/specs/2026-11-10-v2-wiki-team-app-design.md docs/superpowers/plans/2026-11-11-v2-m1-anreicherung.md
git commit -m "docs(spec): Tor von M1 gegen echte Daten nachgewiesen"
```

**Ergebnis (2026-11-11/12): Tor bestanden.** Zusammenfassung mit allen Zahlen in Spec §5.9. Hier
die Einzelheiten der Läufe (alle aus dem Worktree, `SSL_CERT_FILE=/etc/ssl/cert.pem`, `$W/m1.toml`
mit den Werten aus Task 1):

| Lauf | Bereiche | total | enriched | skipped | failed | repaired | Input / Output | s |
|---|---|---|---|---|---|---|---|---|
| Step 3: `--limit 40` | erste Liste | 736 | 39 | 0 | 1 (Reset) | 0 | 481K / 55K | 258 |
| Step 4: `--since 2026-07-10` | erste Liste | 110 | 68 | 39 | 3 (2× Reset, 1× `length`) | 1 | 541K / 94K | 905 |
| Nachlauf der 3 | erste Liste | 3 | 3 | 0 | 0 | 0 | 108K / 6K | 22 |
| Step 5.1: zwei lange Chats ganz | erste Liste | 2 | 2 | 0 | 0 | 0 | 308K / 5K | 31 |
| Step 5.2: geteilt (`max_input_tokens = 80000`) | erste Liste | 2 | 2 (je 3 Teile) | 0 | 0 | 0 | 319K / 16K | 68 |
| `--all --since 2026-07-10` | neue Liste | 110 | 108 | 0 | 2 (`length`) | 6 | 1,11M / 168K | 630 |
| zwei lange Chats ganz | neue Liste | 2 | 2 | 0 | 0 | 0 | 308K / 6K | 37 |
| Nachlauf der 2 mit `--all` | neue Liste | 2 | 2 | 0 | 0 | 0 | 130K / 5K | 18 |

Abweichungen vom Plan, jeweils mit Grund:
- Step 2: Export aus dem Worktree statt aus `$MAIN` (der Export ist auf dem Zweig unverändert;
  Prüfungen laufen nur im Worktree). Ergebnis wie erwartet: 15.138 Events, 736 Chats, 110 seit dem
  10.07.
- Step 3/4: Der Zähler zeigt `total=736` bei `--limit 40`, weil alle Chats Kandidaten sind und
  `--limit` nur begrenzt, wie viele ans LLM gehen (`left=696`). Step 4 zeigt `skipped=39` statt 40,
  weil der in Step 3 gescheiterte Chat erneut drankam und diesmal durchging.
- Bereichsliste (Step 2): erst `homelab`, `ai`, `garden`, `medai`, `baking`; nach den Läufen ließ
  der Nutzer `gaming` und `diy` ergänzen und `medai` streichen (21 → 1 Chat ohne Bereich). Danach
  wurden alle 112 Chats mit `--all` neu angereichert und die Stichprobe neu gezogen (dieselben 50
  Chats, Seed 20261111).
- Step 6: Der Nutzer hat einen Teil der Stichprobe gelesen und keine Einzelzählung gemacht
  („einige gelesen, sehen soweit gut aus, Zusammenfassungen ganz ok“); das gilt als Ergebnis.
- Step 9: Bank `m1_areas_test` gelöscht (2026-11-12). `$W` bleibt auf Wunsch des Nutzers als
  Testbestand für M2 (SSOT-Kopie, 112 Anreicherungen, Tokens; `chmod 700`).

Befunde und Entscheidungen des Nutzers:
- `Connection reset by peer` bei etwa 3 % der Aufrufe, vorübergehend → der Client wiederholt einen
  Aufruf einmal bei einem Verbindungsabbruch, nicht bei HTTP-Fehlern oder Timeouts (Plan-Änderung
  an Task 4, Commit `ae81fc3`).
- `finish_reason=length` durch eine Leerzeichen-Schleife der Schema-Decodierung (6.946 Tabs in
  11.131 Zeichen), nicht deterministisch, etwa 1,3 % → so lassen; der nächste Lauf holt den Chat nach.
  Geprüft und verworfen: vLLMs `structured_outputs` mit `disable_any_whitespace` (kommt durch
  LiteLLM, ersetzt aber das Schema aus `response_format`; bräuchte provider-spezifischen Code).
- Reparaturen fast nur wegen Themenpfaden mit vier Segmenten (`gaming/world-of-warcraft/wotlk/…`)
  → Prompt in M2 schärfen.
- `hard_facts`: im Schnitt 6 je Chat, Ausreißer bis 99 in einem Versuch; ihnen fehlen Ort (Host,
  Instanz), Status (Ist-Stand oder besprochen) und Herkunft; Zurückgerufenes aus der Facts-Wiki
  und Commit-Hashes landen darin; `topic` wird nicht geprüft (`honcho/ports`) → mit M2 nachziehen.
- Scheitert ein Chat bei `spine enrich --all` nach einer Änderung der Bereichsliste, behält er sein
  altes, weiter aktuelles Ergebnis; die IDs aus den `FAILED`-Zeilen erneut mit `--all` anreichern
  (steht seit Task 10 in der README).
- Prompts und `chars_per_token` gehören in die Konfiguration → Task 10 (Variante A).

Offen für später (nicht M1):
- vor dem Umstieg: Sink-Filter `medai` auf dem Mini; ein dauerhaft scheiternder Chat erreicht
  Hindsight nie (Spec §10);
- `pip install .` scheitert an den drei Top-Level-Paketen (`spine`, `spike`, `knowledge`); erst mit
  `[tool.setuptools.packages.find] include = ["spine*"]` landen die mitgelieferten Prompt-Dateien
  im Wheel;
- die README sollte aufgeteilt werden.
