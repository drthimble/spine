# Sink Tag-Routing + `require_tags` (Single-Sink-Increment) — Design

> Status: **DESIGN (2026-06-18) — Brainstorm abgeschlossen, vom Nutzer approved-pending-review.**
> Nächster Schritt: User-Review → `writing-plans` → TDD-Bau.
>
> **Kern-Entscheidung:** Ein Sink kann (a) per Tag **filtern**, welche Konversationen er pusht, und
> (b) eine Konversation **zurückhalten**, bis ihre Tags *settled* sind (getaggt **und** aktuell).
> Beides baut auf der bereits ausgelieferten LLM-Tagging-Projektion auf
> (`docs/superpowers/specs/2026-06-18-tagging-design.md`, esp. §11, der die Keys `[sink] tags` und
> `[sink] include_untagged` reserviert und das Modell „implicit untagged / Teilmengen eines
> Catch-all" festhält).

## 1. Ziel & Motivation

Konversationen tag-gefiltert in **getrennte Banks/Brains** schieben (Routing) — das §1.2-Nutzungsziel
der Tagging-Arbeit und ein Kernbaustein der Mehr-Brain-Plurality. Diese Runde liefert das auf der
**bestehenden Single-`[sink]`-Konfiguration**: kein Multi-Sink-Fan-out, sondern drei neue `[sink]`-Keys.
Routing auf mehrere Banks entsteht durch **mehrere `sync`-Läufe** mit unterschiedlichem `bank` + Filter;
der Cursor ist bereits `(provider, namespace=bank)`-gekeyt (`sink_cursors`, `sink_failures`), hält also
pro Bank einen unabhängigen Stand (Test `test_runner_cursor_independent_per_namespace`).

**Warum `require_tags` der eigentliche Primitiv ist (Korrektheit, nicht Hygiene):** Der Sync-Cursor
**advanced unbedingt** (`runner.py:84`) und inkrementelles Sync besucht eine Konversation nur erneut,
wenn sie **neue Events** hat. Tagging hängt **keine** Events an (es schreibt in Sidecar-Tabellen). Folge:
Wird eine Konversation **gepusht, bevor ihre Tags settled sind**, sieht der nächste Sync sie nie wieder —
sie ist **permanent fehl-geroutet** (z. B. ein medizinischer Chat, vor dem Taggen in die
`["Medical"]`-Bank gesynct, landet dort nie, obwohl er hingehört, **oder** landet ungetaggt irgendwo und
bleibt es). Deshalb:

- Ein **`[sink] tags`-Filter impliziert `require_tags`** — sonst korrumpiert er die Projektion irreversibel.
- `require_tags` steht **auch allein**: eine ungefilterte Catch-all-Bank, die will, dass **jedes**
  gepushte Dokument bereits Tags trägt (Tag-Such-Vollständigkeit im Brain), schaltet es explizit ein.

## 2. Architektur-Einordnung

Reine Erweiterung der **Output-Naht** (`spine/sink/`). Keine neue Datei, kein neues Subsystem: der
`SinkRunner` bekommt ein **Gate vor dem Push** und einen **Filter**, der `SinkConfig`/`_fill_sink_args`
drei optionale Felder. Es liest aus dem **bestehenden** `TagStore` (Tagging-Projektion) — dieselbe Naht,
die heute schon Tags ans Branch-Doc hängt (`runner.py:62-67`). **SSOT-Schema bleibt unberührt**; es kommt
**keine neue Tabelle** dazu (siehe §6). Optional bleibt der Default: ohne `tags`/`require_tags` verhält
sich Sync **byte-identisch zu heute**.

## 3. Config — drei neue, optionale `[sink]`-Keys

Geparst/validiert in `load_config` (`config.py:85-105`), Feld in `SinkConfig` (`config.py:21-29`):

| Key | Typ / Default | Bedeutung |
|---|---|---|
| `tags` | `list[str]` → `tuple`, `()` | Include-Filter, **OR/Overlap**-Semantik. Leer = kein Filter (heutiges Verhalten). |
| `include_untagged` | `bool`, `false` | Bei gesetztem `tags`: zusätzlich **settled** Konvs **ohne** passenden Tag pushen (Uncategorized-Sweep). Ohne `tags` ein No-op. |
| `require_tags` | `bool`, abgeleitet | **Effektivwert = `true`, wenn `tags` nicht leer; sonst der explizite Wert (Default `false`).** |

**Invariante (ein Ort, post-merge):** `tags` nicht-leer **erzwingt** `require_tags`. Ein **explizites**
`require_tags = false` **zusammen mit** nicht-leerem `tags` ist ein **Config-Fehler** (rc 2) — es würde
genau die permanente Fehl-Routing-Lücke aus §1 wieder aufreißen. Die Invariante + Effektivwert-Berechnung
läuft **nach** dem Flag>Config-Merge in `_fill_sink_args` (`cli.py:117-148`), da CLI-Overrides
(`--tags`, `--require-tags`) den gemergten Wert bestimmen. `load_config` validiert nur Typen.

`include_untagged = true` ohne `tags` → **Config-Fehler** (sinnlos; früh und klar abweisen statt still
ignorieren).

## 4. „Settled" = der Tagger würde **nicht** neu taggen  *(Detail — Brainstorm-Punkt 2)*

Dies ist das Herz des Gates. **Definition:** Eine Konversation ist **settled**, wenn sie eine
`document_tag_state`-Zeile hat **und** deren `content_fp` **und** `taxonomy_fp` *jetzt* noch stimmen —
m. a. W. **wenn `TagRunner` sie als „nicht stale" überspringen würde** (`tagger/runner.py:47-48`,
hier invertiert):

