# Pipeline-Seite der Proxy-Kompatibilität – Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Ziel:** Spine sagt überall `tags` statt `areas`, `spine.toml` spricht die gemeinsame Config-Sprache
mit dem knowledge-proxy (Verbindungen `[wikis.*]`/`[hindsight.*]`, Rollen `[sinks.<name>]`, eine
Namensregel, die Home-Wiki immer lokal), und jede von Spine geführte Wiki trägt in
`wiki-schema.toml`, was der Proxy zum Lesen braucht.

**Architektur:** `config_from_text` löst die Verweise einer Sink auf ihre Verbindung auf und füllt
damit die **bestehenden** Felder von `SinkConfig` (`web_url`, `forge`, `branch`, `token_*`,
`base_url`, `api_key_*`) plus das neue `repo_url`. Der Rest des Kerns bleibt unberührt. Die App liest
und schreibt die neue Form über tomlkit. Die Vorlage `wiki-schema.toml` bekommt die neuen Schlüssel
erst in Task 3, nachdem der Proxy sie kennt.

**Tech Stack:** Python 3.14 (nach dem laufenden Update), stdlib `tomllib` im Kern, `tomlkit` + Flask
in der App, pytest.

**Spec:** `docs/superpowers/specs/2026-11-24-v2-proxy-kompatibilitaet-design.md` (§5.2, §5.8, §5.9, §5.10)

## Wann gestartet wird

- Beide Voraussetzungen sind erfüllt (2026-11-24): Python 3.14 und Vereinfachung Stufe 1 sind in
  `v2/develop` (`5195691`), dieser Branch ist darauf gerebased; Plan 14 ist im Proxy-`main`
  (`8c90745`), der Proxy kennt also `anchors`, `managed_by`, `skip_rules` und `INDEX.md`. Die
  Zeilennummern unten sind vom Stand `6de1380`; sie verschieben sich, die Namen nicht.

## Global Constraints

- **`tags` überall** (Task 0): kein `area`/`areas`/„Bereich“ mehr in Code, Dateinamen, Config,
  Kopf der Chat-Datei, App-Texten und Doku. Themen bleiben `topics`.
- Die Home-Wiki ist immer lokal: kein `wiki = …`, kein `approval = "manual"`, kein `tags`-Filter.
- Namen von Sinks und Verbindungen: `^[a-z][a-z0-9_]{0,39}$`, im Kern und in der App gleich.
- Neue Top-Level-Schlüssel: `sinks`, `wikis`, `hindsight`; `sink` entfällt (bleibt ein unbekannter
  Schlüssel, ohne eigenen Hinweis auf die alte Form).
- `[wikis.<name>]`: `web_url` (Pflicht), `repo_url` (Pflicht, keine Vorgabe), `forge` (Pflicht,
  `forgejo`|`gitlab`), `branch` (Vorgabe wie heute `DEFAULT_BRANCH`), `token_env`/`token_file`
  (wie heute `_secret_source`), `description` (optional, Text; Spine liest ihn nur ein).
- `[hindsight.<name>]`: `url` (Pflicht, geprüft wie heute `base_url`), `token_env`/`token_file`.
- Wiki-Sink: `wiki = "<verbindung>"` statt `forge`/`web_url`/`branch`/`token_*`; ohne `wiki` ist sie
  lokal (wie heute ohne `forge`). `mode`, `push_attempts`, `maintain_pages`, `home` bleiben in der Sink.
- Hindsight-Sink: `hindsight = "<verbindung>"` (Pflicht) und `bank`; `base_url`/`api_key_*` gibt es
  dort nicht mehr. Der Radar-Sink bleibt unverändert (`base_url`, `bank`, `api_key_*`).
- `provider` bleibt Pflicht in jeder Sink.
- Keine Migrationshilfen, keine Migrationshinweise in Code oder Doku (V2 ist vor Version 1). Der
  Nutzer stellt seine `spine.toml` von Hand um.
