# Version 2: Anreicherung, Wiki, Team-Wikis und lokale App

**Datum:** 2026-11-10, überarbeitet 2026-11-11 (Löschen, git als Ablage der Wiki, mehrere Nutzer)
**Status:** Freigegeben am 2026-11-11
**Herkunft:** Konzept „Themenschicht für die knowledge-pipeline“ (erstes Brainstorming mit einer
anderen KI, nicht bindend), V2-Skizze vom September (Branch `claude/version-2-scaling-discussion`),
Brainstorming vom 2026-11-10 und 2026-11-11. Wo dieses Dokument von beiden abweicht, gilt dieses
Dokument.

## 1. Worum es geht und warum

Drei Dinge fehlen der Pipeline heute.

1. **Der aktuelle Stand eines Themas.** Hindsight lernt den Werdegang, invalidiert aber nichts. „Wo
   stehe ich bei X, und seit wann?“ muss bei jeder Abfrage aus dem Verlauf neu verdichtet werden, und
   die Abfragen wachsen mit jedem Import. Knowledge Pages und Mental Models verdichten nur von Hand
   angelegte Themen und sind Hindsight-spezifisch. Gesucht ist eine automatisch gepflegte,
   Hindsight-unabhängige Wiki: pro Chat eine datierte Zusammenfassung, pro wiederkehrendem Thema eine
   fortgeschriebene Seite mit Stand, Entscheidungen, Verworfenem und Verlauf. Als Markdown in git,
   ohne KI lesbar und bearbeitbar.
2. **Teilen im Team, ohne die Kontrolle abzugeben.** Jeder Nutzer bleibt Herr seiner eigenen Daten,
   bis hin zum Löschen einzelner Chats. Geteilt wird nur, was er ausdrücklich freigibt, in Team-Wikis
   oder einem Team-Hindsight.
3. **Etwas Sichtbares.** Ohne aufgeräumte Oberfläche probiert kaum jemand so ein Werkzeug aus.
   Trotzdem muss alles ohne Oberfläche nutzbar bleiben.

Geplant wird primär für einen Nutzer, aber so, dass andere eine eigene Instanz bekommen können.
Wahrscheinlich bleibt es ein Werkzeug für einzelne Nutzer; ein zentraler Betrieb für eine ganze
Organisation wäre Version 3.

## 2. Ziele, Nicht-Ziele, Anti-Ziele

**Ziele**
- Eine Anreicherungsstufe, die pro Chat mit einem LLM-Aufruf Zusammenfassung, Bereiche und Themen
  erzeugt und das heutige Tagging ersetzt.
- Ein Wiki-Sink, der daraus die eigene Wiki pflegt und in ein git-Repo schreibt.
- Einzelne Chats löschen: ein seltener Sonderfall, aber bis in die Sinks, wo das einfach geht.
- Team-Wikis mit Freigabe durch den Autor, direkt geschrieben oder per Merge Request.
- Optional ein gemeinsames Team-Hindsight, in das jede Instanz nur Freigegebenes liefert, wahlweise
  ganze Chats oder nur deren Zusammenfassungen.
- Eine lokale App (Übersicht, Themen, Freigaben, Einstellungen), die dieselbe Konfiguration bearbeitet,
  die man auch von Hand pflegen kann.

**Nicht-Ziele**
- Hindsight ersetzen. Hindsight bleibt das Langzeitgedächtnis; die Wiki ergänzt es um den aktuellen
  Stand eines Themas (entschieden).
- Autoritative Fakten speichern (das bleibt die Facts-Wiki) und Zeitpunkt-Abfragen der Art „Was galt
  am 3. März?“.
- Chats bearbeiten. Löschen ja, Bearbeiten nein.
- Mehrbenutzerfähigkeit im Kern und ein zentraler Server. Mehrere Nutzer heißt mehrere
  Einzelinstanzen (§8.2, entschieden). Gruppen und Rechte sind die Rechte an git-Projekten.
- Copilot-Import: Er braucht einen zentralen Server und gehört damit zu Version 3. Bilder in
  Inhalten.

**Anti-Ziele: Fehlschlag, selbst wenn es technisch läuft**
- Das LLM wird zur Pflicht. Ohne LLM muss die Pipeline weiter wie V1 funktionieren.
- Die App braucht eine Frontend-Build-Kette oder einen Berg an Abhängigkeiten.
- Etwas ist nur noch über die Oberfläche bedienbar.
- Es läuft nur auf einem Cluster.
- Private Inhalte gelangen ohne ausdrückliche Freigabe in ein Team-Wiki oder Team-Hindsight.
- Themen zersplittern oder verklumpen so, dass die Seiten nutzlos werden.
- Die Durchsicht von Vorschlägen und Berichten wird zur Dauerlast.

## 3. Rahmenbedingungen

- **Der einfachste Weg gewinnt.** git (Forgejo, GitLab) ist die Speicherebene der Wiki. Keine
  Synchronisations-Mechanik, wo eine Datei in git genügt.
- **Eigener Entwicklungszweig.** V2 entsteht auf `v2/develop`. Feature-Branches heißen `v2/<thema>`
  und werden dorthin zurückgeführt. `main` bleibt V1, läuft auf dem Mini weiter und bekommt bis zur
  Ablösung nur Fehlerbehebungen. (Ein Zweig namens schlicht `v2` ginge nicht neben `v2/…`.)
- **Alles änderbar, was sich gut begründen lässt**, auch das SSOT-Schema. SSOT-Struktur, Sinks und
  Normalizer sind aber nicht grundlos so, wie sie sind. Kein Umbau um seiner selbst willen.
- **Das SSOT-Schema ist über viele Diskussionen gehärtet.** Die Grundstruktur bleibt: `events`
  append-only, Hash-Identität, `prev_id`-Kette, `document_id` als Anker. Jede Abweichung wird gegen
  die damaligen Gründe geprüft: die Specs zu Phase 1, Phase 2, Basics und SSOT-Rebuild in
  `docs/superpowers/specs/`, die Diskussionen dazu in Hindsight über den
  knowledge-proxy. Dieses Design ändert an `events` nur die Lösch-Regel (§5.7). Alles Neue liegt in
  eigenen Tabellen daneben.
- **Harte Bedingung: Ein V1-Export lässt sich in V2 importieren.** Der V1-Export (`spine export`,
  `spine/export.py`) enthält nur die Events als JSONL samt `offset`, keine Tags und keine Cursor.
- **Lokal lauffähig**, wahlweise als installiertes Python-Projekt, als *ein* Container oder per
  PyInstaller gebündelt. Kein Kubernetes.
- **Der Kern bleibt ohne Zusatzpakete** (nur Standardbibliothek, wie heute). Die App-Schicht darf
  wenige Pakete haben.
- **Jeder externe Dienst hinter einem eigenen Adapter** mit kleiner Schnittstelle und Registry, wie
  `NORMALIZERS` und `SINK_BUILDERS` heute: Quellen (Normalizer), Gedächtnis-Backends (Sinks),
  git-Forges (Forgejo, GitLab), LLM-Endpunkt.
- **Konfiguration bleibt TOML** (`spine.toml`), ohne Oberfläche verständlich und editierbar. Die App
  schreibt dieselbe Datei.
- **Nicht-LLM-Modus** ohne nennenswerten Aufwand (§5.6).
- Die Pre-v1-Regeln gelten weiter: keine Migrations-Shims und keine Migrationshinweise im Repo.

## 4. Gesamtbild

Jeder Nutzer hat eine eigene Instanz auf seinem Rechner (§8.2). Außerhalb liegen nur git-Repos, das
LLM und die optionalen Gedächtnis-Dienste.

```mermaid
flowchart LR
  subgraph inst["Instanz pro Nutzer (lokal)"]
    src["Quellen<br/>Claude Code, claude.ai, ChatGPT,<br/>Perplexity, Hermes, OpenWebUI"] --> ingest["einlesen<br/>(Normalizer)"]
    ingest --> ssot[("SSOT<br/>spine.db")]
    ssot --> enrich["anreichern<br/>(optional, LLM)"]
    enrich --> ssot
    ssot --> deliver["ausliefern<br/>(Sinks)"]
    app["lokale App<br/>(optional)"] -.-> ssot
  end
  llm["LLM-Endpunkt<br/>(gehostetes LLM, Ollama, …)"] <--> enrich
  deliver --> hs["Hindsight (optional)"]
  deliver --> radar["News-Radar"]
  deliver --> own["eigene Wiki<br/>git, privat"]
  deliver --> team["Team-Wikis<br/>git, nach Freigabe"]
  deliver --> facts["Facts-Wiki<br/>Pull Request"]
  own --> readers["Leser: knowledge-proxy,<br/>Forgejo/GitLab im Browser,<br/>OpenWebUI-Anbindung"]
  team --> readers
```

Die drei Stufen:

1. **einlesen**, wie V1: Normalizer schreiben in die SSOT.
2. **anreichern**, neu und optional: pro Chat ein LLM-Aufruf. Was der Kern davon braucht (Bereiche,
   Themen-Labels, Fingerprint), liegt in der SSOT-Datei. Die Zusammenfassung lebt danach in git
   (§5.5).
3. **ausliefern**, wie V1 die Sinks, plus Wiki-Sink. Ein Sink kann eine Anreicherung voraussetzen.

Dazu kommt das **Löschen** einzelner Chats als eigener Befehl außerhalb dieser Stufen (§5.7).

Die Projekte werden in dieser Reihenfolge gebaut: 1 Anreicherung und eigene Wiki (§5, vollständig
beschrieben), 2 Team-Wikis (§6), 3 lokale App (§7). Für 2 und 3 hält dieses Dokument fest, was
entschieden ist und welche Nahtstellen Projekt 1 offenhalten muss. Beide werden vor dem Bau eigens
durchgesprochen. Ausnahme: Die Team-Hindsight-Probe aus Projekt 2 wird vorgezogen und kommt direkt
nach M0, vor der Anreicherung (§5.9, Zeile T; entschieden).

## 5. Projekt 1: Anreicherung und eigene Wiki

### 5.1 Die Anreicherung ersetzt den Tagger

Heute ist das Tagging angeflanscht:
- eigener Durchlauf `spine tag` mit eigenem `[tagger]`-Block und kleinem Modell, der nur die ersten
  4.000 Zeichen eines Chats liest (`max_chars`);
- eine Sonderregel in `SinkRunner` (`require_tags`, „settled“, Zurückstellen über `sink_failures`);
- neu getaggte Chats erreichen die Sinks nicht, weil Tagging keine Events erzeugt und der Cursor sie
  nie wieder ansieht.

In V2 gilt:

- **Ein Aufruf pro Chat, ganzer Chat, ein Modell.** Er liefert Titel, Bereiche (die heutigen Tags),
  Themen, Zusammenfassung, Entscheidungen, Zustandsänderungen, Verworfenes, offene Fragen und harte
  Fakten (Schema in §5.2). `spine/tagger/` und der `[tagger]`-Block entfallen.
- **Speicher:** In der SSOT-Datei, getrennt von `events` (wie heute `document_tags`), liegt je Chat,
  was der Kern braucht: Titel, Bereiche, Themen-Labels, Fingerprint und Version. Dazu das
  Rohergebnis des Aufrufs als Zwischenspeicher, damit ein abgebrochener Lauf keinen neuen Aufruf
  kostet. Maßgeblich für die Zusammenfassung ist die Datei in git (§5.5), nicht dieser
  Zwischenspeicher.
- **Aktualität:** Eine Anreicherung ist aktuell, wenn ihr `content_fingerprint` (Hash der geordneten
  Event-IDs, `spine/log.py`; übersteht Export, Import und Neubau) und ihre `enrich_version` (was der
  Code festlegt: Schema, Aufbau der Nachrichten, Zweigwahl, Prüfung) zu heute passen. Ein
  Modellwechsel macht sie nicht veraltet; dafür gibt es ein ausdrückliches „alles neu anreichern“.
- **Prompts sind Konfiguration** (entschieden am 2026-11-12). Was später optimiert wird, gehört nicht
  in den Code: Wechselt das LLM oder setzt ein Team andere Schwerpunkte (etwa „welcher Kunde war
  betroffen“), ändert man eine Datei, keinen Code. `[enrich]` zeigt auf die Prompt-Dateien
  (`prompt`, `merge_prompt`, Platzhalter `$language`, `$areas` und seit M2 `$topics` für das
  Vokabular, im Hauptprompt Pflicht); ohne Angabe gelten die
  mitgelieferten Vorgaben. Auch das Schätzverhältnis `chars_per_token` steht dort. Eine geänderte
  Prompt-Datei macht Anreicherungen nicht von selbst veraltet; wie bei Modell, Sprache und
  Bereichsliste folgen `spine enrich --all` und das Replay. Verworfen: ein Hash der Prompts, der
  automatisch veralten lässt (schon ein Tippfehler-Fix löste still eine Neu-Anreicherung aller
  Chats aus), und frei konfigurierbare Felder im Schema (erst, wenn ein Team sie braucht).