```
settled(doc) ⇔ state := tag_store.get_state(doc) ist not None
               AND state.content_fp  == content_fp_now(doc)
               AND state.taxonomy_fp == taxonomy_fp_now
```

- **`content_fp_now(doc)`** = `content_fingerprint(log.event_ids_for_document(doc))` — **exakt** der
  Aufruf des Taggers (`tagger/runner.py:45`). Bewusst über `event_ids_for_document` (nicht aus den im
  Branch-Loop ohnehin geholten Events abgeleitet), damit der Fingerprint **bit-für-bit** mit dem
  übereinstimmt, den der Tagger geschrieben hat. Billig (eine zusätzliche Index-Abfrage pro Doc).
- **`taxonomy_fp_now`** = `load_taxonomy(<[tagger] taxonomy>).fingerprint`, **einmal** beim
  Sync-Wiring berechnet und in den `SinkRunner` injiziert (als `str | None`). Der Runner bleibt von der
  `Taxonomy`-Klasse entkoppelt — er vergleicht nur Strings.

**Warum BEIDE Fingerprints (nicht nur Content):** Ändert sich die Taxonomie (neues Tag), aber der
Chat-Inhalt nicht, stimmt `content_fp` weiter — die **Tags sind trotzdem stale** gegenüber der neuen
Taxonomie. Würde das neue Tag dieses Doc in eine gefilterte Bank routen, wäre ein Push mit den alten Tags
wieder eine Fehl-Routing. „Settled" muss daher **dieselbe** uniforme Prüfung sein wie die Stale-Detection
des Taggers (Tagging-Spec §5).

**Wenn `[tagger]`/Taxonomie fehlt, aber `require_tags` aktiv ist:** `taxonomy_fp_now` ist `None` →
**nichts** kann je settled sein → **alles** wird zurückgehalten → Misconfig-Warnung (§7). Kein stiller
Defer-Alles.

**Worked example (der Kern-Use-Case):**

1. Neue medizinische Konversation wird ingestiert. `spine tag` lief **noch nicht**.
2. `spine sync --bank med --tags Medical`: Doc ist `touched` (neues Event), aber **nicht settled**
   (keine `state`-Zeile) → **deferred**, **kein** Push. Cursor advanced trotzdem.
