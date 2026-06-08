# Config-getriebene Import-/Sync-Ergonomie — Design

> Status: **Brainstorm-Ergebnis (2026-06-08), bereit zum Review.** Drei kleine, zusammen-
> hängende Ergonomie-Features nach dem ersten **realen** Datenimport. **Keine Schema-/SSOT-
> Änderung** — der append-only `events`-Pfad, `Event`/`RawEvent`, content-hash, `prev_id`-Kette,
> `finalize`, `export`/`import` und die Sink-Projektion bleiben byte-gleich. Betroffen sind nur
> der **Ingest↔Normalizer-File-Discovery-Seam**, eine **neue `config.py`** und die **CLI**.
>
> Treibt keine Kern-Feature-Roadmap direkt, sondern macht den **realen Betrieb** (echter
> Perplexity- + ChatGPT-Import in *eine* Bank) mit zwei einfachen Kommandos bedienbar.
> Runtime bleibt **stdlib-only**: `tomllib` ist seit Python 3.11 stdlib (Projekt: `>=3.11`,
> lokal 3.13).

## 1. Ziel & Motivation

Nach dem ersten echten Import sind drei Reibungspunkte aufgefallen:

1. **ChatGPT-Import braucht den exakten Dateipfad** (`.../conversations.json`), während
   Perplexity auf den **Ordner** zeigen darf. Ursache: `ingest._iter_files` globt fest `*.md`.
2. **Jeder Lauf wiederholt dieselben Argumente** (DB-Pfad, Wissens-Ordner + deren Format,
   Hindsight-URL + Token). Gewünscht: einmal in eine Config schreiben, dann Import **und** Sync
   mit je einem einfachen Kommando — und, weil Ingest billig ist, optional **beides in einem**.
3. **Sync ist still.** Jeder `upsert` ist ein blockierender HTTP-POST (`async=false`); bei
   vielen Konversationen gibt es bis zum Schluss-Summary keinerlei Fortschritt.

## 2. Scope & Non-Goals

**In Scope:** Per-Normalizer-File-Discovery (F1); `spine.toml`-Config + CLI-Overloading +
kombiniertes Kommando (F2); Per-Konversation-Fortschritt im Sync (F3).

**Non-Goals (YAGNI):**
- Keine ENV-Variablen-Interpolation in der Config (`${VAR}`) — Token steht direkt in der Datei,
  Datei ist gitignored.
- Kein per-Eintrag-`strict` in der Config — `--strict` bleibt eine Flag für den Einzel-Ingest.
- Kein Secrets-Manager, kein Keyring.
- Keine Bild-/Multimodal-Behandlung (unverändert v2).
- Keine Schema-/SSOT-Änderung, kein Eingriff in `finalize`/`export`/`sink/render`.

**Pre-v1:** Breaking Changes an CLI-Defaults sind OK; keine Migrations-Shims.

## 3. F1 — Per-Normalizer File-Discovery

**Problem:** `ingest._iter_files(path)` globt für Verzeichnisse hart `path.glob("*.md")`
(`src/spine/ingest.py:27`). ChatGPT-Exporte sind eine `conversations.json` → man muss heute
direkt auf die Datei zeigen.

**Lösung — Glob ans Normalizer-Protokoll hängen (symmetrischer Seam):**
- Neues Klassen-Attribut `files_glob: str` im `Normalizer`-Protocol.
  - `PerplexityNormalizer.files_glob = "*.md"`
  - `ChatGPTNormalizer.files_glob = "conversations.json"`
- `_iter_files(path, normalizer)`:
  - `path` ist Verzeichnis → `sorted(p for p in path.glob(normalizer.files_glob) if p.is_file())`
  - sonst → `[path]` (exakter Datei-Pfad funktioniert weiter).
- `ingest_path` reicht den bereits aufgelösten `normalizer` an `_iter_files` weiter.

**Warum exakter Name statt `*.json`:** Der ChatGPT-Export-Ordner enthält Geschwister
(`message_feedback.json`, `user.json`, `model_comparisons.json`, `chat.html`, Medien). Ein
`*.json`-Glob würde sie aufgreifen, `detect()` würde sie ablehnen → unnötiges `n_rejected`-
Rauschen. `conversations.json` trifft genau die eine Datei; `detect()` bleibt die Wache.

**Konsequenz für neue Normalizer:** Ein neues Modul deklariert `files_glob` neben
`source`/`detect`/`parse` — eine Zeile mehr, kein Eingriff in `ingest`. Doku-Notiz in
`docs/extending.md`.

## 4. F2 — `spine.toml`-Config + CLI-Overloading

### 4.1 Format & Ort
- **TOML**, gelesen via stdlib `tomllib` (kein neues Runtime-Dependency).
- **Auto-Quelle:** `--config` ist **nicht** pflicht. Ohne `--config` sucht jedes Kommando
  `./spine.toml` im aktuellen Verzeichnis.
  - Vorhanden → laden.
  - **Nicht** vorhanden → **kein** Fehler an sich (Config ist optional). Ein reiner Einzel-Lauf
    mit allen nötigen Flags (`spine ingest PFAD --source …`) läuft komplett **ohne** Config. Erst
    wenn ein benötigter Wert weder per Flag noch aus einer (fehlenden) Config kommt → Fehler
    (s. §4.4/§6).
  - Mit **`--config PATH`** → genau diese Datei; fehlt sie → **harter Fehler** (eine bestimmte
    Datei wurde explizit verlangt). So bleibt ein Tippfehler im Pfad sichtbar, statt still auf
    `./spine.toml` zurückzufallen.