- **Chats mit Forks:** Angereichert wird der Zweig mit dem jüngsten Blatt, also der aktuelle Stand
  des Gesprächs. Die Alternativen bleiben in Hindsight (every-fork-wins).
- **Neue Anreicherung braucht keine eigene Nummer** (entschieden am 2026-11-11). Ein erweiterter
  Chat bringt neue Events mit und geht damit ohnehin neu an die Sinks. Ein Chat, dessen Anreicherung
  beim Sync noch nicht aktuell ist, wartet auf der Wiederholliste (§5.4). Eine Neu-Anreicherung ohne
  Chat-Änderung (`spine enrich --all` nach Modell- oder Prompt-Wechsel, geänderte Bereichsliste)
  lädt der Nutzer ausdrücklich hoch: `spine sync --replay --sink NAME`. Doppelt zustellen schadet
  nicht. Verworfen wurden eine fortlaufende Nummer je Anreicherung mit zweitem Cursor je Sink und
  eine append-only-Tabelle für Änderungen.
- **Lange Chats:** Der Endpunkt hinter LiteLLM hatte zuletzt 262K Tokens Kontext (Stand September,
  kann sich ändern). Der größte bekannte Chat hat grob 165–190K Tokens. Aufteilen und Zusammenführen
  gibt es nur als Reserve oberhalb einer konfigurierbaren Schwelle.
- **Verlässliches JSON:** Denken des Modells abschalten (bei Qwen über `chat_template_kwargs`, wie
  bei der Hindsight-Extraktion), `finish_reason` prüfen, das Ergebnis gegen das Schema validieren
  (handgeschrieben, kein `jsonschema`), bei Fehlern begrenzt wiederholen. Scheitert ein Chat
  endgültig, wird er gemeldet und beim nächsten Lauf erneut versucht; die anderen Chats laufen
  weiter.
- **Sprache:** Struktur immer Englisch (JSON-Schlüssel, Slugs, Front Matter, Dateinamen). Aller
  Fließtext steht in einer konfigurierbaren Sprache (`[enrich] language`, Standard Deutsch). Ein
  späterer Wechsel bedeutet Neuaufbau, daher vor dem ersten großen Lauf festlegen.
- **Fremdinhalte:** Web-Inhalte in Assistentenantworten werden als extern gekennzeichnet und nur dann
  Entscheidung oder Stand, wenn der Nutzer sie im Gespräch aufgreift. Aus dem Gedächtnis
  zurückgerufene Inhalte gelten nicht als neue Entscheidung.

### 5.2 Ergebnis-Schema pro Chat

```json
{
  "schema_version": 2,
  "title": "Topic layer for the knowledge-pipeline",
  "areas": ["ai"],
  "topics": [
    {"raw": "ai/topic-layer", "role": "primary", "known": false},
    {"raw": "ai/hindsight", "role": "secondary", "known": true}
  ],
  "summary": "Prose, 150-400 words, chronological within the chat.",
  "decisions": [{"topic": "ai/topic-layer", "text": "Summaries live in git, no own database", "supersedes": null}],
  "state_changes": [{"topic": "ai/hindsight", "before": "Knowledge Pages planned", "after": "replaced by the wiki"}],
  "rejected": [{"topic": "ai/topic-layer", "option": "Trust level 2", "reason": "violates never-better-than-source"}],
  "open_questions": ["How stable is topic normalisation?"],
  "hard_facts": [{"topic": "ai/hindsight", "kind": "port", "key": "llama.cpp reranker", "value": "30009",
                  "scope": "mini", "status": "confirmed", "origin": "observed"}]
}
```

- `chat_id`, `source` und `chat_date` liefert nicht das LLM, sondern die SSOT. `chat_date` ist der
  Zeitstempel des letzten Events im angereicherten Zweig.
- `areas` kommen nur aus der Bereichsliste (§5.3). `topics[].raw` ist ein Pfad
  `bereich/thema[/unterthema]`; das erste Segment ist ein Bereich. `known` sagt, ob das Label aus der
  mitgegebenen Themenliste stammt.
- `decisions`, `state_changes` und `rejected` tragen das Zeitliche; daraus schreibt die Wiki Stand und
  Verlauf fort. Verworfenes wird festgehalten, damit es nicht später wieder als Stand auftaucht.
- `hard_facts` enthält nur Nachschlagewerte (Ports, Pfade, Versionen, Konfigwerte), die der Chat
  selbst festhält, und speist später die Facts-Wiki (Projekt 2). Seit M2 (entschieden am
  2026-11-12) trägt jeder Fakt Kontext:
  - `scope`: wo der Wert gilt (Host, Instanz, Projekt), leer, wenn unklar;
  - `status`: `confirmed` (in Ausgabe oder Datei gesehen oder vom Nutzer als Ist-Stand genannt)
    oder `discussed` (vorgeschlagen, geplant, ungeprüft);
  - `origin`: `observed`, `user`, `assistant` oder `recalled`. `recalled` heißt: aus einem
    Gedächtnis, der Facts-Wiki oder früheren Notizen. Solche Fakten verwirft der Code.

  Commit-Hashes und andere Einmal-IDs schließt der Prompt aus. Weil das im Tor von M2 nicht genügte,
  verwirft der Code zusätzlich jeden Fakt, dessen Art einen Commit nennt.
- Das `topic` jedes Eintrags in `decisions`, `state_changes`, `rejected` und `hard_facts` ist eines
  der Themen des Chats, bei einem Chat ohne Themen `""`; sonst gilt die Antwort als ungültig (seit
  M2).
- Ein neuer Themenpfad hat höchstens drei Segmente; der Prompt sagt das seit M2 ausdrücklich. Seit
  M3a darf die Anreicherung tiefere Pfade nutzen, aber nur solche aus dem Vokabular (sie entstehen
  beim Aufteilen, §5.5.1).
- Zielgröße 1–2k Tokens pro Chat.
- `known` setzt der Code aus dem Vokabular, nicht das LLM. Es kommt mit dem Vokabular in M2; in M1
  gibt es nur Roh-Labels.

### 5.3 Bereiche statt Tags

- Die heutige Taxonomie-Datei (`tags.txt`) wird zur **Bereichsliste**: eine Zeile pro Bereich,
  optional mit Steuerhinweis, Größenordnung 8–12 Einträge. Sie wird bereinigt: Facetten wie
  `testing` und `design` fallen weg, `knowledge-pipe` wird ein Thema unter einem Bereich, fehlende
  Bereiche kommen dazu, wenn es Chats dafür gibt. Stand der SSOT-Kopie vom September: `homelab` 290,
  `knowledge-pipe` 204, `ai` 164, `testing` 130, `garden` 61, `design` 50, `medai` 26, `baking` 23.
- Ein Chat darf mehrere Bereiche tragen. Ein Thema hat genau einen: das erste Segment seiner ID
  (§5.5.1), beim Anlegen das des ersten Roh-Labels, änderbar in `topics.toml`.
- Sinks filtern weiterhin nach Bereichen (heute `[[sink]] tags = …`). Bevor die Liste bereinigt wird,
  auf dem Mini nachsehen, welche Filter im Einsatz sind; `medai` dient dem Routing. Über denselben
  Filter hält man heikle Bereiche ganz aus der Wiki heraus.
- Die `project:*`-Tags in Hindsight stammen nicht von der Pipeline und sind hier nicht betroffen.
- Jede Wiki darf ihre Bereiche in `_meta/areas.txt` mitbringen; die wirksame Bereichsliste ist die
  eigene vereinigt mit denen aller Wikis, und ein Filter mit einem Bereich, der in keiner Liste
  steht, warnt nur noch (entschieden am 2026-11-16, Spec
  `2026-11-16-v2-bereiche-aus-wikis-design.md`).

### 5.4 Sinks erklären, was sie brauchen

- Jeder Sink-Typ erklärt, welche Anreicherung er **voraussetzt** (Wiki: Zusammenfassung; Sink mit
  Bereichsfilter: Bereiche) und welche er **nutzt, wenn vorhanden** (Hindsight: Bereiche als Tags).
  Ist eine Anreicherung konfiguriert, wartet auch ein Sink, der sie nur nutzt, bis sie aktuell ist.
  Sonst ginge ein neuer Chat erst ohne und gleich darauf noch einmal mit Bereichen hinaus.
- Der Runner liefert einen Chat erst dann an einen Sink aus, wenn die vorausgesetzte Anreicherung
  aktuell ist. Das ersetzt `require_tags` und „settled“.
- Ein Chat, dessen Voraussetzung noch nicht erfüllt ist, wartet auf der Wiederholliste
  (`sink_failures`) und wird bei jedem Lauf neu geprüft, ebenso ein freigegebener Chat (§6). Die
  Liste enthält also gescheiterte und wartende Chats (entschieden am 2026-11-11, §5.1).
- Neue optionale Haken am Sink: **`finish()`** am Ende eines Laufs, analog zum optionalen `render`,
  das der radar-Sink eingeführt hat; **`delete()`** für das Löschen (§5.7).
- **`approval = "auto" | "manual"` ist ein Schalter jedes Sinks**, nicht nur der Wiki. In Projekt 1
  gibt es nur `auto`; `manual` (der Chat wartet auf die Freigabe des Autors) kommt mit Projekt 2 und
  gilt dann für Team-Wikis wie für ein Team-Hindsight (§6).
- Der Inhalt, den der Hindsight-Sink rendert, bleibt bitgleich zu V1. Die Tags ändern sich dagegen:
  Bereiche aus der bereinigten Liste statt der alten Tags. **Eine reine Tag-Änderung extrahiert
  nicht neu** (in M0 am 2026-11-11 an einer Test-Bank geprüft, Hindsight 1.2.0). Ein zweiter Retain
  mit gleichem Inhalt, gleicher `document_id` und anderen Tags dauerte 0,11 s statt 2,8 s und
  verbrauchte 0 statt 2050/642 LLM-Tokens. `content_hash`, Zahl und Inhalt der Fakten blieben gleich.
  Dokument und Fakten tragen danach nur noch die neuen Tags; ein Recall mit dem alten Tag findet
  nichts mehr. Neu gebaut werden nur die Observations: Hindsight startet eine Consolidation (auf der
  kleinen Test-Bank 1,4 s). Voraussetzung ist bitgleicher Inhalt, und den hat M0 nachgewiesen. Die
  befürchteten Stunden für eine Neu-Extraktion fallen beim Umstieg also nicht an, wohl aber eine
  Consolidation je umgetaggtem Dokument. Ob die Bereiche in die Haupt-Bank gehen, entscheidet der
  Nutzer vor dem Umstieg. Hindsight kann Tags auch per `PATCH …/documents/{id}` ohne Neuverarbeitung
  ersetzen; nötig ist das nach diesem Ergebnis nicht.
- Jeder Lauf schreibt ein **Laufprotokoll** in die SSOT-Datei: Beginn, Ende, Zählwerte je Stufe und
  Sink, Fehler. So ist der Status ohne die CLI-Ausgabe lesbar. Geplant wird weiter von außen (cron,
  launchd, Zeitplan des Containers); ob die App in Projekt 3 selbst plant, wird dort entschieden.

### 5.5 Wiki-Sink

**Aufteilung im Code:** ein dünner Adapter in `spine/sink/wiki.py`, die eigentliche Logik in einem
eigenen Paket `spine/wiki/` (Themen, Seiten, Repo, Forge-Adapter).

**git ist die Ablage.** Zusammenfassungen, Themenseiten und der gesamte Zustand der Wiki liegen im
Repo. Eine eigene Datenbank hat der Wiki-Sink nicht. Gelesen wird beim Fortschreiben und Neuerzeugen
immer aus dem Repo. Zustand hat damit drei Orte:

| Was | Wo |
|---|---|
| Konfiguration: welche Wikis, welche Bereiche, automatisch oder mit Freigabe, Schreibweg | `spine.toml`, je Wiki ein `[[sink]]` |
| Inhalt und Zustand einer Wiki: Zusammenfassungen, Seiten, Themen-Zuordnungen, welcher Chat in welcher Seite steckt | git, im Repo der jeweiligen Wiki |
| Betriebszustand der Instanz: Cursor, Wiederholliste, Laufprotokoll, Löschliste, Freigaben | SSOT-Datei, wie heute Cursor und `sink_failures` |