3. `spine tag` läuft → klassifiziert die Konv → `document_tag_state` + `document_tags` geschrieben.
4. Nächster `spine sync --bank med --tags Medical`: Doc ist via Revisit-Set wieder in `touched`
   (Tagging hat kein Event angehängt, der inkrementelle Read würde es **nicht** sehen — genau dafür das
   Revisit-Set, §6). Jetzt **settled**, Tags = `[Medical]` → Filter matcht → **Push in die med-Bank**.
   Doc wird aus dem Revisit-Set entfernt.

**Ohne** das Gate hätte Schritt 2 die Konv ungetaggt gepusht; Schritt 4 fände sie nie wieder → dauerhaft
falsch projiziert.

## 5. Gate + Filter im `SinkRunner.sync()`  *(Detail — Brainstorm-Punkt 3)*

Entscheidung **pro Dokument**, **vor** dem Branch-Loop (alle Branches einer Konv teilen sich die Tags,
also einmal entscheiden, dann alle Branches pushen oder keinen). Eingefügt in die bestehende Schleife
(`runner.py:56-84`); neue Logik **fett**:

```
ns       = sink.namespace
touched  = {e.document_id for new_events} | cursor.failures_get(provider, ns)   # runner.py:53 — unverändert
for document_id in ordered(touched):                                            # async last — unverändert
    events = log.events_for_document(document_id)                               # runner.py:57

    # --- GATE: require_tags ---
    if require_tags and not settled(document_id):                               # §4
        cursor.failures_add(provider, ns, document_id)                          # im Revisit-Set behalten
        summary.n_deferred += 1
        continue                                                                # NICHT pushen

    tags = tag_store.get_tags(document_id, min_conf, max_tags)                  # runner.py:62-64 — unverändert

    # --- FILTER: [sink] tags ---
    if tags_filter and not matches(tags, tags_filter, include_untagged):
        cursor.failures_remove(provider, ns, document_id)                       # erledigt für DIESE Bank
        summary.n_excluded += 1
        continue                                                                # gehört in Catch-all / anderen Lauf

    # --- PUSH (unverändert: runner.py:65-78) ---
    try:
        for branch in enumerate_branches(events):
            sink.upsert(render_branch(branch, tags=tags), async_=async_)
    except Exception as exc:
        summary.n_failed += 1; summary.failed.append(...); cursor.failures_add(provider, ns, document_id)
    else:
        cursor.failures_remove(provider, ns, document_id)
cursor.set(provider, ns, head)                                                  # runner.py:84 — unverändert
```

**`matches(tags, filter, include_untagged)`** = `(set(tags) & set(filter)) != ∅`  **oder**
`(include_untagged AND tags == ())`.

**Wichtig — worauf der Filter matcht:** auf **`tags`** = das Ergebnis von `get_tags(...,
min_conf, max_tags)`, also **dieselben** Tags, die auch ans Doc gehängt würden (read-time gefiltert,
Tagging-Spec §8). „Untagged" für `include_untagged` heißt daher **„0 Tags ≥ Schwelle"**, nicht „0 Zeilen
in der DB" — konsistent damit, dass Routing auf dem basiert, was tatsächlich projiziert wird.

**Drei `continue`-Ausgänge, drei Revisit-Set-Wirkungen** — der subtile Punkt:

| Doc-Zustand | Aktion | Revisit-Set (`sink_failures`) |
|---|---|---|
| **nicht settled** (Gate) | defer, kein Push | **add** — nächsten Sync erneut prüfen |
| **settled, Filter matcht nicht** | exclude, kein Push | **remove** — für diese Bank **fertig** (kein Pending; gehört in Catch-all/anderen Lauf) |
| **settled, Filter matcht** (oder kein Filter) | push | add bei Push-Fehler / remove bei Erfolg (unverändert) |