- Alle Tests: `uv run --extra app --with pytest pytest` (ohne `--with pytest` werden die App-Tests
  still übersprungen).

## Review Focus

1. Zwei Hindsight-Sinks verweisen auf **dieselbe** `[hindsight.x]` mit verschiedenen Banken: beide
   laufen; die Prüfung „Bank geteilt“ (`summary_bank_shared`, `manual_bank_shared`) greift weiter nach
   `(provider, bank)`.
2. Ein relatives `token_file` in einer Verbindung gilt relativ zum Ordner der `spine.toml`, wie heute
   in einer Sink; Sicherung (`forbidden_paths`, `_missing_secrets`) sieht es.
3. Eine Verbindung, die keine Sink nutzt, ist erlaubt (der Proxy braucht sie vielleicht); ein Verweis
   auf eine fehlende Verbindung ist ein ConfigError, der Sink und Verbindung nennt.
4. Die App löscht eine Sink: ihre Verbindung geht nur mit, wenn keine andere Sink sie nennt.
5. Die App benennt eine Wiki ohne manuelle Freigabe um: Sink-Tabelle und gleichnamige Verbindung
   ziehen mit, der Verweis `wiki = …` stimmt danach.

6. Eine Wiki bringt eine alte `_meta/areas.txt` mit: sie wird nicht mehr gelesen; ohne
   `_meta/tags.txt` bringt die Wiki keine Tags mit (keine stille Doppel-Logik für den alten Namen).

---

### Task 0: `areas` heißt überall `tags`

**Files:**
- Rename: `spine/enrich/areas.py` → `spine/enrich/tags.py`, `areas.txt.example` → `tags.txt.example`,
  `tests/test_enrich_areas.py` → `tests/test_enrich_tags.py`, `tests/test_enrich_effective_areas.py` →
  `tests/test_enrich_effective_tags.py`, `tests/test_app_settings_areas.py` → `tests/test_app_settings_tags.py`
- Modify: alle Dateien aus `grep -rli area spine spine_app tests docs/*.md README.md spine.toml.example`
  (rund 100), darunter `spine/config.py` (`[enrich] areas`), `spine/wiki/chatfile.py:104` (Kopf
  `areas`), `spine/wiki/templates/wiki-schema.toml` (Pflichtfeld), `spine/messages.py`, beide
  i18n-Kataloge, die App-Templates
- Prompts: `spine/enrich/prompts/*.md` nennen das Feld der LLM-Antwort; es heißt `tags`, und
  `ENRICH_VERSION` wird erhöht (bumps sind im Prototyp billig)

**Interfaces:**
- Produces: `[enrich] tags` (Pfad der Liste), `_meta/tags.txt`, Kopf der Chat-Datei `tags`,
  `Enrichment.tags`, Modul `spine.enrich.tags` mit `read_effective_tags` (vorher
  `read_effective_areas`); Meldungscodes mit `tag` statt `area`. Sink-Filter `tags`/`include_untagged`
  bleiben, wie sie sind. Der Schlüssel im JSON `enrichments.result` heißt `tags`
  (`spine/enrich/store.py:51`, `:118`); eine Spalte `areas` gibt es nicht. Alte Zeilen werden nicht
  umgeschrieben und nicht abgefangen (Handarbeit unten); das SSOT-Schema bleibt unberührt.
- App-Texte: „Bereich(e)“ → „Tag(s)“ (de), „area(s)“ → „tag(s)“ (en).

- [ ] **Step 1:** Umbenennen (`git mv` für Dateien, dann Ersetzen in Code, Tests, Texten, Doku); die
  Unterscheidung im Doku-Text: „Tags (feste Liste, Routing) und Themen (vom LLM, werden Seiten)“.