**Die eigene Wiki ist die Heimat aller Zusammenfassungen.** Jeder Sink, der Zusammenfassungen
weitergibt (Team-Wikis, Hindsight im Modus `summary`, §6), liest sie aus der lokalen Arbeitskopie der
eigenen Wiki. Die Freigabe zeigt genau diese Datei. Was der Autor dort korrigiert hat, wandert so
überall mit. Ist ein solcher Sink konfiguriert, aber keine eigene Wiki, bricht `spine` beim Laden der
Konfiguration mit einer klaren Meldung ab. Innerhalb eines Laufs kommt die eigene Wiki deshalb vor
allen Sinks, die von ihr lesen. Wie andere Wikis aus ihr kopieren, steht in §5.5.5.

**Ablauf eines Laufs**

Vor dem Lauf holt die Instanz den Stand aus der Forge (`git fetch`, dann `git merge`; seit M3b),
damit Korrekturen aus Forgejo da sind, bevor etwas geschrieben wird. Dann:

1. `upsert` je ausgeliefertem Chat: Die Chat-Datei `chats/<jahr>/<source>-<kurz-id>.md` wird nur
   geschrieben, wenn es sie noch nicht gibt oder der Fingerprint in ihrem Front Matter nicht mehr zum
   Chat passt, der Chat sich also geändert hat. Sonst bleibt sie unangetastet, auch nach einer neuen
   Anreicherung. Neue oder neu geschriebene Chat-Dateien werden als „einzuarbeiten“ vorgemerkt.
2. `finish`:
   1. `_meta/topics.toml` (von Hand) und `_meta/mapping.toml` (automatisch) aus dem Repo lesen;
      Einträge in `topics.toml` gewinnen immer.
   2. Roh-Labels auf Themen abbilden. Die Promotion zählt bei jedem Lauf aus den Chat-Dateien; ein
      paar tausend kleine Dateien sind dafür kein Aufwand.
   3. Betroffene Themenseiten fortschreiben oder neu erzeugen, streng in `chat_date`-Reihenfolge,
      bei Gleichstand nach `chat_id` (die Wiki kennt keine SSOT-Offsets). (Das betrifft etwa alle
      346 Perplexity-Chats, die denselben Zeitstempel `2025-01-01T00:00:00` tragen; sie sind alt,
      eine Sonderbehandlung braucht es nicht.) Zu große Seiten teilt das LLM auf (§5.5.1).
   4. Seiten validieren: Front Matter, Pflichtabschnitte, Links zeigen auf existierende
      Zusammenfassungen. Eine Seite mit totem Quellenlink wird neu erzeugt (§5.5.2).
   5. Index-Seiten, `_meta/mapping.toml`, `_meta/review.md`, `SCHEMA.md` und `wiki-schema.toml`
      aktualisieren.
   6. Ein Commit pro Lauf, Push über den Forge-Adapter (§5.5.4).
3. Scheitert `finish`, holt der nächste Lauf nach. Welche Chats schon in eine Seite eingeflossen
   sind, steht in deren Quellen: im JSON neben der Seite (`_meta/pages/<thema>.json`, seit M3a),
   mit dem Fingerprint je Chat.

**Bearbeiten.** Zusammenfassungen werden in Forgejo oder GitLab bearbeitet; die App und `review.md`
bieten dafür direkte Bearbeiten-Links. Bearbeitetes fließt beim nächsten Fortschreiben oder
Neuerzeugen gleichberechtigt mit allem anderen ein. Überschrieben wird eine Chat-Datei erst, wenn sich
der Chat selbst ändert. Wer eine Korrektur sofort auf der Themenseite sehen will, lässt die Seite neu
erzeugen (`spine wiki regen <thema>`). Korrigiert wird an der Quelle, also an der Zusammenfassung oder in
`topics.toml`. Handänderungen an generierten Seiten gehen beim nächsten Erzeugen verloren; dafür gibt
es eigene Seiten (§5.5.2).

#### 5.5.1 Themen

Vier Schichten wie im Konzept, mit einer Änderung:

1. Feste oberste Ebene ist die Bereichsliste (§5.3).
2. Kontrolliertes Vokabular im Prompt: alle kanonischen Themen mit Aliases werden mitgegeben, das LLM
   wählt primär daraus und darf neue vorschlagen.
3. **Kein Embedding-Abgleich in der ersten Fassung.** Erst nach M2 messen, ob die Schichten 1, 2 und 4
   tragen. Ein Embedding-Endpunkt kommt nur dazu, wenn nötig, dann als Adapter.
4. Menschliche Korrektur in `_meta/topics.toml`: kanonische Themen, Aliases, Overrides, Bereich je
   Thema, „siehe auch“-Links. Sie gewinnt immer gegen die automatischen Zuordnungen in
   `_meta/mapping.toml`.

Merge und Umbenennen sind Änderungen am Mapping plus Neuerzeugung der betroffenen Seiten. Roh-Labels
in den Chat-Dateien ändern nur zwei Wege (seit M3a; bis M2 galt „Roh-Labels werden nie verändert“):
das automatische Aufteilen und der Relabel-Befehl. Die Originale bleiben in der SSOT als
Zwischenspeicher der Anreicherung.

- **Identität eines Themas:** Die ID ist der kanonische Pfad einschließlich Bereich, etwa
  `homelab/reverse-proxy`. Der Bereich eines Themas ist damit das erste Segment; geändert wird er
  über `topics.toml` (als Umbenennen).
- **Automatische Zuordnung ohne Embeddings**, in dieser Reihenfolge: exakter Treffer auf ID oder
  Alias; dann Treffer auf den Pfad ohne Bereichssegment (so landet `ai/hindsight` beim bestehenden
  `homelab/hindsight`, statt ein zweites Thema zu eröffnen); sonst ein neuer Kandidat. Vor dem
  Vergleich wird normalisiert: Kleinschreibung, kebab-case.
- **Unterthemen:** Ein Unterthema ist von Anfang an ein eigener Kandidat. Seine Chats zählen auch
  für die Promotion des Elternthemas und fließen in dessen Seite ein, bis das Unterthema selbst eine
  Seite bekommt.
- **Woher das Vokabular kommt** (entschieden am 2026-11-12, Plan
  `2026-11-12-v2-m2-wiki-themen.md`):
  - **Wie:** Beim Start der Anreicherung liest die CLI die Arbeitskopie der eigenen Wiki
    (`topics.toml`, `mapping.toml`, Chat-Dateien) und rechnet daraus das Vokabular. Sie gibt es
    der Anreicherung als Daten mit; `spine/enrich` kennt kein Wiki-Repo. Was der letzte Wiki-Lauf
    geschrieben hat, sieht also die nächste Anreicherung; ein Lauf Verzögerung ist in Ordnung.
  - **Verworfen:** eine Tabelle in der SSOT-Datei, die die Wiki nach jedem `finish` schreibt (neuer
    abgeleiteter Zustand für dieselbe Information), und ein Vokabular aus den Roh-Labels der
    Anreicherungen (Korrekturen aus `topics.toml` erreichten das LLM nie).
  - **Was hineinkommt:** jedes Thema aus `topics.toml` und jedes Thema mit mindestens 2 Chats
    (konfigurierbar), mit den Aliasen aus `topics.toml`.
  - **Welche Wiki:** ~~Genau eine Wiki liefert das Vokabular~~. Seit dem Meilenstein „Mehrere
    Wikis“ (entschieden am 2026-11-13) liefern alle Wikis der Instanz zusammen das Vokabular
    (§5.5.5). Jede Wiki ordnet Roh-Labels weiter über ihre eigene `topics.toml` zu.
  - **Ohne Wiki** bekommt die Anreicherung kein Vokabular und liefert nur Roh-Labels.

- **Promotion:** Ein Thema bekommt eine Seite ab 3 verschiedenen Chats über mindestens 14 Tage
  (Startwerte, konfigurierbar). Darunter bleibt es Kandidat: gezählt, im Index sichtbar, ohne Seite.
  Ohne Aktivität über 6 Monate wird es `dormant`; die Seite bleibt.
- **Split:** dieselbe Regel rekursiv. Zusätzlich teilt das LLM eine Seite **automatisch** auf, wenn
  ihr Inhalt etwa 4k Tokens überschreitet (`split_tokens`; entschieden am 2026-11-12). Ein Aufruf
  bildet aus den Chats der Seite Gruppen. Gruppen, die nach den Promotion-Regeln keine Seite
  bekämen, verwirft der Code. In den übrigen Chat-Dateien ersetzt er das Label, das den Chat auf die
  Seite bringt, durch `<thema>/<slug>`. Die Tiefe ist offen. Ein neuer Versuch folgt erst, wenn die
  Seite um `promote_chats` Quellen gewachsen ist.
- **Relabel** (von Hand gestartet, seit M3a): Nach `spine enrich --all` schreibt
  `spine wiki relabel` die Themen im Front Matter jeder Chat-Datei aus der aktuellen Anreicherung
  neu. Der bearbeitete Text bleibt.
- **Merge:** Vorschlag, wenn zwei Seiten einen großen Teil ihrer Quell-Chats teilen, mindestens
  aber 5 (`merge_min_shared`, konfigurierbar; seit dem Tor von M2, weil kleine Themen sonst Rauschen
  erzeugen).
- Merges sind nur Vorschläge in `review.md`. Umgesetzt wird in `topics.toml`. Splits macht das LLM
  selbst (oben); `review.md` zeigt sie, und `topics.toml` korrigiert.
- **`review.md` ist eine datierte Stand-Ansicht** (entschieden am 2026-11-12). Sie wird bei jedem
  Lauf neu erzeugt; je Abschnitt stehen die neuesten Einträge zuerst, jede Zeile hat ein Datum, und
  die Länge ist gekappt. Nichts muss abgehakt werden, damit die Durchsicht keine Dauerlast wird.

#### 5.5.2 Themenseiten

Eine Themenseite ist eine **Zusammenfassung der Zusammenfassungen** (entschieden am 2026-11-12):
Chats und ihre Zusammenfassungen überschneiden sich so stark, dass man nicht jede einzeln lesen soll.
Den Kern bildet Fließtext in Abschnitten nach Gesichtspunkten, die das LLM je Thema wählt. Oben
stehen ein Überblick, dessen Länge sich nach dem Thema richtet, „Hängt zusammen mit“ und ein
Inhaltsverzeichnis. Elternseiten verweisen auf ihre Unterseiten nur mit einem Satz und dem Link.

```markdown
---
type: "topic"
topic_id: "ai/hermes-agent"
title: "Hermes Agent"
description: "Der selbst gehostete Agent auf dem Mini: Betrieb, Gedächtnis, Skills."
area: "ai"
parent: null
status: "active"
updated: "2026-09-10"
synthesized: true
sources: 89
sources_since_regen: 3
regenerated: "2026-11-13"
regen_reason: "new"
---
# Hermes Agent

<Überblick, Länge je nach Thema>

89 Chats · 2026-05-27 – 2026-09-10

**Hängt zusammen mit:** [Hindsight](hindsight.md) (14) · [LiteLLM](../homelab/litellm.md) (6)

**Inhalt:** [Aktueller Stand](#aktueller-stand) (6) · [Betrieb](#betrieb) · … · [Quellen](#quellen) (89)

## Aktueller Stand
- Hermes läuft als Container auf dem Mini ([2026-08-31](../../chats/2026/hermes-c80d2500.md))

## Betrieb                ← Abschnitte nach Gesichtspunkten, vom LLM gewählt, Fließtext
## Unterthemen            ← je Unterseite: [Titel](…): ein Satz (Zahl der Chats)
## Entscheidungen
## Verworfen
## Verlauf                ← neueste zuerst
## Quellen                ← je Chat Datum, Titel, Link (seit M3b mit Bearbeiten-Link)
```

Die Überschriften kommen aus einer Vorlage in der konfigurierten Sprache. Was das LLM schreibt
(Titel, Beschreibung, Überblick, Stand, Abschnitte, Entscheidungen, Verworfenes, Verlauf), liegt als
JSON neben der Seite in `_meta/pages/<thema>.json`, zusammen mit den Quellen und dem Fingerprint je
Chat. Die Markdown-Seite rendert der Code bei jedem Lauf daraus. Verbindungen, Unterseiten,
Inhaltsverzeichnis und Quellen sind damit immer aktuell, ohne dass das LLM sie bewahren muss.

- **Fortschreiben und Neuerzeugen sind ein Verfahren** (seit M3a): Das LLM bekommt die aktuelle
  Seite und die nächsten Chat-Dateien in Datumsreihenfolge, so viele, wie in ein Token-Budget
  passen, und gibt die ganze neue Seite zurück. Neuerzeugen ist dasselbe ab einer leeren Seite über
  alle Quellen; der Backfill ist der erste Lauf. Regel: Späteres löst Früheres ab, außer es wird
  ausdrücklich verworfen; Ablösungen kommen in den Verlauf. Jede Aussage zitiert ihre
  Zusammenfassung; eine Marke auf eine fremde Quelle macht die Antwort ungültig.