- Datei ist **gitignored** (Token + private Pfade). Committet wird ein `spine.toml.example`
  ohne echten Token.

### 4.2 Schema
```toml
# spine.toml — gitignored (enthält Token + private Pfade)
db = "spine.db"

[[knowledge]]
path   = "/abs/pfad/perplexity-exports"   # Ordner ODER Datei
format = "perplexity"

[[knowledge]]
path   = "/abs/pfad/chatgpt-export"        # Ordner; findet conversations.json (F1)
format = "chatgpt"

[sink]
provider = "hindsight"
base_url = "http://192.0.2.10:8989"
bank     = "knowledge"
api_key  = "…"
```

### 4.3 Neues Modul `src/spine/config.py`
- `@dataclass Config` mit Feldern: `db: str | None`, `knowledge: list[KnowledgeEntry]`,
  `sink: SinkConfig | None`; `KnowledgeEntry(path: str, format: str)`;
  `SinkConfig(provider, base_url, bank, api_key)`.
- `load_config(path: str | Path) -> Config` — liest TOML, validiert Struktur:
  - jede `[[knowledge]]` braucht `path` **und** `format`; `format` muss in `NORMALIZERS` sein
    (sonst `ConfigError` mit Liste gültiger Sources).
  - `[sink]` optional; wenn vorhanden, müssen die für den `provider` nötigen Felder da sein.
  - fehlende Datei → `ConfigError` mit klarer Botschaft.
- Reiner Parser/Validator, **keine** CLI-/IO-Seiteneffekte außer Datei-Lesen.

### 4.4 Präzedenz
**Explizite CLI-Flag > `spine.toml`-Wert > (Fehler).** Umsetzung: die config-füllbaren
Argparse-Defaults werden auf `None` gesetzt; nach dem Parsen füllt die CLI fehlende Werte aus
der Config. Danach gilt:

- **`db`** ist das **einzige** Feld mit eingebautem Default: unaufgelöst → `spine.db`.
- **`provider`, `base_url`, `bank`** sowie die `[[knowledge]]`-Einträge haben **keinen** stillen
  Default: unaufgelöst (weder Flag noch Config) → **klarer Fehler** (Exit ≠ 0), der sagt, welches
  Feld fehlt. Ein geratener Sink-Provider oder ein geratenes Ziel verschleiert nur einen
  Konfigurationsfehler.