- [ ] **Step 2:** `grep -rniw 'areas\?\|bereich\(e\)\?' spine spine_app tests docs/*.md README.md spine.toml.example tags.txt.example`
  liefert keine Treffer mehr (außer Historie in `docs/superpowers/`).
- [ ] **Step 3:** Test für Review Focus 6: eine Wiki mit nur `_meta/areas.txt` bringt keine Tags mit.
- [ ] **Step 4:** Run: `uv run --extra app --with pytest pytest -q` → PASS
- [ ] **Step 5:** In `docs/superpowers/reviews/2026-11-24-v2-komplexitaet.md` unter „Entscheidungen“ eine
  Zeile: „2026-11-24: Kein Umbau der Anreicherung (Einordnen/Zusammenfassen); K18 bleibt gültig. Home-Wiki
  immer lokal; `areas` heißt `tags`. Siehe `specs/2026-11-24-v2-proxy-kompatibilitaet-design.md` §5.10.“
- [ ] **Step 6: Commit** `refactor!: areas are tags everywhere`

### Task 1: Kern liest die neue Form

**Files:**
- Modify: `spine/config.py` (Schlüsselmengen 200-244, `SinkConfig` 50-87, `_parse_forge` 406-451,
  `_parse_sink` 454-527, Sink-Schleife in `config_from_text` 757-767, `_FORGE_NAME` 215 entfällt)
- Modify: `spine/messages.py` (Codes 196-300: Where-Strings `[[sink]] '{name}'` → `[sinks.{name}]`)
- Modify: `spine_app/i18n/en.toml`, `spine_app/i18n/de.toml` (`[core.config]`, alle Texte mit `[[sink]]`)
- Modify: `spine/wiki/forge.py` (`clone_url`), `spine/wiki/init.py` (`init_wiki`), `spine/wiki/remote.py`
  (`check_origin`), `spine/wiring.py` (`wiki_forge`), `spine/backup_config.py` (Label 304)
- Modify: `spine.toml.example`, `docs/sinks.md`, `docs/wiki.md`, `docs/architecture.md`,
  `docs/deleting.md`, `docs/extending.md`, `docs/app.md`, `README.md`
- Test: `tests/test_config.py`, `tests/test_config_messages.py`, `tests/cli_helpers.py` und alle
  Testdateien mit `[[sink]]` (Liste: `grep -l '\[\[sink\]\]' tests/`)

**Interfaces:**
- Produces: `SinkConfig.repo_url: str | None` (neu; gesetzt für Wikis mit Verbindung). Alle
  bisherigen Felder behalten Namen und Bedeutung.
- Produces: `NAME = re.compile(r"[a-z][a-z0-9_]{0,39}")` in `spine/config.py`; die App nutzt genau
  diese Konstante (sie importiert schon `home_of` aus `spine.config`).
- Produces: Meldungscodes `config.bad_name` (Parameter `kind` ∈ {sink, wiki, hindsight}, `name`),
  `config.unknown_connection` (`sink`, `kind`, `connection`), `config.connection_keys` (unbekannte
  Schlüssel einer Verbindung), `config.sinks_not_tables`. Es entfallen `forge_name`,
  `sink_without_name`, `sink_not_table`, `duplicate_sink` (TOML schließt doppelte Namen aus).
- Produces: `Forge.clone_url()` entfällt; Klon-URL ist `sink.repo_url`.
  `check_origin(repo: Path, repo_url: str) -> None`.

- [ ] **Step 1: Failing tests in `tests/test_config.py` schreiben**