- **Gewolltes Vergessen:** Der Verlauf behält die letzten 10 Einträge ausführlich. Ältere werden
  quartalsweise zu einer datierten Kurzfassung verdichtet.
- **Neuerzeugung als Prüfung:** Nach 10 neuen Quellen (`sources_since_regen`) oder periodisch wird
  eine Seite aus allen ihren Zusammenfassungen neu erzeugt und mit der fortgeschriebenen verglichen.
  Abweichung nur im Verlauf: nichts tun. Abweichung im Stand oder bei Entscheidungen: Eintrag in
  `review.md`, der Nutzer entscheidet. Bei dieser Prüfung wird nie automatisch ersetzt.
- **Wenn sich Quellen nicht nur anhängen:** Fortgeschrieben wird nur im Normalfall, also bei einem
  neuen Chat, dessen Datum nicht vor der jüngsten Quelle der Seite liegt. Sonst wird die Seite aus
  all ihren Zusammenfassungen in Datumsreihenfolge neu erzeugt und ersetzt:
  - ein Chat ändert sich, der schon eingeflossen ist (fortgesetztes Gespräch);
  - ein älterer Chat kommt nachträglich dazu (später Import);
  - ein Quell-Chat gehört nicht mehr zur Seite: gelöscht (toter Link, §5.7), umbenannt oder
    zusammengelegt in `topics.toml`, aufgeteilt oder relabelt;
  - auf ausdrücklichen Befehl (`spine wiki regen`).

  `review.md` nennt jede neu erzeugte Seite mit Grund; den Unterschied zur vorigen Fassung zeigt
  die git-Historie der Seite (seit M3b als Link in `review.md`). Fortschreiben würde in diesen
  Fällen Aussagen doppeln oder „Späteres löst Früheres ab“ verletzen.
- **Scheitert der LLM-Aufruf einer Seite,** bleibt sie, wie sie war; der Lauf meldet das, und der
  nächste versucht es erneut.
- **Eigene Seiten:** Seiten ohne `synthesized: true` fasst die Pipeline nie an. Dort schreibt der
  Nutzer selbst, was nicht aus der KI stammt und nicht überschrieben werden soll, am besten in
  `notes/`. Verlinkt werden sie über „siehe auch“-Einträge je Thema in `topics.toml`; der Generator
  setzt sie mechanisch unter „Hängt zusammen mit“, ohne dass das LLM etwas bewahren muss.

#### 5.5.3 Repo-Layout

```text
<wiki-repo>/
├── README.md              # Index: Baum der Seiten je Bereich, Kandidaten
├── SCHEMA.md              # Konventionen im Stil der Facts-Wiki, schreibt die Pipeline
├── wiki-schema.toml       # Seitentypen topic und chat, für den knowledge-proxy, schreibt die Pipeline
├── _meta/
│   ├── topics.toml        # von Hand gepflegt, gewinnt immer
│   ├── mapping.toml       # automatische Zuordnungen, schreibt die Pipeline
│   ├── review.md          # neue Mappings, Kandidaten, Merge, geschriebene und aufgeteilte Seiten
│   └── pages/<thema>.json # Inhalt und Quellen jeder generierten Seite
├── pages/<bereich>/<thema>[/<unterthema>…].md   # generiert (synthesized: true), Tiefe offen
├── notes/…                         # von Hand, nie angefasst
└── chats/<jahr>/README.md, chats/<jahr>/<source>-<kurz-id>.md
```

- Das Front Matter jeder Chat-Datei trägt `chat_id`, `source`, `chat_date`, `content_fingerprint`,
  `areas` und die Roh-Labels der Themen. Daraus zählt die Promotion, und daran erkennt `upsert`, ob
  sich der Chat geändert hat. Ist der Name `<source>-<8 Zeichen>.md` von einem anderen Chat belegt,
  nimmt der Chat 12 Zeichen, dann die ganze ID.
- Konventionen der Facts-Wiki: kebab-case, relative Links, Front Matter. Der knowledge-proxy liest das
  Repo für Agenten als weitere Quelle vom Typ `wiki` (Trust `conversational`, nur lesen); spine selbst
  liest nie über den Proxy. Dafür braucht das Repo eine gültige `wiki-schema.toml`, und jede Datei ist
  von einem `README.md` aus verlinkt.

#### 5.5.4 Forge-Adapter und Schreibmodi

- git über die Kommandozeile (`subprocess`), Forge-API über `urllib`. Registry `FORGES` wie im
  knowledge-proxy (`src/knowledge_proxy/sources/wiki/forge.py`). Erster Adapter: **Forgejo**. GitLab
  folgt in Projekt 2. Jeder Adapter kennt das URL-Schema seiner Bearbeiten-Links.
- Jede Wiki ist ein `[[sink]]` mit `provider = "wiki"`, lokalem Klon, `forge`, `web_url`,
  Token-Quelle (`token_env` oder `token_file`, wie im knowledge-proxy; einer je Sink, mehrere dürfen
  denselben nennen), Bereichsfilter und den Schaltern (entschieden am 2026-11-12, Plan
  `2026-11-12-v2-m3b-forgejo.md`):
  - `mode = "direct_write" | "pr_only"` (die Begriffe des knowledge-proxy), **vom Nutzer eingestellt,
    Vorgabe `direct_write`**. Ausprobiert oder per API erkannt wird nichts. `pr_only` pusht auf einen
    eigenen Zweig `spine/<sink-name>` und stellt einen Pull Request (ein offener wird nur
    aktualisiert).
  - **Rückfall:** Ist `direct_write` eingestellt und verweigert Forgejo den Push, weil `main`
    geschützt ist (die API bestätigt das nach dem Fehlschlag), geht derselbe Stand als Pull Request
    hinaus. Der Lauf meldet das deutlich. Jeder andere Push-Fehler bleibt ein Fehler.
  - `approval = "auto" | "manual"` und `maintain_pages` (Vorgabe `true`) sind Schalter **jeder**
    Wiki. Eigene Wiki und Team-Wiki sind dieselbe Implementierung (§6).
- Geholt wird vor jedem Lauf per `git merge`, nicht per Rebase: Nach einem Rückfall per Squash
  gemergte Commits ließen einen Rebase scheitern; ein Merge erkennt die gleichen Änderungen. Ein
  Konflikt bricht den Merge ab, und die Wiki wird mit klarer Meldung übersprungen.
- Der Token gelangt nie in eine URL, eine Kommandozeile oder `.git/config`, sondern über die
  Umgebung als `http.extraHeader` zu git.
- **Wiederholschleife** (seit „Mehrere Wikis“): Lehnt die Forge einen Push mit `direct_write` ab,
  weil der Zweig inzwischen weiter ist, holt die Wiki per Merge und pusht erneut (§5.5.5).
- Bis zum Meilenstein „mehrere Wikis“ (§5.9) gab es einen Wiki-Sink; seitdem dürfen es mehrere
  sein (§5.5.5).

#### 5.5.5 Mehrere Wikis

Entschieden am 2026-11-13 (Brainstorming; Plan `2026-11-13-v2-mehrere-wikis.md`). Es gibt genau
eine Hauptwiki, die eigene Wiki, und beliebig viele Nebenwikis. Wörtlich: „Alle Wikis nach der
ersten sind frei konfigurierbar, und ob es Team oder nicht Team ist, sollte für diese Applikation
keinen Unterschied machen.“ Jede Nebenwiki ist ein `[[sink]]` mit `provider = "wiki"` und denselben
Schaltern (§5.5.4: `approval`, `maintain_pages`, `mode`, `tags`, `with_author`, …); einen
Team-Sonderfall im Code gibt es nicht. Der erste Anwendungsfall ist eine Team-Wiki mit anderen Nutzern:
Freigabe je Chat, Autor je Chat, und Korrekturen aus der eigenen Wiki wandern mit. Getrennt wird
über Bereiche (`tags`); feinere Themenfilter braucht es nicht. Wo unten „eigene Wiki“ steht, ist
die Hauptwiki gemeint, „andere Wiki“ ist jede Nebenwiki.

- **Die eigene Wiki** trägt `home = true`. Ab zwei Wiki-Sinks ist das Pflicht, für genau einen.
  Eine einzelne Wiki ist ohne Angabe die eigene.
- **Abdeckung:** Was nicht in der eigenen Wiki steht, kann keine andere bekommen. Deshalb liegen
  die Bereiche jeder anderen Wiki in denen der eigenen. Hat die eigene einen Bereichsfilter,
  braucht jede andere einen, dessen Bereiche darin liegen; `include_untagged` nur, wenn die eigene
  es auch hat. Sonst ist es ein Konfigurationsfehler.
- **Kopieren statt Rendern** (entschieden: „Die Team-Wiki holt“). Eine andere Wiki rendert die
  Chat-Datei nicht aus der Anreicherung. Sie kopiert die Datei des Chats aus der Arbeitskopie der
  eigenen Wiki. Mit `with_author = true` setzt sie `author` (der Name oben in `spine.toml`) ins
  Front Matter. Eine eigene Chat-Vorlage hat sie deshalb nicht; `chat_template` an einer anderen
  Wiki ist ein Konfigurationsfehler. `spine approvals --show` zeigt genau diese Kopie. Mit
  `with_author = true` trägt auch die eigene Wiki `author`; so trägt ihn auch die Wiki eines
  anderen Nutzers, die seine einzige und damit seine eigene ist.
- **Labels gehören jeder Wiki selbst.** Die `topics`-Zeile einer Kopie kommt nicht aus der eigenen
  Wiki, sondern wie in jeder Wiki aus der Anreicherung (die Roh-Labels). Aufteilungen dieser Wiki
  bleiben beim Neuschreiben eines gewachsenen Chats erhalten (§5.5.1), und
  `spine wiki relabel --sink <wiki>` frischt sie auf. Sonst gingen Aufteilungen der Team-Wiki
  verloren, wo die eigene dasselbe Thema anders aufgeteilt hat. Ein Chat mit mehreren Bereichen
  bringt alle seine Labels mit, auch die außerhalb der Bereiche der Wiki (wie bisher bei einer Wiki
  mit Filter).
- **Warten:** Fehlt die Datei in der eigenen Wiki, ist sie unlesbar oder passt ihr Fingerprint
  nicht zum Chat, wartet der Chat für die andere Wiki auf der Wiederholliste (`deferred`). Das
  passiert etwa, wenn die eigene Wiki noch nicht gelaufen ist, ihr Holen scheiterte oder sie den
  Chat mit `approval = "manual"` noch nicht bekommen hat. Geprüft wird das erst nach dem
  Bereichsfilter, sonst warteten Chats, die die Wiki nie bekommt, für immer.
- **Abgleich am Ende jedes Laufs** (entschieden: „immer wie die eigene Wiki“). Jede andere Wiki
  macht ihre Kopien gleich der eigenen Wiki, ohne neue Freigabe. Das gilt für jede ihrer
  Chat-Dateien, zu der die eigene Wiki eine Datei desselben Chats mit demselben Fingerprint hat.
  Übernommen wird deren Text, mit `author`, aber mit der `topics`-Zeile der Kopie.
  - Änderungen anderer Nutzer an einer solchen Kopie überschreibt der nächste Lauf.
  - Hat sich der Chat geändert (anderer Fingerprint), bleibt die Kopie, bis der Lauf den Chat
    ausliefert. Bei `approval = "manual"` geschieht das erst nach erneuter Freigabe.
  - Neue Dateien legt der Abgleich nie an; das bleibt dem Ausliefern mit Filter und Freigabe.
  - Eine Kopie mit dem `author` eines anderen lässt er stehen.
- **`spine wiki regen` und `relabel`** gehen für jede Wiki, die Seiten pflegt. Ohne `--sink` meinen
  sie die eigene Wiki.
- **Zweig für Pull Requests:** `spine/<sink-name>` (§5.5.4) gehört einer Instanz. Liefern mehrere
  Instanzen mit `pr_only` (oder über den Rückfall) in dieselbe Team-Wiki, braucht jede einen
  eigenen Sink-Namen, etwa mit dem eigenen Namen darin; sonst überschrieben sie sich gegenseitig
  den Pull Request. Prüfen kann das eine Instanz allein nicht; die Doku sagt es.
- **Reihenfolge:** In einem Lauf kommt die eigene Wiki vor allen anderen Sinks, egal wie
  `spine.toml` sie ordnet. `spine sync --sink <andere>` allein liest die eigene Wiki so, wie ihr
  letzter Lauf sie hinterlassen hat.