- **`api_key`** ist die eine Ausnahme: unaufgelöst → `None` (= „keine Auth"), **kein** Fehler —
  ein unauthentifizierter Sink (`FakeSink`, lokaler Server) ist legitim. Der Server erzwingt Auth
  selbst.

### 4.5 Kommando-Oberfläche
- **`spine ingest`** *(ohne `path`/`--source`)* → ingestet **jeden** `[[knowledge]]`-Eintrag aus
  der Config nacheinander (je Eintrag ein `ingest_path`), gibt eine **Pro-Eintrag-Zusammen-
  fassung** + ein Gesamt-Summary aus. Mit explizitem `path` + `--source` verhält es sich
  **exakt wie heute** (Einzel-Lauf; Config nur für `--db`-Default).
- **`spine sync`** *(ohne `--base-url`/`--bank`/`--provider`/`--api-key`)* → füllt die Sink-Args
  aus `[sink]`. Explizite Flags überschreiben weiterhin.
- **`spine run`** → ingestet alle Config-Einträge **und** synct danach, in dieser Reihenfolge
  (das „beides in einem Kommando"). Teilt sich die Config-Auflösung mit `ingest`/`sync`.
  *(Name `run` ist vorläufig — Alternativen `update`/`refresh`; Entscheidung im Spec-Review.)*
- **`--config` auf *allen* Kommandos** (`ingest`/`sync`/`run`/`export`/`import`/`stats`),
  symmetrisch — sonst wundert sich der Nutzer, warum manche Kommandos die Config kennen und
  andere nicht. Jedes Kommando zieht aus der Config nur die für es relevanten Werte: `db`-Default
  überall; Sink-Args für `sync`/`run`; `[[knowledge]]` für `ingest`/`run`.

### 4.6 Verhalten bei Multi-Folder-Ingest
`ingest_path` bleibt unverändert die Einheit pro Eintrag (Pro-Datei-Atomarität, idempotenter
Append, `IngestSummary`). Die Schleife über `[[knowledge]]` aggregiert die Summaries; ein
fehlschlagender Eintrag (z.B. nicht existierender Ordner) wird klar gemeldet, stoppt aber per
Default nicht die übrigen Einträge (Sammel-Bericht am Ende). `--strict` (Einzel-Lauf-Semantik)
bleibt davon unberührt.

## 5. F3 — Sync-Fortschritt

In `SinkRunner.sync()` (`src/spine/sink/runner.py:31`) ist die Menge `touched` der berührten
Konversationen **vor** der Projektions-Schleife bekannt. Daraus eine Per-Konversation-Zeile:

```
[12/40] <document_id> → 2 items
```

- `N` = `len(touched)` (oben bekannt); `i` = laufender Index; pro Konversation die Zahl der
  in diesem Lauf upserteten Branch-Dokumente.
- **Engine bleibt print-frei:** `SinkRunner.__init__` bekommt einen optionalen
  `progress: Callable[[ProgressEvent], None] | None = None` (Default: No-Op). Die CLI übergibt
  einen Callback, der die Zeile druckt. Tests prüfen die **Callback-Sequenz**, nicht stdout.
- `replay()` nutzt denselben Pfad (ruft `sync()`), also Fortschritt auch beim Rebuild.
- Das bestehende Schluss-Summary (`new_events`/`conversations`/`items`) bleibt.

## 6. Fehlerbehandlung
- Explizites **`--config PATH` auf eine fehlende Datei** → harter Fehler (Exit ≠ 0), bevor
  irgendetwas läuft. Ein fehlendes **Default-`./spine.toml`** ist dagegen kein Fehler (s. §4.1).
- Config-getriebenes Kommando **ohne** auflösbare Config **und** ohne ausreichende Flags → klarer
  Fehler: „kein `spine.toml` gefunden; lege eines an, nutze `--config PATH`, oder gib die Flags
  explizit an" (Exit ≠ 0).
- Unbekanntes `format` in `[[knowledge]]` → `ConfigError` mit Liste gültiger Sources
  (aus `NORMALIZERS`).
- Fehlende Pflichtfelder in `[sink]` beim Sync → expliziter Fehler, welches Feld fehlt.
- Nicht existierender Ordner/leerer Glob bei einem `[[knowledge]]`-Eintrag → gemeldet im
  Sammel-Bericht; übrige Einträge laufen weiter (außer `--strict`).
- `api_key` bleibt optional auf Schema-Ebene (Server erzwingt Auth; Drift wird vom Sink-POST
  sichtbar).

## 7. Tests
- `test_config`: gültig; fehlende Datei; fehlende/leere `[[knowledge]]`-Felder; unbekanntes
  `format`; `[sink]`-Pflichtfelder; Defaults (`db` fehlt → `spine.db`).
- `test_cli_precedence`: explizite Flag schlägt Config schlägt Default (für `--db`, Sink-Args).
- `test_ingest_discovery`: Verzeichnis mit `*.md` (perplexity) vs. `conversations.json`
  (chatgpt); fremde `.json`-Geschwister werden **nicht** aufgegriffen; exakter Datei-Pfad
  funktioniert weiter.
- `test_ingest_all`: Multi-Eintrag-Aggregation; ein kaputter Eintrag stoppt die übrigen nicht.
- `test_sync_from_config`: Sink-Args aus `[sink]`; Flag-Override.
- `test_sync_progress`: Callback-Sequenz `[i/N] doc → k items` in korrekter Reihenfolge/Anzahl
  (gegen `FakeSink`).
- `test_run`: `run` ingestet **vor** Sync (Reihenfolge), nutzt Config.

## 8. Datei-/Code-Karte
- **Neu:** `src/spine/config.py` (`Config`/`KnowledgeEntry`/`SinkConfig`, `load_config`,
  `ConfigError`); `spine.toml.example` (committet); `.gitignore` += `spine.toml`.
- **Geändert:** `src/spine/normalizer/base.py` (`files_glob` im Protocol),
  `normalizer/perplexity.py` + `normalizer/chatgpt.py` (je `files_glob`-Attribut);
  `src/spine/ingest.py` (`_iter_files(path, normalizer)`); `src/spine/sink/runner.py`
  (`progress`-Callback); `src/spine/cli.py` (Config-Auflösung, optionale `ingest`-Args,
  Sink-Args aus Config, neues `run`-Kommando, `--config`-Flag, Progress-Callback).
- **Doku:** `docs/extending.md` (Normalizer braucht jetzt `files_glob`); `README.md`
  (Quickstart: Config + `spine run`); `docs/STATE.md` (Feature erledigt).
- **Unberührt (per `git diff` zu verifizieren):** `schema.py`, `log.py`, `export.py`,
  `sink/base.py`/`cursor.py`/`branches.py`/`render.py`/`hindsight.py`.

## 9. Entscheidungen (im Review bestätigt, 2026-06-08)
1. **Name des kombinierten Kommandos:** **`run`** — bestätigt.
2. **`--config` auf allen Kommandos:** **ja, symmetrisch** (`ingest`/`sync`/`run`/`export`/
   `import`/`stats`) — sonst wundert sich der Nutzer. S. §4.5.
3. **Token-Quelle:** in `spine.toml`, **gitignored** (`.gitignore += spine.toml`, committetes
   `spine.toml.example`); keine ENV-Interpolation. Bestätigt.