```python
def test_wiki_sink_takes_its_connection(tmp_path):
    cfg = _write(tmp_path, '''
[wikis.team]
web_url = "https://git.example/t/wiki"
repo_url = "https://git.example/t/wiki.git"
forge = "forgejo"
token_file = "secrets/t"
[sinks.team]
provider = "wiki"
wiki = "team"
repo = "wikis/team"
''')
    s = cfg.sinks["team"]
    assert (s.web_url, s.forge, s.branch) == ("https://git.example/t/wiki", "forgejo", "main")
    assert s.repo_url == "https://git.example/t/wiki.git"
    assert s.token_file == tmp_path / "secrets/t"

def test_wiki_connection_needs_repo_url(tmp_path): ...   # ohne repo_url → ConfigError (fehlender Schlüssel)

def test_two_hindsight_sinks_share_one_server(tmp_path):
    # [hindsight.mini] url + token_file; [sinks.a] bank="a", [sinks.b] bank="b", beide hindsight="mini"
    assert cfg.sinks["a"].base_url == cfg.sinks["b"].base_url == "http://h:8888"
    assert cfg.sinks["a"].api_key_file == cfg.sinks["b"].api_key_file

@pytest.mark.parametrize("name", ["Team", "team-wiki", "t.w", "_t", "1t", "a" * 41])
def test_names_follow_one_rule(tmp_path, name): ...      # als Sink- und als Verbindungsname: ConfigError code config.bad_name

def test_unknown_connection_names_sink_and_connection(tmp_path): ...   # wiki = "nope" → config.unknown_connection
def test_hindsight_sink_needs_a_connection(tmp_path): ...             # base_url in [sinks.x] → unknown key
def test_unused_connection_is_fine(tmp_path): ...
def test_old_sink_array_is_an_unknown_top_level_key(tmp_path): ...
def test_radar_keeps_its_inline_connection(tmp_path): ...
@pytest.mark.parametrize("extra", ['wiki = "team"', 'approval = "manual"', 'tags = ["x"]'])
def test_home_wiki_is_local_only(tmp_path, extra): ...   # [sinks.home] home = true plus extra → ConfigError
```

In `tests/test_config_messages.py` je Code einen Fall in `CASES` (Muster wie bestehende), die
entfallenen Codes streichen.

- [ ] **Step 2: Tests laufen lassen, sie scheitern**

Run: `uv run --extra app --with pytest pytest tests/test_config.py -k "connection or names_follow or hindsight_sink or radar_keeps or old_sink or repo_url" -q`
Expected: FAIL (KeyError `sinks` / unbekannter Schlüssel).

- [ ] **Step 3: Parser umbauen**

- `_TOP_LEVEL_KEYS`: `sink` → `sinks`, dazu `wikis`, `hindsight`.
- Verbindungen zuerst parsen: `_parse_wiki_connection(name, table, config_dir) -> dict` und
  `_parse_hindsight_connection(name, table, config_dir) -> dict`, beide mit `_reject_unknown_keys`,
  Namensregel, `_secret_source(table, "token", …)`. Für Wikis prüft `FORGES[forge].parse_web_url`
  die `web_url` wie heute in `_parse_forge`.
- `_parse_sink(name, s, config_dir, wikis, hindsights)`: Name ist der Tabellenschlüssel; der Verweis
  wird aufgelöst und in die bestehenden Felder geschrieben (`token_*` der Verbindung → `api_key_*` bei
  Hindsight). `WIKI_FORGE_KEYS` verliert `forge`, `web_url`, `branch`, `token_env`, `token_file` und
  bekommt `wiki`; `SINK_PROVIDER_KEYS["hindsight"]` verliert `base_url`, `api_key_env`,
  `api_key_file` und bekommt `hindsight`. `_parse_forge` arbeitet danach auf den aufgelösten Werten;
  die Regel „`mode`/`push_attempts` nur mit Forge“ bleibt.
- Where-Strings `f"[sinks.{name}]:"`.
- `_check_wikis`: eine Wiki mit `home = true` hat kein `wiki`, kein `approval = "manual"` und keinen
  `tags`-Filter (Code `config.home_not_local`). Die Regeln, die heute einen Filter der Home-Wiki
  voraussetzen (`wiki_without_tags`, `sink_without_tags`, `areas_not_home`, `untagged_not_home`), fallen
  weg; ihre Tests auch.