- **Vokabular aller Wikis** (entschieden: „alle Wikis zusammen“). Beim Start der Anreicherung
  rechnet die CLI das Vokabular jeder Wiki aus deren Arbeitskopie (§5.5.1) und vereinigt sie:
  jedes Thema einmal, Aliase zusammengelegt, nur Themen aus Bereichen der eigenen Bereichsliste.
  So landen eigene Chats auf Themen, die andere Nutzer in der Team-Wiki eingeführt oder in deren
  `topics.toml` festgelegt haben. Kann die Hauptwiki nicht gelesen werden, bricht die Anreicherung
  vor dem ersten Aufruf ab (rc 2), wie bisher bei einer Wiki. Kann eine Nebenwiki nicht gelesen
  werden (etwa ein Tippfehler eines anderen Nutzers in ihrer `topics.toml`), fehlt nur ihr Vokabular:
  eine Warnung, die Anreicherung läuft mit den übrigen Wikis, Einlesen und Sync laufen weiter, der
  Befehl endet mit rc 2 (entschieden am 2026-11-13, nach dem Gesamt-Review). Der Sync holt die
  Korrektur, der nächste Lauf ist wieder heil. Sonst hielte ein Fehler in einer geteilten Wiki den
  Lauf jeder Instanz an, und er heilte nicht von selbst, weil der Pull erst im Sync käme.
- **Bereiche aller Wikis** (entschieden am 2026-11-16, Spec
  `2026-11-16-v2-bereiche-aus-wikis-design.md`): Wie das Vokabular werden auch die Bereiche aller
  Wikis vereinigt, aus ihrer `_meta/areas.txt`, mit denselben Regeln für eine unlesbare Datei der
  eigenen und einer anderen Wiki. Das Vokabular wird auf diese wirksame Liste beschnitten, nicht
  mehr auf die eigene Bereichsliste.
- **Wiederholschleife bei gleichzeitigen Pushes.** Lehnt die Forge einen Push mit `direct_write`
  ab, weil der Zweig inzwischen weiter ist (non-fast-forward), holt die Wiki per Merge wie vor dem
  Lauf (§5.5.4) und pusht erneut. Das geschieht höchstens `push_attempts`-mal insgesamt (Vorgabe 3,
  je `[[sink]]`).
  - Seiten werden dabei nicht neu gerechnet. Was per Merge hereinkam, arbeitet der nächste Lauf
    ein.
  - Ein Konflikt beim Merge oder ein gescheiterter letzter Versuch bleibt ein Fehler beim
    Veröffentlichen (`publish_error`); der nächste Lauf holt ihn nach.
  - `pr_only` und der Rückfall pushen auf einen eigenen Zweig und brauchen die Schleife nicht.
- **Löschen und Zurückziehen** gelten je Wiki wie bisher: `spine delete` entfernt die Chat-Datei
  aus jeder Wiki, `spine reject --sink <wiki>` nur aus dieser.
- **Nicht in diesem Meilenstein:** eigene Sprache je Wiki, GitLab, Hindsight mit
  `content = "summary"`, mehrere pflegende Instanzen derselben Wiki (die Schleife ist nur ein
  Sicherheitsnetz) und die Facts-Wiki.

### 5.6 Nicht-LLM-Modus

- Fehlt die LLM-Konfiguration, läuft die Anreicherung nicht. Die Pipeline verhält sich wie V1 ohne
  `[tagger]`.
- Ist ein Sink konfiguriert, der eine Anreicherung voraussetzt, die keine konfigurierte Stufe
  liefert, meldet `sync` bzw. `run` das beim Start für diesen Sink: klare Meldung, rc 2, der Sink
  wird übersprungen, die anderen Sinks laufen. `ingest`, `delete` und `tag` blockiert das nicht.
  Kein stilles Zurückhalten mehr wie heute bei `require_tags` ohne Tagger.
- Hindsight und radar laufen ohne Anreicherung. Die App blendet Themen und Freigaben aus.

### 5.7 Chats löschen

Ein seltener Sonderfall, kein Alltagswerkzeug. Gelöscht wird immer ein ganzer Chat; die Hash-Ketten
laufen nie über einen Chat hinaus, andere Chats bleiben unberührt.

Löschen ist ein eigener Befehl, kein Teil des Sync-Stroms:

1. Den Chat auf die **Löschliste** setzen: `document_id`, die Dokument-IDs aller seiner Zweige,
   Zeitpunkt. Das Einlesen überspringt Chats auf der Liste, auch wenn sie im nächsten Export wieder
   auftauchen.
2. In jedem Sink löschen, der `delete()` kann: Hindsight löscht alle Zweig-Dokumente, in der eigenen
   wie in einer Team-Bank. Die Wiki löscht die Chat-Datei; Seiten mit dem dann toten Quellenlink
   werden beim nächsten Lauf neu erzeugt (§5.5.2). Wer nicht löschen kann, meldet das; der radar ist
   Prototyp und verwirft alte Turns ohnehin.
3. Events und Anreicherung des Chats aus der SSOT entfernen. Der Trigger lässt `DELETE` auf `events`
   nur für Chats auf der Löschliste zu; `UPDATE` bleibt verboten.

Scheitert ein Schritt, meldet der Befehl das; ein erneuter Aufruf setzt fort. Der V2-Export enthält
die Löschliste.

Hindsight löscht nicht, solange für ein Zweig-Dokument noch eine async-Operation offen ist
(`pending` oder `processing`). Der Sink meldet dann einen Fehler mit den offenen Operationen, und
der erneute Aufruf nach der Extraktion löscht. Sonst legte die laufende Extraktion das gerade
gelöschte Dokument wieder an. In M0 ist genau das an einer Test-Bank passiert: Der DELETE kam zu
früh, bekam 404, und 16 s später stand das Dokument mit 61 Memory-Units wieder in der Bank.

**Abgleich mit den Gründen für append-only.** Die Lösch-Regel ist die einzige Änderung an `events`
und wurde gegen die damaligen Gründe geprüft:
- *Monotone Offsets.* Die Phase-1-Spec verbot `DELETE`, damit `offset` monoton bleibt und keine
  rowid wiederverwendet wird. Seit dem SSOT-Rebuild vom 2026-07-13 ist `offset`
  `AUTOINCREMENT` und vergibt nie eine Nummer neu. Die Cursor der Sinks bleiben auch nach einer
  Löschung korrekt.
- *Trigger als Fehlerwächter.* Er sollte nur bei einem Bug feuern. Das bleibt so: Gelöscht werden
  darf nur, was vorher auf die Löschliste gesetzt wurde, `UPDATE` bleibt ganz verboten.
- *Hash-Ketten.* `prev_id` zeigt nie über einen Chat hinaus. Wird ein ganzer Chat gelöscht, bricht
  keine fremde Kette. Einzelne Turns zu bearbeiten oder zu löschen würde Ketten brechen; deshalb gibt
  es beides nicht.
- Die Phase-1-Spec sah für Löschungen ausdrücklich „bei Bedarf später Tombstone-Event“ vor. Die
  Löschliste ist genau das, nur pro Chat statt pro Turn.

**Bewusst akzeptierte Grenzen**, solange nur technische Nutzer dabei sind:
- Knowledge Pages und Mental Models in Hindsight behalten die Information bis zu ihrer nächsten
  Aktualisierung.
- Die git-Historie der Wiki und Backups behalten gelöschte Zusammenfassungen.
- In Team-Wikis entfernt der Befehl nur die eigene geteilte Zusammenfassung (§6). Was schon in
  früheren Fassungen der Team-Seiten stand, bleibt in deren git-Historie.
- Die Roh-Exporte der Quellen (`knowledge/<quelle>/…`, `~/.claude/projects`) enthalten einen
  gelöschten Chat weiter; nur die Löschliste hält ihn aus der SSOT heraus.

Echtes Tilgen (Historie umschreiben) wird erst nötig, wenn etwa HR dazukommt. Bis dahin hilft vor
allem, Heikles gar nicht erst hineinzulassen: Bereiche lassen sich per Filter aus der Wiki heraushalten
(§5.3). Gespeicherte Secrets werden an anderer Stelle gelöst.

### 5.8 Export und Import

- **Langfristig hat V2 seinen eigenen Export und Import:** Events und Löschliste als JSONL. Die
  Identitätsprüfung des heutigen `import_jsonl` (ID neu berechnen und vergleichen) bleibt erhalten.
- **Der V1-Import wird nur wenige Male gebraucht, beim Umstieg.** Weil `events` gleich bleibt, ist er
  im Kern der V2-Import mit leerer Löschliste. Er darf nach dem Umstieg wieder verschwinden.
- Beim V1-Import werden Tags nicht übernommen, sondern neu angereichert. Cursor beginnen neu; zu den
  Folgen für Hindsight siehe §5.4.
- Die Anreicherung gehört nicht in den Export. Sie ist ein Zwischenspeicher und wird bei einem Neubau
  neu erzeugt. Die Zusammenfassungen in git bleiben dabei unangetastet, weil eine Chat-Datei nur neu
  geschrieben wird, wenn sich der Chat geändert hat.
- Einmal alles anreichern kostet grob 6–10 Mio. Input-Tokens. Bei rund 200 Tokens/s Ausgabe sind das
  einige Stunden. Danach kommen pro Woche etwa 10–15 neue Chats dazu (gemessen Juli/August).
- Prüfung: Export der echten SSOT-Kopie (`knowledge/spine-new.db` im Haupt-Checkout) lässt sich ohne
  ID-Abweichung importieren.

### 5.9 Meilensteine Projekt 1

| | Inhalt | Tor |
|---|---|---|
| M0 | Zweig `v2/develop`; V1-Import; Stufenmodell mit `finish()`, `delete()` und „setzt voraus“-Angaben; Löschen samt Löschliste und Hindsight; Laufprotokoll; Nicht-LLM-Modus | Import der echten SSOT-Kopie ohne ID-Abweichung; Hindsight- und radar-Sink rendern bitgleichen Inhalt wie V1 (Tags fehlen bis M1); ein gelöschter Chat ist aus der Test-Bank verschwunden und kommt beim nächsten Einlesen nicht zurück; an einer Test-Bank geklärt, ob Hindsight bei reiner Tag-Änderung neu extrahiert |
| T | Team-Hindsight-Probe, vorgezogen aus Projekt 2 (§6): Freigabe einzelner Chats (`approval = "manual"`, Befehle zum Auflisten und Freigeben), Name des Autors im `context`, Team-Bank mit ganzen Chats; bei Bedarf der OpenWebUI-Pull | Ein nicht freigegebener Chat erreicht die Team-Bank nie; ein freigegebener kommt mit Autor an; der Lösch-Befehl entfernt ihn dort wieder |
| M1 | Anreicherung ersetzt den Tagger; Lauf zuerst über 30–50 Chats, dann über die letzten zwei Monate | JSON verlässlich; Stichprobe von 50 Zusammenfassungen überzeugt; Label-Verteilung ohne Vokabular als Ausgangswert festgehalten; Kosten gemessen |
| M2 | Chat-Dateien im Repo, Themen-Mapping, Promotion, `topics.toml`/`mapping.toml`, Index, `review.md`; noch keine Seiten. Danach kann das Team-Hindsight auch nur Zusammenfassungen bekommen | Der Nutzer würde die Themenliste so übernehmen; die Label-Verteilung zeigt, dass sich Themen mit Vokabular einpendeln und der Long Tail beherrschbar bleibt |
| M3a | Seiten fortschreiben und neu erzeugen (ein Verfahren in Stapeln), eigene Seiten und „siehe auch“, Validator, Backfill nach `chat_date`, automatisches Aufteilen durch das LLM mit offener Tiefe, Relabel, Löschen in der Wiki, Repo lesbar für den knowledge-proxy (`wiki-schema.toml`) | Stand stimmt; Quellenlinks führen zum richtigen Chat; eine bearbeitete Zusammenfassung fließt ein und überlebt einen Lauf ohne Chat-Änderung; `kp validate` ohne Fehler |
| M3b | Forgejo: Holen per Merge, Push, `mode` (`direct_write`, `pr_only`), Rückfall auf einen Pull Request bei geschütztem `main`, Token je Sink, Bearbeiten-Links; `approval` und `maintain_pages` als Schalter jeder Wiki | Push und Pull Request gegen ein Forgejo-Test-Repo; eine Bearbeitung in Forgejo fließt in die Seite ein; der Rückfall greift |
| Mehrere Wikis | Mehrere Wiki-Sinks nebeneinander (§5.5.5): Heimat der Zusammenfassungen (die eigene Wiki, `home = true`; andere Wikis kopieren und gleichen ab), `author` in Wiki-Kopien, gemeinsames Vokabular aller Wikis, Wiederholschleife bei gleichzeitigen Pushes; getrennt wird über Bereiche (`tags`) | Zwei Instanzen auf dem Laptop (die zweite spielt einen anderen Nutzer) teilen eine Team-Wiki auf einem Zweig `team` des Forgejo-Test-Repos: Ein nicht freigegebener Chat kommt nie an, ein freigegebener mit Autor; eine Korrektur in der eigenen Wiki zieht ohne LLM-Aufruf nach, ein gewachsener Chat wartet auf die Freigabe; ein Thema, das nur die Team-Wiki kennt, steht im Vokabular; gleichzeitige Pushes kommen beide an; Chats außerhalb der Team-Bereiche kommen nie an; `spine delete` entfernt den Chat aus beiden Wikis; `kp validate` ohne Fehler. Automatische Prüfungen genügen (entschieden am 2026-11-13) |
| M4 | Neuerzeugung als Prüfung, Verdichtung des Verlaufs; läuft schon produktiv (§5.10) | Abweichungen landen nachvollziehbar in `review.md` |