Der mittlere Fall ist der heikle: ein settled-aber-ausgeschlossenes Doc darf **nicht** im Revisit-Set
hängenbleiben (es wird sich nie ändern → würde sonst jeden Sync sinnlos neu geprüft). `remove` deckt auch
den Übergang ab „war deferred, ist jetzt settled, aber gehört nicht hierher".

**Entscheidungsmatrix (vollständig):**

| Doc | `require_tags` aus, kein Filter (heute) | `require_tags` an, kein Filter (Catch-all) | `tags=["Medical"]` |
|---|---|---|---|
| nicht settled | **push** | **defer** | **defer** |
| settled, Tags `[Medical]` | push | push | **push** |
| settled, Tags `[Garden]` | push | push | **exclude** |
| settled, Tags `[]` (0 ≥ Schwelle) | push | push | **exclude** (push nur bei `include_untagged`) |

Erste Spalte = heutiges Verhalten, unverändert (Gate/Filter beide aus). `tags` nicht-leer ⇒
`require_tags` an (§3), daher gibt es keine „Filter an, Gate aus"-Spalte.

## 6. Persistenz — `sink_failures` **ist** das Revisit-Set (keine neue Tabelle)

Statt einer separaten `sink_deferrals`-Tabelle wird **`sink_failures`** wiederverwendet: es ist bereits
das per-`(provider, namespace)`-Set „diese Doc-IDs beim nächsten Sync erneut anfassen, bis erledigt".
Push-Fehler **und** Tag-Defer wollen vom Cursor **identisch** behandelt werden (in `touched` halten, jeden
Sync neu bewerten, bei Erledigung droppen) — es ist **ein** Set.

- **Mechanik:** schon vorhanden — `failures_add/remove/get/clear` (`cursor.py:50-72`), `touched`-Union
  (`runner.py:53`), `replay()` cleart das Set (`runner.py:90`). Es kommt **nichts** Neues an Schema/Methoden
  dazu.
- **Eleganz-Vorteil ggü. zwei Tabellen:** ändert sich der Grund (deferred → settled → Push-500), **wandert
  das Doc nicht zwischen Tabellen** — es bleibt schlicht im einen Set, bis es echt erledigt ist.
- **Observability trotz geteiltem Set:** „Fehler" vs. „deferred" vs. „excluded" werden **in-memory**
  während des Laufs in **getrennten `SyncSummary`-Zählern** geführt (`n_failed`, `n_deferred`,
  `n_excluded`) — die Persistenz diktiert das Reporting nicht. Jedes `touched`-Doc nimmt pro Lauf genau
  einen Pfad, also sind die Zähler exakt.
- **Naming-Caveat (bewusst akzeptiert):** der Tabellenname `sink_failures` wird leicht zum Misnomer.
  **Entscheidung: Name behalten**, Docstring (`cursor.py:24-29`) auf „Revisit-Set: fehlgeschlagene Pushes
  **und** auf settled-Tags wartende Docs" erweitern. Ein Rename (`sink_pending`) wäre pre-v1 billig (keine
  Migration), ist hier aber Über-Anwendung von Klarheit auf bereits getesteten Code — vertagt/vetobar.
- **rc-Verhalten:** Defer/Exclude sind **normal**, kein Fehler. `_cmd_sync` gibt weiterhin nur bei
  `n_failed > 0` rc 2 zurück (`cli.py:176`); `n_deferred`/`n_excluded` beeinflussen rc nicht.

## 7. Misconfig-Guard — nicht still alles zurückhalten

Wenn ein Filter/`require_tags` an ist, aber **nie etwas settled**, würde der Sink lautlos **alles**
deferrieren. Der Runner sammelt Warnungen in `SyncSummary.warnings: list[str]` (testbar), die CLI
(`_cmd_sync`) druckt sie. Zwei Trigger:

1. **Beim Start:** `require_tags` aktiv **und** `taxonomy_fp_now is None` (kein `[tagger]`/keine
   Taxonomie konfiguriert) → Warnung „`require_tags` aktiv, aber keine Taxonomie konfiguriert — es kann
   nichts settled sein; `[tagger]` setzen und `spine tag` laufen lassen. Alle Docs werden zurückgehalten."
2. **Am Ende:** `n_deferred > 0 and n_items == 0` (jedes angefasste Doc wurde deferred, keins gepusht) →
   Warnung mit Count „N Konversationen warten auf Tags — `spine tag` ausführen."

Beide **failen den Lauf nie** (Warnung, kein Fehler; rc bleibt 0).

## 8. Routing-Workflow (Single-Sink) + Cleanup-only-Hinweis

Routing auf getrennte Banks = **mehrere `sync`-Läufe**, je einer pro Bank, mit eigenem `bank` + Filter —
z. B. aus **einer** `spine.toml` via CLI-Overrides:

```
spine sync --bank med   --tags Medical          # nur Medical → med-Bank
spine sync --bank all                           # alles (kein Filter) → Catch-all-Bank
```

Jeder Lauf hat dank `(provider, namespace=bank)`-Cursor seinen eigenen Stand. Die med-Bank bekommt die
Teilmenge, die all-Bank (heutiges Verhalten) bekommt alles — **„Teilmengen eines Catch-all, keine
Partition"** (Tagging-Spec §11). Solange ein **ungefilterter** Sink existiert, geht nie etwas verloren.

**Cleanup-only-Hinweis (Doku, kein Code):** Wird einer **bereits befüllten** Bank nachträglich ein Filter
verpasst, **entfernt** Sync die schon gepushten, jetzt nicht mehr passenden Docs **nicht** (der Sink ist
cleanup-only). Sauberes Routing setzt eine **frische** Bank voraus (neuer `namespace` → frischer Cursor →
voller Replay durch den Filter), bzw. `sync --replay` in eine geleerte Bank.

## 9. CLI-Verdrahtung

- **`SinkConfig`** (`config.py`): `tags: tuple[str,...] = ()`, `include_untagged: bool = False`,
  `require_tags: bool = False`. `load_config` parst/typ-validiert die drei (Liste-von-Strings / bool /
  bool), analog zu `async_sources`/`timeout`.
- **`_fill_sink_args`** (`cli.py:117-148`): `tags`/`include_untagged`/`require_tags` via Flag>Config
  mergen (neue Flags `--tags` [komma- oder mehrfach], `--include-untagged`, `--require-tags` auf den
  `sync`- und `run`-Parsern), **dann** Invariante prüfen (§3) und Effektiv-`require_tags` setzen. Die
  bestehende rc-2-Konvention für Misconfig passt hier.
- **`_cmd_sync`** (`cli.py:151-176`): Taxonomie-Fingerprint auflösen, wenn `require_tags` effektiv ist —
  neuer Helper analog `_resolve_tagger_read_knobs`: lädt `cfg.tagger.taxonomy` via `load_taxonomy(...)`
  und gibt `.fingerprint` zurück (oder `None`, wenn nicht konfiguriert). `SinkRunner` bekommt neue
  Konstruktor-Parameter `require_tags`, `tags_filter`, `include_untagged`, `tag_taxonomy_fp`. Summary-
  Print um `deferred=…`/`excluded=…` ergänzen und `summary.warnings` ausgeben.
- **`run`** erbt das via `_cmd_sync` (es ruft es ohnehin auf, `cli.py:194`).
- **`SyncSummary`** (`runner.py:17-23`): Felder `n_deferred: int = 0`, `n_excluded: int = 0`,
  `warnings: list[str] = field(default_factory=list)`.
- **`TagStore`** (`store.py`): kleiner Helper `is_settled(document_id, content_fp_now, taxonomy_fp_now) ->
  bool` (nutzt `get_state`) — eine Stelle für die Settled-Definition, von Sink genutzt.

## 10. Tests (TDD — `FakeSink`/`FakeClassifier`, kein Live-LLM/-Netz)