- [ ] **Step 4: Klon und `origin` auf `repo_url` umstellen**

`init_wiki` klont `sink.repo_url`; `check_origin(repo, repo_url)` verlangt `git remote get-url origin
== repo_url` (exakt, keine Normalisierung). Bestehende Tests in `tests/test_wiki_init.py` und
`tests/test_wiki_remote.py` anpassen; neue Tests: gleiche URL passt, dieselbe URL ohne `.git` nicht.

- [ ] **Step 5: Alle Testfixtures auf die neue Form bringen**

Ein Einmal-Skript im Scratchpad (nicht ins Repo) wandelt `[[sink]]`-Blöcke mit `name = "x"` in
`[sinks.x]` um und zieht `forge`/`web_url`/`branch`/`token_*` einer Wiki-Sink in `[wikis.x]`,
`base_url`/`api_key_*` einer Hindsight-Sink in `[hindsight.x]`; eine Wiki-Verbindung bekommt
`repo_url = web_url + ".git"` als ausgeschriebenen Wert. Namen mit `-` werden `_`
(`team-wiki` → `team_wiki`, `my-test-wiki` → `my_test_wiki`, `team-ada` → `team_ada`), auch in
erwarteten Ausgaben. Was das Skript nicht trifft (Strings, die TOML zusammensetzen, z. B.
`_sink(name, body)` in `test_config_messages.py`, `ONE_SINK`/`WIKI` in `tests/cli_helpers.py`), von
Hand. Danach: `grep -rn '\[\[sink\]\]' tests spine spine_app` liefert nur noch Treffer in `spine_app`
(Task 2).

- [ ] **Step 6: Kern-Tests laufen lassen**

Run: `uv run --extra app --with pytest pytest -q --ignore-glob='tests/test_app_*'`
Expected: PASS.

- [ ] **Step 7: Beispiel und Doku**

`spine.toml.example` und die genannten `docs/*.md` auf die neue Form; Zeile 151 (alte Namensregel)
nennt die neue. `docs/wiki.md` beschreibt `repo_url`. Keine Sätze über die alte Form.
`tests/test_example_config.py` (falls vorhanden) bzw. der Test, der das Beispiel lädt, muss grün sein.

- [ ] **Step 8: Commit**

```bash
git add -A spine tests docs spine.toml.example README.md spine_app/i18n
git commit -m "feat(config)!: [sinks.<name>] tables and shared [wikis.*]/[hindsight.*] connections"
```

### Task 2: Die App liest und schreibt die neue Form

**Files:**
- Modify: `spine_app/config_edit.py` (`tables`, `append_table`, `lay_over`, `keep_only` 97-146)
- Modify: `spine_app/web/settings/sinks.py` (`SINK_NAME` 68, `_NOT_IN_NAME` 73, `suggested_name`
  437-443, `save_wiki` 261-304, `remove_wiki` 316-328, `save_hindsight` 333-380, `remove_hindsight`
  383-389, `_named_sink` 469-474, `_drop_sink` 486-491, `_WikiInput.write` 508-572)
- Modify: `spine_app/queries/settings.py` (`read_settings` 196-261, `area_names` 454-467, `_wiki`
  522-551, `_hindsight` 564-572)
- Modify: `spine_app/home_wiki.py` (`HOME_SINK`, `ensure_home_wiki` 25-58)
- Modify: `spine_app/i18n/en.toml`, `de.toml` (`settings.sinks.errors.name_rule`, `taken`,
  `config_edit.not_tables`, `by_hand_html`, `no_sink_text_html`)
- Test: `tests/test_app_settings_web.py`, `tests/test_app_config_edit.py`, `tests/test_app_home_wiki.py`
  und die übrigen `tests/test_app_*.py` mit `[[sink]]`