Die größte Sorge, die Themen, prüft das Tor nach M2, sobald die Wiki das Vokabular liefert und noch
bevor Seiten entstehen (entschieden am 2026-11-11; in M1 gibt es noch kein Vokabular). Scheitert es,
wird nachgesteuert (Vokabular, Bereiche, Schwellen). Das Tor nach M1 prüft vorher JSON,
Zusammenfassungen und Kosten.

**Das Tor von M1 ist am 2026-11-12 bestanden**, auf dem Laptop gegen die SSOT-Kopie vom 10.09.
(736 Chats) und das gehostete LLM hinter LiteLLM (Qwen auf vLLM, 262K Kontext, Denken aus; Plan
`2026-11-11-v2-m1-anreicherung.md`, Task 1 und Task 9):
- **JSON verlässlich.** Angereichert wurden die 40 neuesten Chats, dann alle 110 seit dem 10.07.,
  dann dieselben 110 noch einmal mit der erweiterten Bereichsliste, dazu die zwei längsten Chats.
  Ungültig waren 7 von rund 230 Antworten, fast alle Themenpfade mit vier Segmenten; die eine
  Reparatur-Runde hat jede behoben. Gescheitert sind Chats nur an zwei Dingen, die nicht am JSON
  liegen: an Verbindungsabbrüchen (`Connection reset by peer`, etwa 3 % der Aufrufe; der Client
  wiederholt seitdem einmal) und an einer Leerzeichen-Schleife der Schema-Decodierung bis
  `max_output_tokens` (etwa 1,3 %; der nächste Lauf holt den Chat nach, entschieden: so lassen).
  Jeder gescheiterte Chat ging beim nächsten Versuch durch.
- **Lange Chats:** Die zwei längsten (159K und 149K Tokens) passen ganz in den Kontext. Künstlich
  in je drei Teile geteilt und zusammengeführt liefen sie ohne Reparatur, bei etwa 3 % mehr Input,
  dreifachem Output und doppelter Laufzeit.
- **Stichprobe:** Der Nutzer hat einen Teil der 50 Zusammenfassungen gelesen; sie überzeugen
  („sehen soweit gut aus, ganz ok“), Fließtext durchweg auf Deutsch, Median 192 Wörter. Die
  `hard_facts` sind knapp, ihnen fehlt aber für die Facts-Wiki der Kontext: wo der Wert gilt (Host,
  Instanz), ob er bestätigter Ist-Stand oder nur besprochen ist, und woher er stammt
  (Zurückgerufenes aus der Wiki selbst, Commit-Hashes). Entschieden: mit M2 nachziehen, ebenso eine
  Grenze von drei Segmenten für Themenpfade; das Vokabular erhöht dort ohnehin `enrich_version`.
- **Bereiche:** Mit `homelab`, `ai`, `garden`, `medai`, `baking` blieben 21 von 112 Chats ohne
  Bereich (Spiele, Heimwerken). Die Bereichsliste des Tors ist deshalb `homelab`, `ai`, `garden`,
  `baking`, `gaming`, `diy`; danach blieb ein Chat ohne Bereich. `medai` entfiel, weil er in den 110
  Chats nicht vorkam. Vor dem Umstieg auf dem Mini prüfen: Ein Sink-Filter `tags = ["medai"]` wird
  dort ohne den Bereich zum Konfigurationsfehler.
- **Label-Verteilung ohne Vokabular (Ausgangswert für das Tor nach M2):** 112 Chats, 293
  verschiedene Roh-Labels, 265 davon nur einmal; 3 Themen je Chat im Median. Nach den Regeln aus
  §5.5.1 bekämen 14 Themen eine Seite, wenn nur gleiche Labels zählen, 21 mit Unterthemen und 22
  zusätzlich mit dem Abgleich ohne Bereich.
- **Kosten:** je Chat im Median 3,5K Input- und 1,3K Output-Tokens, 5 s. Alle 8 Läufe des Tors
  zusammen: 3,3 Mio. Input, 355K Output, 33 min. Hochgerechnet auf alle 736 Chats: 6–9 Mio. Input,
  1,1 Mio. Output, etwa 70 min. Eine Woche mit 10–15 neuen Chats: 130–190K Input, 15–22K Output,
  unter 2 min.
- **Weg bis Hindsight:** Ein Chat wartet zuerst (`deferred`), nach `spine enrich` kommt er an, mit
  den Bereichen als Tags.

**Das Tor von M2 ist am 2026-11-12 bestanden.** Geprüft wurde auf dem Laptop gegen dieselbe
SSOT-Kopie und dasselbe gehostete LLM wie in M1 (Plan `2026-11-12-v2-m2-wiki-themen.md`, Task 8). Die
350 Chats seit April liefen in fünf Monatsfenstern, nach jedem Fenster ein Wiki-Lauf in eine
Test-Wiki. So wuchs das Vokabular wie im Betrieb. Es gab zwei Läufe: a mit dem Prompt aus M2, b nach
dem Nachschärfen.
- **Einpendeln:** Auf denselben 112 Chats wie in M1 gab es in Lauf b statt 293 Roh-Labels noch 106,
  statt 265 Einmal-Labels noch 76; Themen mit Seite: 20 (M1: 22). Ab dem zweiten Fenster stammen
  59–78 % der Labels aus dem Vokabular; je Chat kommen 0,5–0,9 neue Labels hinzu. Lauf a pendelte
  sich enger ein (65 Roh-Labels, 0,2–0,4 neue je Chat), aber auf Kosten des Inhalts (unten).
- **Themenliste:** Der Nutzer übernimmt die Liste aus Lauf b mit drei Korrekturen in `topics.toml`
  (Backup zusammengelegt, die beiden LLM-Vergleichsthemen zusammengelegt, `homelab/hermes` zu
  `ai/hermes-agent`): 37 Themen über 350 Chats.
- **Was das Nachschärfen änderte** (entschieden: Lauf b gilt):
  - Lauf a ließ den Ort zum Thema werden: `ai/hermes-agent` stand auf 56 von 84 Hermes-Chats,
    `ai/claude-code` auf 15 von 56 Claude-Code-Chats.
  - In Lauf a verschluckten breite Themen spezifische: Hindsight ging in `ai/llm-wiki` auf.
  - Der geschärfte Prompt sagt: Themen nennen den Gegenstand, nicht den Ort; ein nur verwandtes
    bekanntes Thema passt nicht.
  - In Lauf b ist Hindsight ein eigenes Thema (38 Chats), `ai/llm-wiki` hat Unterthemen, und
    `ai/claude-code` steht noch auf 5 Chats. Die 52 Hermes-Chats mit `ai/hermes-agent` handeln laut
    Stichprobe fast alle wirklich von Hermes.
- **Harte Fakten:**
  - höchstens 10 je Chat, im Mittel 5;
  - der Ort fehlt bei 9 %;
  - Werte, die nur der Assistent nennt, sind häufiger `discussed`.
  - Commit-Hashes hielt der Prompt nicht fern; seitdem verwirft der Code Fakten der Art `commit`
    (§5.2).
- **Vorschläge zum Zusammenlegen** waren bei kleinen Themen Rauschen. Sie brauchen jetzt mindestens
  5 gemeinsame Chats (§5.5.1).
- **Kosten:** je Lauf etwa 5,3 Mio. Input- und 0,5 Mio. Output-Tokens, 33–76 min (je nach Last am
  Endpunkt). Der Block mit dem Vokabular kostet je Aufruf 160–320 Tokens.
- **Offen für später:** ein von Hand gestarteter Relabel-Befehl (Wunsch des Nutzers, vor allem am
  Anfang hilfreich). Er reichert alle Chats mit dem gewachsenen Vokabular neu an und frischt nur die
  Themen im Front Matter der Chat-Dateien auf; der bearbeitete Text bleibt.

**Das Tor von M3a ist am 2026-11-13 bestanden**, gegen dieselbe SSOT-Kopie und dasselbe
gehostete LLM (Plan `2026-11-12-v2-m3a-themenseiten.md`, Task 10).
- **Urteil des Nutzers** über Stand, Links und Aufteilung: bestanden, langfristig optimierbar.
  Wörtlich: „Als erste Version ganz ansehnlich. Ich denke, langfristig kann man es noch
  optimieren, aber erstmal passt es.“
- **Seiten:** Aus der Test-Wiki von M2 (350 Chats, 37 Themen) entstanden 75 Seiten bis in vier
  Ebenen. Das LLM teilte große Themen selbst auf, etwa `ai/hermes-agent` in sechs Unterseiten.
  `kp validate` des knowledge-proxy meldet 0 Fehler, und jede Quelle führt zu einer vorhandenen
  Chat-Datei der Seite.
- **Bearbeitete Zusammenfassung:** Ein von Hand ergänzter Satz erschien nach `spine wiki regen` auf
  der Seite, mit Link auf den richtigen Chat. Ein Lauf ohne Chat-Änderung danach rief kein LLM auf,
  machte keinen Commit und ließ Chat-Datei und Seite byte-gleich. Die Bearbeitung überstand auch
  Löschen und Relabel.
- **Fortschreiben und Neuerzeugen:** 26 neue Chats wurden auf 18 Seiten gefaltet. Ein später Chat
  erzeugte genau seine zwei Seiten neu, ein gelöschter Chat seine Seite.
- **Relabel** nach `spine enrich --all` gab 288 von 349 Chat-Dateien neue Labels, und die
  Kandidaten fielen von 327 auf 90.
- **Befund zu großen Seiten:** Bei `max_output_tokens` 8192 sprengte schon ein Stapel die Ausgabe
  großer Themen. Seitdem wird auch eine Seite geteilt, deren Falten abgeschnitten wurde. Für große
  Themen braucht es `max_output_tokens` 16384; `split_tokens` sollte etwa ein Drittel davon sein.
- **Kosten:** Backfill und Fortsetzung der 37 Themen kosteten etwa 1,2M Input- und 0,36M
  Output-Tokens. Ein Lauf mit 26 neuen Chats kostete 47 Aufrufe, vor allem durch Aufteilungen.
  Relabel mit Neuerzeugung kostete 109 Aufrufe (1,3M / 0,4M) zusätzlich zur Neu-Anreicherung
  (5,6M / 0,5M).

**Das Tor von M3b ist am 2026-11-13 bestanden** (Test-Repo
`Karl/testing-pipeline`, Plan `2026-11-12-v2-m3b-forgejo.md`, Task 7):
- Push auf `main` funktioniert.
- Eine Bearbeitung in Forgejo floss nach `spine wiki regen` in die Seite ein.
- `pr_only` öffnete einen Pull Request; nach dessen Squash-Merge holte der nächste Lauf ohne
  Konflikt und öffnete keinen leeren.
- Löschen entfernte die Datei auf `main` und erzeugte die Seiten neu.
- Kein Lauf gab den Token aus.
- Rückfall: Bei einem in der Weboberfläche geschützten `main` wurde der Push abgelehnt, und derselbe
  Stand ging als Pull Request hinaus, mit deutlicher Meldung. (Über die API darf der Token keinen
  Branch-Schutz setzen; das braucht Admin-Rechte.)

**Das Tor von „Mehrere Wikis“ ist am 2026-11-13 bestanden** (Plan `2026-11-13-v2-mehrere-wikis.md`,
Task 8). Zwei Instanzen auf dem Laptop, die zweite als anderer Nutzer mit eigener SSOT-Kopie und eigenem
`author`, teilten eine Nebenwiki auf dem Zweig `team` des Test-Repos `Karl/testing-pipeline`. Automatische
Prüfungen genügten (entschieden).
- Ein nicht freigegebener Chat kam nie an; ein freigegebener kam mit `author` an, bis auf `author` und
  `topics` byte-gleich zur Datei der Hauptwiki.
- Eine Korrektur in der Hauptwiki zog ohne LLM-Aufruf und ohne neue Freigabe nach; die Änderung eines
  anderen Nutzers an der Kopie überschrieb der nächste Lauf. Ein gewachsener Chat wartete auf die erneute
  Freigabe, und der Abgleich ließ die alte Kopie stehen.
- Ein Thema, das nur die `topics.toml` der Team-Wiki kannte, stand im Vokabular. Eine kaputte
  `topics.toml` der Nebenwiki ergab nur eine Warnung (rc 2), die Anreicherung lief weiter.