- **Gate / `require_tags`:** settled → Push; nicht settled (`content_fp`-Drift **und** `taxonomy_fp`-Drift,
  je ein Test) → deferred, landet im `sink_failures`-Set, **Cursor advanced trotzdem** (kein Wedge);
  wird settled beim nächsten Lauf → Push **und** aus dem Set entfernt.
- **Filter:** Overlap-Match → Push; Nicht-Match → exclude **und** aus dem Set entfernt (nicht deferred);
  settled mit 0 Tags → exclude, außer `include_untagged=true` → Push.
- **Implikation/Invariante:** `tags` gesetzt ⇒ `require_tags` effektiv (auch ohne explizit); `tags` +
  explizit `require_tags=false` → Config-Fehler (rc 2); `include_untagged` ohne `tags` → Config-Fehler.
- **Misconfig:** `require_tags` an + keine Taxonomie → Start-Warnung + alles deferred + Cursor advanced;
  `require_tags` an + Taxonomie da aber nichts getaggt → End-Warnung (alle deferred, 0 gepusht).
- **Rückwärtskompatibilität:** kein Filter, kein `require_tags` → **byte-identisch** zu heute (keine
  zusätzlichen DB-Reads ändern Output; Gate/Filter komplett umgangen).
- **Summary-Zähler:** `n_failed`/`n_deferred`/`n_excluded` sind disjunkt und exakt; geteiltes
  `sink_failures`-Set enthält deferred **und** failed nach gemischtem Lauf.
- **`is_settled`-Helper:** state None → False; fp-Match → True; je ein fp abweichend → False.

## 11. Non-Goals / Deferred

- **Multi-Sink-One-Run-Fan-out** (`[[sink]]`-Array, ein `sync` → N Banks) — bewusst vertagt; Routing
  hier via mehrerer Läufe.
- **Retraktion bereits gepushter Docs** bei nachträglichem Filter — Sink bleibt cleanup-only (§8).
- **Rename `sink_failures` → `sink_pending`** — pre-v1 billig, aber unnötige Fläche; Name + erweiterter
  Docstring (§6).
- **Hierarchische / gewichtete Routing-Regeln** — flacher OR-Overlap-Filter reicht.

## 12. Entscheidungs-Log (2026-06-18)

- **Scope = Single-Sink + Filter-Keys**, kein Multi-Sink-Fan-out (Nutzer-Wahl): kleinste Fläche;
  Multi-Bank funktioniert dank `(provider, namespace)`-Cursor schon auf Storage-Ebene, Fan-out-Config ist
  ein sauberer späterer Increment.
- **`require_tags` ist der Primitiv; `tags`-Filter impliziert ihn** — Korrektheit (advance-only Cursor +
  Tagging-hängt-keine-Events-an ⇒ Push-vor-settled = permanente Fehl-Routing). Explizit `false` bei
  gesetztem `tags` = Config-Fehler.
- **„Settled" = der Tagger würde nicht neu taggen** (beide Fingerprints), nicht „hat ≥1 Tag". Wiederverwendet
  exakt die Stale-Definition (Tagging-Spec §5); `content_fp` via `event_ids_for_document` (bit-identisch),
  `taxonomy_fp` einmal injiziert.
- **Filter matcht auf die read-time-gefilterten Tags** (`get_tags`), dieselben, die projiziert werden;
  „untagged" = 0 Tags ≥ Schwelle.
- **`sink_failures` wiederverwenden** (Approach A2, Nutzer-Wahl „kein großer Grund dagegen"): ein
  Revisit-Set für Fehler **und** Defer; Observability über getrennte In-Memory-Zähler; kein Tabellen-Hop
  bei Grund-Wechsel; Name behalten.
- **Misconfig-Guard** aus Tag-State/Counter, nicht aus dem Revisit-Set; warnt, failt nie.
- **Optional & rückwärtskompatibel:** ohne `tags`/`require_tags` exakt heutiges Verhalten.