**Interfaces:**
- Consumes: die Form aus Task 1; `spine.config.NAME`.
- Produces: `named_tables(doc, key) -> tomlkit.items.Table` (legt `[key]` als Super-Tabelle an, wenn
  sie fehlt; ein Nicht-Tabellen-Wert → `ConfigRejected(not_tables)`),
  `set_named(doc, key, name, values: dict) -> None`, `drop_named(doc, key, name) -> None` (entfernt
  `[key]`, wenn leer). `tables`/`append_table` bleiben nur für `[[knowledge]]`.
- Entscheidung (Claude): Die App nennt die Verbindung einer Sink so wie die Sink. Von Hand geteilte
  Verbindungen liest sie korrekt; beim Speichern einer Sink schreibt sie die Verbindung, auf die
  `wiki`/`hindsight` zeigt.

- [ ] **Step 1: Failing tests**

```python
@pytest.mark.parametrize("typed, proposed", [("My Wiki", "my_wiki"), ("team-wiki", "team_wiki"),
                                             ("Größe", "groesse"), ("1abc", "abc")])
def test_suggested_name(typed, proposed): ...

def test_new_wiki_writes_connection_and_sink(client, instance): ...
    # nach dem Speichern: data["wikis"]["team"]["web_url"] == …, data["sinks"]["team"]["wiki"] == "team"
def test_removing_a_sink_keeps_a_shared_connection(client, instance): ...
    # zwei Hindsight-Sinks auf [hindsight.mini]; eine entfernen → [hindsight.mini] bleibt
def test_rename_moves_sink_and_its_connection(client, instance): ...
def test_home_wiki_lands_in_sinks_home(instance): ...   # tomllib.loads(text)["sinks"]["home"] == HOME_SINK ohne "name"
def test_settings_read_a_hand_shared_connection(instance): ...   # zwei Sinks, eine Verbindung → beide Formulare zeigen url/bank
```

- [ ] **Step 2: Tests scheitern**

Run: `uv run --extra app --with pytest pytest tests/test_app_settings_web.py tests/test_app_config_edit.py tests/test_app_home_wiki.py -q`
Expected: FAIL.

- [ ] **Step 3: `config_edit` um benannte Tabellen ergänzen; Formulare und Lesen umstellen**

`SINK_NAME` entfällt, die App prüft mit `spine.config.NAME`; `_NOT_IN_NAME = re.compile(r"[^a-z0-9_]+")`;
`suggested_name` ersetzt Läufe anderer Zeichen durch `_`, streicht führende Ziffern und `_`.
`save_wiki`/`save_hindsight` schreiben Verbindung (`[wikis.<n>]`: `web_url`, `repo_url`, `forge`,
`branch`, `token_file`; das Wiki-Formular bekommt ein Pflichtfeld „Klon-URL“; `[hindsight.<n>]`: `url`, `token_file`) und Sink. Die Hindsight-Form zeigt weiter
„Server-URL“ und „Bank“; die URL steht jetzt in der Verbindung. Geheimnis-Dateinamen
(`wiki-{name}-token`, `hindsight-{name}-key`) bleiben.

- [ ] **Step 4: Übrige App-Tests umstellen** (das Skript aus Task 1 Step 5 wiederverwenden)

- [ ] **Step 5: Ganze Suite**

Run: `uv run --extra app --with pytest pytest -q`
Expected: PASS, keine übersprungenen App-Tests.

- [ ] **Step 6: Im Browser prüfen**

App starten (Skill `run` bzw. `spine-app` gegen eine Test-Instanz), eine Wiki und eine Bank anlegen,
umbenennen, entfernen; danach `spine.toml` lesen: neue Form, keine `[[sink]]`.

- [ ] **Step 7: Commit**

```bash
git add -A spine_app tests
git commit -m "feat(app)!: settings write [sinks.*] with their [wikis.*]/[hindsight.*] connections"
```

### Task 3: `wiki-schema.toml` für den Proxy (erst nach dem Proxy-Merge)