- Gleichzeitige Pushes: Der spätere wurde als „behind“ abgelehnt, per Merge geholt und erneut gepusht
  (`push_retries=1`), ohne `publish_error`.
- Chats außerhalb der Team-Bereiche kamen nie an; `spine delete` entfernte den Chat aus beiden Wikis.
- `kp validate` meldete auf der Team-Wiki 0 Fehler. Kein Lauf gab Token oder `api_key` aus.
- Kosten: 8 LLM-Aufrufe, etwa 41K Input- und 17K Output-Tokens.

### 5.10 Entwicklung und Umstieg

- Bis zum Umstieg läuft V2 nur gegen SSOT-Kopien, Test-Banken in Hindsight und Test-Repos für die
  Wiki. V1 schreibt weiter in die produktiven Banken.
- V2 läuft zum Testen auf dem Entwicklungs-Laptop, nicht auf dem Mini. Es nutzt das Hindsight auf
  dem Mini, aber nur eigene Test-Banken, nie die produktiven. So bleiben beide Versionen klar
  getrennt (entschieden).
- V1 und V2 schreiben nie gleichzeitig in dieselbe Bank; sie würden sich gegenseitig die Tags
  überschreiben.
- Der Umstieg auf dem Mini geschieht einmal, **nach M3**: Ab dann ist die Wiki fertig und lesbar.
  M4 braucht echte Wochenläufe (Neuerzeugung nach zehn neuen Quellen, Verdichtung quartalsweise) und
  entsteht deshalb schon im Betrieb.

## 6. Projekt 2: Team-Wikis und Team-Hindsight

Entschieden ist:

- **Eigene Wiki und Team-Wiki sind dieselbe Implementierung** (entschieden am 2026-11-12): derselbe
  Wiki-Sink, andere Schalter. `mode`, `approval` und `maintain_pages` hat jede Wiki seit M3b.
- Team-Wikis und die Facts-Wiki sind weitere `[[sink]]`-Ziele mit `approval = "manual"` und
  `mode = "direct_write"` oder `"pr_only"`, je nachdem, was das Projekt erlaubt. Die Facts-Wiki ist ein
  Ziel mit `pr_only`, dessen Inhalt nur harte Fakten sind. Der Sonderweg „Fakten-Vorschläge“ aus dem
  Konzept entfällt.
- **Geteilt werden einzelne Zusammenfassungen**, und zwar die Dateien aus der eigenen Wiki (§5.5).
  Freigegeben wird pro Chat und Team-Wiki: Der Autor sieht den Text der Zusammenfassung und
  entscheidet einmal. Die Instanz legt freigegebene Zusammenfassungen im Team-Repo wie in der eigenen
  Wiki unter `chats/<jahr>/…` ab, mit `author` im Front Matter. Ein Autor-Ordner entfällt
  (entschieden am 2026-11-12): Eine Namenskollision weicht auf einen längeren Namen aus (§5.5.3), und
  welche Dateien einer Instanz gehören, sagt `author`. Bei `pr_only` entscheidet danach das Team im
  Merge Request.
- **Freigaben** liegen in der SSOT-Datei der Instanz (privat, nie in einem Team-Repo): was wartet,
  was für welches Ziel freigegeben oder abgelehnt ist. Ein abgelehnter Chat kommt nicht wieder;
  ändert er sich, wird erneut gefragt. Bei `approval = "auto"` entscheidet allein der Bereichsfilter.
- **Team-Seiten entstehen aus allen geteilten Zusammenfassungen im Team-Repo**, nach denselben Regeln
  wie die eigene Wiki (§5.5). Ihre Quellenlinks zeigen auf geteilte Zusammenfassungen und
  funktionieren damit für alle.
- **Genau eine Instanz pflegt die Seiten einer Team-Wiki**, festgelegt durch einen Schalter an
  deren `[[sink]]`-Eintrag (etwa `maintain_pages = true`). Alle anderen liefern nur Zusammenfassungen.
  Ist die pflegende Instanz eine Weile nicht gelaufen, hinken die Seiten hinterher; die
  Zusammenfassungen sind trotzdem da, und der nächste Lauf holt nach. Welche Zusammenfassung schon in
  eine Seite eingeflossen ist, steht in deren Quellen. Die Pflege lässt sich deshalb jederzeit an eine
  andere Instanz übergeben, indem man den Schalter umlegt.
- **Konfliktschleife als Sicherheitsnetz:** Pflegen versehentlich zwei Instanzen dieselben Seiten oder
  kollidiert ein Push, wird neu gezogen und erneut gepusht (mit Obergrenze `push_attempts`, §5.5.5).
  ~~Neu gerechnet~~ wird dabei nicht (entschieden am 2026-11-13): Was per Merge hereinkam, arbeitet
  der nächste Lauf ein. Das beschädigt nichts. Die inhaltliche Reihenfolge bleibt das Chat-Datum.
- **GitLab-Adapter** für Merge Requests (per API; ob `git push` mit Push-Optionen genügt, ist
  ungeprüft).
- Jeder schreibt mit eigenem Token; Commits tragen seinen Namen.
- **Sprache je Wiki:** Zusammenfassungen stehen in der Sprache der Instanz. Jede Wiki kann eine
  eigene Sprache haben (Standard: die der Instanz); in ihr schreibt die pflegende Instanz die Seiten.
  Umgesetzt (2026-11-14): `language` am `[[sink]]` der Wiki, Standard `[enrich] language`.
- **Löschen:** Der Lösch-Befehl entfernt auch die eigene geteilte Zusammenfassung aus dem Team-Repo
  (bei `pr_only` per Merge Request). Die Team-Seiten erzeugen sich über den toten Quellenlink neu.
  Was schon in früheren Fassungen der Seiten stand, bleibt in der git-Historie (§5.7).

**Team-Hindsight.** Ein gemeinsames Hindsight ist im Kern Konfiguration: ein weiterer `[[sink]]`
mit `provider = "hindsight"`, der Bank des Teams und einem Bereichsfilter. Mehrere Sinks mit Filter
kann V1 schon. Zwei Dinge kommen dazu:
- `approval = "manual"` auch für diesen Sink (§5.4), damit kein privater Chat allein deshalb im Team
  landet, weil das LLM ihn einem Team-Bereich zugeordnet hat.
- Der Name des Autors in jedem Dokument (über das `context`-Feld), nur für Sinks, die das per
  Konfiguration verlangen. Sonst schreibt Hindsight die Aussagen aller Nutzer einem namenlosen
  „User“ zu. Das eigene Hindsight bleibt bitgleich (§5.4).
- **Was ein Hindsight-Sink bekommt**, stellt `content = "chat" | "summary"` ein (Standard `chat`):
  - `chat` wie bisher: jeder Zweig des Gesprächs als Transkript.
  - `summary`: ein Dokument pro Chat mit dessen Zusammenfassung aus der eigenen Wiki, genau der
    Datei, die der Autor freigegeben hat. Setzt Anreicherung und eigene Wiki voraus. Ändert sich die
    Zusammenfassung, wird das Dokument ersetzt; der Lösch-Befehl entfernt es.

  Für ein Team-Hindsight ist `summary` interessant: weniger Rauschen, keine Recall-Wiederholungen aus
  den Chats. Und es erlaubt den direkten Vergleich zwischen Wiki und Hindsight auf denselben
  Zusammenfassungen.

Gelöschte Chats entfernt der Lösch-Befehl auch aus dem Team-Hindsight (§5.7).

**Team-Hindsight-Probe.** Die Probe liegt beim Nutzer, und dieses Werkzeug soll dafür zum Einsatz
kommen. Deshalb wird dieser Teil aus Projekt 2 vorgezogen, direkt nach M0 (§5.9, Zeile T;
entschieden): Freigabe
einzelner Chats, Autorname, Team-Bank mit ganzen Chats. Der Modus `summary` folgt, sobald die eigene
Wiki Chat-Dateien schreibt (M2). ~~Was genau das Team bekommt, ist noch offen.~~ (entschieden am
2026-11-14: jeder Hindsight-`[[sink]]` wählt es mit `content`, `chat` oder `summary`, siehe unten)
Der OpenWebUI-Pull (§8.1) ist ein normaler Normalizer; er gehört nicht zu T und bekommt einen
eigenen Plan (entschieden am 2026-11-11).

Die Tore von T sind am 2026-11-11 bestanden, auf dem Laptop gegen Wegwerf-Banken im Hindsight auf
dem Mini (Plan `2026-11-11-v2-t-team-hindsight.md`, Task 6). Ein nicht freigegebener Chat erreichte
die Team-Bank nie. Ein freigegebener kam mit Autor an: Alle 11 Fakten trugen den Namen im
`context`. `spine delete` entfernte ihn aus der eigenen und der Team-Bank, und beim erneuten
Einlesen kam er nicht zurück. Umgesetzt und entschieden:
- **Autorname einmal je Instanz** oben in `spine.toml` (`author = "…"`). Ein Sink verlangt ihn mit
  `with_author = true`; das kann bisher nur der Hindsight-Sink. Der Name steht nur im `context`, die
  Turns bleiben `User:` und `Assistant:`. Team-Wikis nutzen später denselben Namen.
- **Freigaben** liegen in der Tabelle `approvals` der SSOT-Datei, je `[[sink]]`-Name und Chat, mit
  dem Fingerprint des Inhalts zum Zeitpunkt der Entscheidung. Sie gehören nicht in den Export. Nach
  einem Neubau erreicht nichts die Team-Bank, bis es erneut freigegeben ist.
- **Befehle** `spine approvals` (mit `--all` und `--show`), `spine approve`, `spine reject`.
  `approve` gibt den Chat so frei, wie er in dem Moment ist; wächst er danach, wird er erneut
  gefragt. Eine Bindung an die per `--show` gezeigte Fassung wurde verworfen: Einlesen und Freigeben
  macht derselbe Nutzer, und der Aufwand stünde in keinem Verhältnis.
- **`spine reject` zieht zurück:** Ein schon zugestellter Chat wird nur aus dieser Team-Bank
  gelöscht; SSOT und andere Sinks bleiben unberührt.
- **Unbekannte Schlüssel in `spine.toml` sind ein Konfigurationsfehler.** Sonst machte ein
  vertipptes `approval` den Team-Sink still zu `auto`. Ein Sink mit `approval = "manual"` braucht
  eine eigene Bank.
- **Zuordnung:** Hindsight schreibt die Fakten dem Namen aus dem `context` zu („User tcgoellnitz
  fragt …“, `Involving: tcgoellnitz (User)`). In der eigenen Bank ohne Namen heißt es „User …“. Ein
  Sprecher-Label in den Turns ist nicht nötig.

**Umgesetzt (2026-11-14): `content = "summary"`**, mit Korrekturen: Ändert sich die Chat-Datei in
der eigenen Wiki, ersetzt der nächste Lauf das Dokument `<chat-id>#summary` ohne neue Freigabe.
`chat` bleibt Standard. Eine Mischform gibt es nicht; dasselbe leisten zwei `[[sink]]` auf zwei
Banken. Lösch-Befehl und `spine reject` entfernen in jeder Hindsight-Bank die Zweig-Dokumente und
`<chat-id>#summary`, gleich in welchem Modus; nach einem Wechsel des Modus bleibt so nichts zurück.
Begründung und Versuch: Notiz `2026-11-14-hindsight-summary-recherche.md`.

Nahtstellen, die Projekt 1 offenhalten muss: Schreibmodi und Freigabe in der Konfiguration jedes
Sinks (§5.4, §5.5.4); Freigaben pro Chat und Ziel in der SSOT-Datei; Chat-Dateien mit `author` im
Front Matter; ein Seiten-Generator, der alle Chat-Dateien eines Repos liest; die Forge-Registry; eine
Sprachangabe je Wiki.

## 7. Projekt 3: Lokale App

Entschieden ist:

- Der Server rendert die Seiten: ein kleines Python-Framework (Flask oder Starlette; Framework und
  Server werden vor dem Bau mit dem Nutzer entschieden), Jinja2-Templates, htmx als einzelne Datei im
  Repo, eigenes CSS nach den Entwürfen. Keine Build-Kette. Optional später `pywebview` für ein eigenes
  Fenster.
- Die App ist eine eigene Schicht über dem Kern; der Kern weiß nichts von ihr. Sie darf Pakete
  haben: Framework, Server, Jinja2, `tomlkit`.
- `spine.toml` bleibt maßgeblich. Die App schreibt sie mit `tomlkit` (Kommentare und Reihenfolge
  bleiben erhalten) und liest sie unmittelbar vor dem Schreiben neu ein.
- Ansichten laut Entwurf: Übersicht, Themen, Chats, Freigaben, Wikis, Quellen, Einstellungen (Wikis,
  Quellen, Sprachmodell, Zeitplan). Ohne LLM entfallen Themen und Freigaben. Zusammenfassungen öffnet
  die App zum Bearbeiten direkt in Forgejo oder GitLab; Chats lassen sich von dort aus löschen.
- Packaging: `pip install`, ein Container, PyInstaller.

Die Entwürfe liegen neben diesem Dokument unter `2026-11-10-v2-mockups/`. Die Freigabe-Ansicht dort
zeigt noch Seitenänderungen; nach §6 gibt der Autor stattdessen einzelne Zusammenfassungen für eine
Team-Wiki frei.

Nahtstellen, die Projekt 1 offenhalten muss: Laufstatus und Zählwerte (Chats, Themen, offene
Freigaben, letzter Lauf) sind über das Laufprotokoll (§5.4) ohne die CLI-Ausgabe abfragbar. Für
„nächster Lauf“ muss die App den Zeitplan kennen; ob sie ihn selbst ausführt oder nur anzeigt, wird
in Projekt 3 entschieden.

## 8. Importwege und mehrere Nutzer

### 8.1 Importwege

- Eigene Quellen wie in V1.
- **OpenWebUI ist ein naheliegender gemeinsamer Nenner**, wo mehrere Nutzer dieselbe Instanz verwenden. Der Download der eigenen Chats mit dem
  persönlichen API-Token des Nutzers ist ausdrücklich möglich (bestätigt). Die Instanz holt die Chats
  also selbst ab, als Normalizer mit Netzwerkseite.
- Claude Code lokal wie in V1, claude.ai über das Konsolen-Snippet, ChatGPT über den Export.
- **Microsoft Copilot:** Es gibt keine Nutzer-Tokens. Nötig ist eine registrierte App mit Zugriff auf
  die Chats aller Nutzer, die jeden Chat dem richtigen Nutzer zuordnet. Das geht nur mit einem
  zentralen Server, und sei es nur als Verteiler; Copilot gehört damit zu Version 3 (§8.2). Der Nutzer
  hat selbst kein Copilot und kann nicht testen. Eine zentrale App mit Zugriff auf alle Copilot-Chats
  wirft zudem Fragen zum Datenschutz auf.

### 8.2 Mehrere Nutzer: Einzelinstanzen (entschieden)

- **Eine Instanz gehört genau einer Person**, läuft auf ihrem Rechner und hat ihre eigene SSOT. Der
  Kern bleibt einbenutzerfähig; es gibt keine Eigentümer-Spalte.
- Warum so:
  - Jeder ist Herr seiner Chats; die bleiben lokal. Nur Zusammenfassungen liegen in git und werden
    gegebenenfalls geteilt.
  - Eine lokale Einheit braucht es ohnehin, schon für den direkten Zugriff auf Claude-Code-Projekte.
  - Geht jemand aus dem Team, gehen seine Chats; die Team-Zusammenfassungen bleiben.
  - Löschen und Datenschutz bleiben pro Person einfach. Die Alternative aus dem September-Dokument
    (`owner` und `hub` im Identitäts-Hash) griffe viel tiefer in den Kern ein.
  - Wahrscheinlich bleibt es ohnehin ein Werkzeug für einzelne Nutzer.
- **Version 3:** Soll es zentral für eine ganze Organisation laufen, kommt ein zentraler Server dazu: Anmeldung,
  Copilot-Verteiler, gegebenenfalls ein zentraler OpenWebUI-Pull. Der Kern muss dafür nicht
  umgebaut werden, weil Einzelinstanzen auch nebeneinander auf einem Server laufen könnten. Mehr
  wird für Version 3 jetzt nicht vorbereitet.

## 9. Entscheidungen aus dem Brainstorming, die beim Lesen zu prüfen sind

Diese Punkte hat Claude gesetzt, nicht der Nutzer:

- In der SSOT liegt von der Anreicherung nur, was der Kern braucht, plus das Rohergebnis als
  Zwischenspeicher. Zusammenfassungen, Seiten und der ganze Zustand der Wiki liegen in git; der
  Wiki-Sink hat keine eigene Datenbank.
- Eine Chat-Datei wird nur neu geschrieben, wenn sich der Chat geändert hat (Fingerprint im Front
  Matter). Bearbeitungen überleben damit auch eine neue Anreicherung.
- Automatische Zuordnungen stehen in `_meta/mapping.toml`, Handkorrekturen in `_meta/topics.toml`.
- Unveränderliches steht auf eigenen Seiten ohne `synthesized: true`, verlinkt über „siehe auch“ in
  `topics.toml`; kein Decorator in generierten Seiten.
- Löschen ist ein eigener Befehl; der Trigger erlaubt `DELETE` nur für Chats auf der Löschliste.
- Der V2-Export enthält Events und Löschliste, nicht die Anreicherung.
- Bei Forks wird der Zweig mit dem jüngsten Blatt angereichert.
- `enrich_version` macht Anreicherungen veraltet, ein Modellwechsel nicht, eine geänderte
  Prompt-Datei auch nicht.
- Prompts und das Schätzverhältnis Zeichen/Token sind Konfiguration, nicht Code (2026-11-12).
- Kein Embedding-Abgleich in der ersten Fassung.
- `_meta/topics.toml` statt `topics.yaml`.
- Paketnamen `spine/wiki/` und `spine/sink/wiki.py`; Zweignamen `v2/develop` und `v2/<thema>`.
- Der Inhalt des Hindsight-Renderings bleibt bitgleich zu V1.
- Ein Commit pro Lauf in die Wiki.
- Die Bereichsliste wird bereinigt statt neben den Tags geführt.
- Ist eine Anreicherung konfiguriert, wartet auch Hindsight auf sie. Eine Neu-Anreicherung ohne
  Chat-Änderung lädt der Nutzer per Replay hoch (vom Nutzer am 2026-11-11 so entschieden).
- Themen-ID ist der Pfad mit Bereich; automatische Zuordnung über ID, Alias und Pfad ohne Bereich.
  Unterthemen zählen für das Elternthema mit.
- Das Vokabular liefert genau eine Wiki; die CLI rechnet es beim Start der Anreicherung aus deren
  Arbeitskopie (vom Nutzer am 2026-11-12 so entschieden, statt einer Tabelle in der SSOT-Datei).
- In vier Fällen wird eine Seite automatisch neu erzeugt (geänderter Chat, später Chat, gelöschter
  Chat, ausdrücklicher Befehl). „Nie automatisch ersetzen“ gilt nur für die Neuerzeugung als Prüfung.
- Laufprotokoll in der SSOT-Datei; der Zeitplan bleibt bis Projekt 3 extern.
- Freigaben pro Chat und Ziel in der SSOT-Datei; Sprache je Wiki.
- ~~Ohne `mode` erkennt die Instanz den Schreibweg über die Forge-API~~: Seit 2026-11-12 stellt der
  Nutzer `mode` ein (Vorgabe `direct_write`), mit Rückfall auf einen Pull Request bei geschütztem
  `main` (vom Nutzer so entschieden).
- Genau eine Instanz pflegt die Seiten einer Team-Wiki (Schalter am `[[sink]]`); die Konfliktschleife
  bleibt nur Sicherheitsnetz.
- Der Lösch-Befehl entfernt auch die eigene geteilte Zusammenfassung aus Team-Repos.
- Die eigene Wiki ist die Heimat aller Zusammenfassungen; wer Zusammenfassungen weitergibt, liest sie
  von dort.
- Hindsight-Sinks bekommen standardmäßig ganze Chats; `content = "summary"` ist die Alternative.
- Fortschreiben, Neuerzeugen und Backfill einer Seite sind ein Verfahren (Stapel nach Token-Budget);
  die LLM-Inhalte einer Seite liegen als JSON in `_meta/pages/`, die Markdown-Seite wird jeden Lauf
  gerendert (2026-11-12, Plan M3a).
- Neu erzeugt wird eine Seite, wenn ihre Quellen nicht mehr passen; das schließt Umbenennen,
  Zusammenlegen, Aufteilen und Relabel ein. Gleichstand im Datum entscheidet `chat_id`.
- Quellen zitiert das LLM über Marken; eine Marke auf eine fremde Quelle macht die Antwort ungültig.
- Holen per Merge statt Rebase; Rückfall auf einen Pull Request nur bei geschütztem Zweig, von einem
  festen Zweig `spine/<sink-name>` (2026-11-12, Plan M3b).
- Mehrere Wikis (2026-11-13, §5.5.5): die eigene Wiki per `home = true`; Abdeckung der Bereiche als
  Konfigurationsprüfung; `chat_template` nur an der eigenen Wiki; die Labels einer Kopie kommen
  aus der Anreicherung, nicht aus der eigenen Wiki; ein Chat ohne passende Datei in der eigenen
  Wiki wartet, geprüft nach dem Bereichsfilter; der Abgleich übernimmt nur bei gleichem
  Fingerprint und lässt die `topics`-Zeile der Kopie stehen; ohne `--sink` meinen `regen` und
  `relabel` die eigene Wiki; die eigene Wiki läuft zuerst; die Wiederholschleife rechnet nicht
  neu, `push_attempts` (Vorgabe 3) steht in der Konfiguration; eine unlesbare Hauptwiki stoppt die
  Anreicherung, eine unlesbare Nebenwiki nur ihr Vokabular (Warnung, rc 2; so vom Nutzer
  entschieden); `with_author` gibt es nun auch für Wikis; der Zweig `spine/<sink-name>` bleibt,
  mehrere Instanzen brauchen verschiedene Sink-Namen (Doku).
- Bereiche aus den Wikis (2026-11-16, Spec `2026-11-16-v2-bereiche-aus-wikis-design.md`;
  großteils mit dem Nutzer entschieden): jede
  Wiki darf `_meta/areas.txt` führen, von Hand gepflegt, nie von Spine oder der App geschrieben;
  die wirksame Bereichsliste ist die eigene `areas.txt` vereinigt mit diesen Dateien, bei jedem
  Lesen neu gebildet, Beschreibungen eines Bereichs alle, mit `; ` verbunden; eine unlesbare oder
  ungültige Datei der eigenen Wiki ist ein Fehler, die einer anderen Wiki (oder eine fehlende
  Arbeitskopie) eine Warnung mit rc 2; ein Filter, der einen Bereich in keiner Liste nennt, warnt
  (rc 2) und läuft wie geschrieben; der Filter wächst nie von selbst, die App bietet
  **Aufnehmen** und **Entfernen** an, nie an der Heim-Wiki; alte Chats bekommen neue Bereiche
  erst nach `spine enrich --all` und Replay.

## 10. Risiken und offene Fragen

| Risiko | Einschätzung | Wie geprüft oder begrenzt |
|---|---|---|
| Themen pendeln sich nicht ein | im Tor von M2 eingependelt (auf 112 Chats 293 → 106 Roh-Labels); Long Tail 0,5–0,9 neue Labels je Chat | Overrides in `topics.toml`; später ein Relabel-Befehl (§5.9) |
| JSON vom gehosteten LLM unzuverlässig | im Tor von M1 nicht eingetreten | Validierung und eine Reparatur-Runde reichten (7 von ~230); offen bleibt die seltene Leerzeichen-Schleife (§5.9) |
| Ein Chat scheitert dauerhaft und erreicht Hindsight nie | gering, vor dem Umstieg klären | Heute: bei jedem Lauf neuer Versuch, `deferred` im Sync; denkbar: nach N Fehlschlägen aussetzen bis `--all` |
| Ein Fehler im „Aktuellen Stand“ verfestigt sich | mittel | Quellenlinks je Aussage; Neuerzeugung als Prüfung; Korrektur an der Zusammenfassung |
| Durchsicht wird zur Last | mittel | Automatisierung erst erhöhen, wenn Vorschläge sich bewähren; Bericht kurz halten |
| Seiten werden nicht genutzt | erst spät sichtbar | Nutzung über die Logs des knowledge-proxy zählen |
| Gelöschtes bleibt in git-Historie und Backups | akzeptiert für technische Nutzer | echtes Tilgen, bevor etwa HR dazukommt; Heikles per Bereichsfilter heraushalten |
| Copilot braucht eine zentrale App | verschoben | Version 3, mit Tester und Klärung des Datenschutzes |

## 11. Dem Bauenden überlassen

- Das genaue Tabellenschema der Anreicherung und der Löschliste.
- Format von `mapping.toml` und des Front Matters der Chat-Dateien, soweit §5.5.3 nichts festlegt.
- Prompt-Formulierungen, Zahl der Wiederholungen, Schwelle fürs Aufteilen langer Chats.
- CLI-Namen (etwa `spine enrich`, `spine delete`, der Befehl zum Neuerzeugen einer Seite).
- Aufbau von `review.md` und der Index-Seiten.