**Files:**
- Modify: `spine/wiki/templates/wiki-schema.toml`
- Modify: `spine/sink/wiki.py` (`_write_derived` 527-560: die Vorlage wird heute unverändert kopiert)
- Modify: `docs/wiki.md` (Abschnitt zu `wiki-schema.toml`, 256-272)
- Test: `tests/test_wiki_pagefile.py` (`test_shipped_schema_files_parse` 481-497), `tests/test_sink_wiki.py` (32, 506-507)

**Interfaces:**
- Consumes: im Proxy (Plan `2026-11-24-plan-14-pipeline-v2-lesen.md`, Tasks 1-3) die Schlüssel
  `anchors = "forgejo" | "gitlab"`, `managed_by = "spine"` und `[types.<t>] skip_rules = [<code>…]`;
  `INDEX.md` als Index (Proxy Task 1).
- Produces: `render_wiki_schema(forge: str | None) -> str` in `spine/wiki/pagefile.py`
  (`anchors = "gitlab"` für `forge == "gitlab"`, sonst `"forgejo"`).

- [ ] **Step 1: Failing tests**

```python
def test_schema_for_a_gitlab_wiki():
    data = tomllib.loads(render_wiki_schema("gitlab"))
    assert data["anchors"] == "gitlab" and data["managed_by"] == "spine"
    assert data["types"]["chat"]["frontmatter"]["required"] == ["type", "chat_id", "source", "chat_date", "content_fingerprint", "tags", "topics"]
    assert data["types"]["chat"]["skip_rules"] == ["PLACEHOLDER"]
    assert "INDEX.md" not in data["ignore"]

def test_local_wiki_gets_forgejo_anchors(): assert tomllib.loads(render_wiki_schema(None))["anchors"] == "forgejo"
```

`test_sink_wiki.py` vergleicht die geschriebene Datei mit `render_wiki_schema(sink.forge)` statt mit
der Vorlage.

- [ ] **Step 2: Tests scheitern** — Run: `uv run --extra app --with pytest pytest tests/test_wiki_pagefile.py tests/test_sink_wiki.py -q` → FAIL

- [ ] **Step 3: Vorlage mit Platzhalter `{anchors}`, `render_wiki_schema`, `_write_derived` nutzt es**

`WikiSink` kennt seine Forge über den Konstruktor (`_build_wiki` reicht `c.forge` durch).

- [ ] **Step 4: Gegen den echten Proxy prüfen**

Eine Test-Wiki neu schreiben lassen (`spine wiki rewrite --sink <name>` gegen eine Kopie), dann im
Proxy-Checkout: `uv run kp validate <klon>` → `0 errors`, keine `PLACEHOLDER`-Warnung in `chats/`.

- [ ] **Step 5: Ganze Suite** — `uv run --extra app --with pytest pytest -q` → PASS

- [ ] **Step 6: Commit**

```bash
git add spine/wiki spine/sink/wiki.py docs/wiki.md tests
git commit -m "feat(wiki): wiki-schema.toml tells the proxy anchors, skipped rules and that spine manages it"
```

## Handarbeit für den Nutzer (nicht ins Repo)

Nach Task 0: Die gespeicherten Anreicherungen tragen noch `areas`. Vor dem ersten Lauf die
Anreicherungen neu erzeugen (`spine enrich --all` bzw. „Alles neu zusammenfassen“ in der App) oder in
eine frische DB importieren; `_meta/areas.txt` in den eigenen Wikis in `_meta/tags.txt` umbenennen und
`[enrich] areas` in `spine.toml` in `tags`.

Nach Task 1: die eigene `spine.toml` (App-Instanz) von Hand umstellen oder die beiden Test-Wikis
löschen und in der App neu anlegen; Sinks mit `-` im Namen bekommen `_` (das ändert bei `pr_only` den
Branch `spine/<name>` und die Schlüssel offener Freigaben).
