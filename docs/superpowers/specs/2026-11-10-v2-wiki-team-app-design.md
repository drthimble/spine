# Version 2: Anreicherung, Wiki, Team-Wikis und lokale App

**Datum:** 2026-11-10
**Status:** Entwurf aus dem Brainstorming, noch nicht freigegeben
**Herkunft:** Konzept „Themenschicht für die knowledge-pipeline“ (erstes Brainstorming mit einer
anderen KI, nicht bindend), V2-Skizze vom September (Branch `claude/version-2-scaling-discussion`),
Brainstorming vom 2026-11-10. Wo dieses Dokument von beiden abweicht, gilt dieses Dokument.

## 1. Worum es geht und warum

Drei Dinge fehlen der Pipeline heute.

1. **Der aktuelle Stand eines Themas.** Hindsight lernt den Werdegang, invalidiert aber nichts. „Wo
   stehe ich bei X, und seit wann?“ muss bei jeder Abfrage aus dem Verlauf neu verdichtet werden, und
   die Abfragen wachsen mit jedem Import. Knowledge Pages und Mental Models verdichten nur von Hand
   angelegte Themen und sind Hindsight-spezifisch. Gesucht ist eine automatisch gepflegte,
   Hindsight-unabhängige Wiki: pro Chat eine datierte Zusammenfassung, pro wiederkehrendem Thema eine
   fortgeschriebene Seite mit Stand, Entscheidungen, Verworfenem und Verlauf. Als Markdown in git,
   ohne KI lesbar, aus der SSOT jederzeit neu baubar.
2. **Teilen im Team, ohne die Kontrolle abzugeben.** Jeder Nutzer bleibt Herr seiner eigenen Daten.
   Geteilt wird nur, was er ausdrücklich freigibt, in Team-Wikis.
3. **Etwas Sichtbares.** Ohne aufgeräumte Oberfläche probiert kaum jemand so ein Werkzeug aus. Trotzdem muss
   alles ohne Oberfläche nutzbar bleiben.

Geplant wird primär für einen Nutzer, aber so, dass
andere eine eigene Instanz bekommen können.

## 2. Ziele, Nicht-Ziele, Anti-Ziele

**Ziele**
- Eine Anreicherungsstufe, die pro Chat mit einem LLM-Aufruf Zusammenfassung, Bereiche und Themen
  erzeugt und das heutige Tagging ersetzt.
- Ein Wiki-Sink, der daraus die eigene Wiki pflegt und in ein git-Repo schreibt.
- Team-Wikis mit Freigabe durch den Autor, direkt geschrieben oder per Merge Request.
- Optional ein gemeinsames Team-Hindsight, in das jede Instanz nur Freigegebenes liefert.
- Eine lokale App (Übersicht, Themen, Freigaben, Einstellungen), die dieselbe Konfiguration bearbeitet,
  die man auch von Hand pflegen kann.

**Nicht-Ziele**
- Hindsight ersetzen. Hindsight bleibt das Langzeitgedächtnis; die Wiki ergänzt es um den aktuellen
  Stand eines Themas (entschieden).
- Autoritative Fakten speichern (das bleibt die Facts-Wiki) und Zeitpunkt-Abfragen der Art „Was galt
  am 3. März?“.
- Ein zentraler Mehrbenutzer-Server mit Anmeldung, Gruppen und Rechten in der App. Mehrere Nutzer
  heißt mehrere Instanzen; Gruppen und Rechte sind die Rechte an git-Projekten.
- Copilot-Import, solange niemand ihn testen kann. Bilder in Inhalten.

**Anti-Ziele: Fehlschlag, selbst wenn es technisch läuft**
- Das LLM wird zur Pflicht. Ohne LLM muss die Pipeline weiter wie V1 funktionieren.
- Die App braucht eine Frontend-Build-Kette oder einen Berg an Abhängigkeiten.
- Etwas ist nur noch über die Oberfläche bedienbar.
- Es läuft nur auf einem Cluster.
- Private Inhalte gelangen ohne ausdrückliche Freigabe in ein Team-Wiki.
- Themen zersplittern oder verklumpen so, dass die Seiten nutzlos werden.
- Die Durchsicht von Vorschlägen und Berichten wird zur Dauerlast.

## 3. Rahmenbedingungen

- **Eigener Entwicklungszweig.** V2 entsteht auf `v2/develop`. Feature-Branches heißen `v2/<thema>`
  und werden dorthin zurückgeführt. `main` bleibt V1, läuft auf dem Mini weiter und bekommt bis zur
  Ablösung nur Fehlerbehebungen. (Ein Zweig namens schlicht `v2` ginge nicht neben `v2/…`.)
- **Alles änderbar, was sich gut begründen lässt**, auch das SSOT-Schema. SSOT-Struktur, Sinks und
  Normalizer sind aber nicht grundlos so, wie sie sind. Kein Umbau um seiner selbst willen.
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

Jeder Nutzer betreibt eine eigene Instanz auf seinem Rechner. Außerhalb liegen nur git-Repos, das LLM
und die optionalen Gedächtnis-Dienste.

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

1. **einlesen**, wie V1: Normalizer schreiben in die append-only SSOT.
2. **anreichern**, neu und optional: pro Chat ein LLM-Aufruf. Das Ergebnis liegt in der SSOT-Datei,
   getrennt von `events`.
3. **ausliefern**, wie V1 die Sinks, plus Wiki-Sink. Ein Sink kann eine Anreicherung voraussetzen.

Die Projekte werden in dieser Reihenfolge gebaut: 1 Anreicherung und eigene Wiki (§5, vollständig
beschrieben), 2 Team-Wikis (§6), 3 lokale App (§7). Für 2 und 3 hält dieses Dokument fest, was
entschieden ist und welche Nahtstellen Projekt 1 offenhalten muss. Beide werden vor dem Bau eigens
durchgesprochen.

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
- **Speicher:** eigene Tabellen in der SSOT-Datei, getrennt von `events` (wie heute
  `document_tags`), je Chat eine aktuelle Anreicherung. Schlüssel ist die `document_id`.
- **Aktualität:** Eine Anreicherung ist aktuell, wenn ihr `content_fingerprint` (Hash der geordneten
  Event-IDs, `spine/tagger/store.py`; übersteht Export, Import und Neubau) und ihre `enrich_version`
  (Version von Prompt und Schema) zu heute passen. Ein Modellwechsel macht sie nicht veraltet; dafür
  gibt es ein ausdrückliches „alles neu anreichern“.
- **Chats mit Forks:** Angereichert wird der Zweig mit dem jüngsten Blatt, also der aktuelle Stand
  des Gesprächs. Die Alternativen bleiben in Hindsight (every-fork-wins).
- **Änderungen zählen wie Events.** Jede neue oder geänderte Anreicherung bekommt eine fortlaufende
  Nummer in einem eigenen Änderungsprotokoll. Der Sink-Runner behandelt „neue Events“ und „neue
  Anreicherung“ gleich: Ein Chat, dessen Anreicherung sich geändert hat, geht beim nächsten Sync
  erneut an jeden Sink, der diese Anreicherung nutzt. So kommt auch ein neu bestimmter Bereich bei
  Hindsight an. Ein Sink bekommt einen Chat aber nur dann neu, wenn sich die Teile geändert haben, die
  er nutzt (Hindsight: die Bereiche; Wiki: die Zusammenfassung).
- **Lange Chats:** Der Endpunkt hinter LiteLLM hatte zuletzt 262K Tokens Kontext (Stand September,
  kann sich ändern). Der größte bekannte Chat hat grob 165–190K Tokens. Aufteilen und Zusammenführen
  gibt es nur als Reserve oberhalb einer konfigurierbaren Schwelle.
- **Verlässliches JSON:** Denken des Modells abschalten (bei Qwen über `chat_template_kwargs`, wie
  bei der Hindsight-Extraktion), `finish_reason` prüfen, das Ergebnis gegen das Schema validieren
  (handgeschrieben, kein `jsonschema`), bei Fehlern begrenzt wiederholen. Scheitert ein Chat
  endgültig, wird er gemeldet und beim nächsten Lauf erneut versucht; die anderen Chats laufen
  weiter.
- **Sprache:** Struktur immer Englisch (JSON-Schlüssel, Slugs, Front Matter, Dateinamen). Aller
  Fließtext steht in einer konfigurierbaren Sprache. Ein späterer Wechsel bedeutet Neuaufbau, daher
  vor dem ersten großen Lauf festlegen.
- **Fremdinhalte:** Web-Inhalte in Assistentenantworten werden als extern gekennzeichnet und nur dann
  Entscheidung oder Stand, wenn der Nutzer sie im Gespräch aufgreift. Aus dem Gedächtnis
  zurückgerufene Inhalte gelten nicht als neue Entscheidung.

### 5.2 Ergebnis-Schema pro Chat

```json
{
  "schema_version": 1,
  "title": "Topic layer for the knowledge-pipeline",
  "areas": ["ai"],
  "topics": [
    {"raw": "ai/topic-layer", "role": "primary", "known": false},
    {"raw": "ai/hindsight", "role": "secondary", "known": true}
  ],
  "summary": "Prose, 150-400 words, chronological within the chat.",
  "decisions": [{"topic": "ai/topic-layer", "text": "SQLite instead of Postgres", "supersedes": null}],
  "state_changes": [{"topic": "ai/hindsight", "before": "Knowledge Pages planned", "after": "replaced by the wiki"}],
  "rejected": [{"topic": "ai/topic-layer", "option": "Trust level 2", "reason": "violates never-better-than-source"}],
  "open_questions": ["How stable is topic normalisation?"],
  "hard_facts": [{"topic": "homelab/reranker", "kind": "port", "key": "llama.cpp reranker", "value": "30009"}]
}
```

- `chat_id`, `source` und `chat_date` liefert nicht das LLM, sondern die SSOT. `chat_date` ist der
  Zeitstempel des letzten Events im angereicherten Zweig.
- `areas` kommen nur aus der Bereichsliste (§5.3). `topics[].raw` ist ein Pfad
  `bereich/thema[/unterthema]`; das erste Segment ist ein Bereich. `known` sagt, ob das Label aus der
  mitgegebenen Themenliste stammt.
- `decisions`, `state_changes` und `rejected` tragen das Zeitliche; daraus schreibt die Wiki Stand und
  Verlauf fort. Verworfenes wird festgehalten, damit es nicht später wieder als Stand auftaucht.
- `hard_facts` enthält nur Nachschlagewerte (Ports, Pfade, Versionen, Konfigwerte) und speist
  später die Facts-Wiki (Projekt 2).
- Zielgröße 1–2k Tokens pro Chat.

### 5.3 Bereiche statt Tags

- Die heutige Taxonomie-Datei (`tags.txt`) wird zur **Bereichsliste**: eine Zeile pro Bereich,
  optional mit Steuerhinweis, Größenordnung 8–12 Einträge. Sie wird bereinigt: Facetten wie
  `testing` und `design` fallen weg, `knowledge-pipe` wird ein Thema unter einem Bereich, fehlende
  Bereiche kommen dazu, wenn es Chats dafür gibt. Stand der SSOT-Kopie vom September: `homelab` 290,
  `knowledge-pipe` 204, `ai` 164, `testing` 130, `garden` 61, `design` 50, `medai` 26, `baking` 23.
- Ein Chat darf mehrere Bereiche tragen. Ein Thema hat genau einen: das erste Segment seiner ID
  (§5.5.1), beim Anlegen das des ersten Roh-Labels, änderbar in `topics.toml`.
- Sinks filtern weiterhin nach Bereichen (heute `[[sink]] tags = …`). Bevor die Liste bereinigt wird,
  auf dem Mini nachsehen, welche Filter im Einsatz sind; `medai` dient dem Routing.
- Die `project:*`-Tags in Hindsight stammen nicht von der Pipeline und sind hier nicht betroffen.

### 5.4 Sinks erklären, was sie brauchen

- Jeder Sink-Typ erklärt, welche Anreicherung er **voraussetzt** (Wiki: Zusammenfassung; Sink mit
  Bereichsfilter: Bereiche) und welche er **nutzt, wenn vorhanden** (Hindsight: Bereiche als Tags).
  Ist eine Anreicherung konfiguriert, wartet auch ein Sink, der sie nur nutzt, bis sie aktuell ist.
  Sonst ginge ein neuer Chat erst ohne und gleich darauf noch einmal mit Bereichen hinaus.
- Der Runner liefert einen Chat erst dann an einen Sink aus, wenn die vorausgesetzte Anreicherung
  aktuell ist. Das ersetzt `require_tags`, „settled“ und das Zurückstellen über `sink_failures`;
  `sink_failures` bleibt reine Fehlerliste.
- Neuer optionaler Haken am Sink: **`finish()`** am Ende eines Laufs, analog zum optionalen `render`,
  das der radar-Sink eingeführt hat.
- **`approval = "auto" | "manual"` ist ein Schalter jedes Sinks**, nicht nur der Wiki. In Projekt 1
  gibt es nur `auto`; `manual` (Chat oder Seite wartet in der Freigabe-Warteschlange) kommt mit
  Projekt 2 und gilt dann für Team-Wikis wie für ein Team-Hindsight (§6).
- Der Inhalt, den der Hindsight-Sink rendert, bleibt bitgleich zu V1. Die Tags ändern sich dagegen:
  Bereiche aus der bereinigten Liste statt der alten Tags. Ob Hindsight bei einer reinen
  Tag-Änderung neu extrahiert, ist ungeklärt und wird in M0 an einer Test-Bank geprüft. Extrahiert es
  neu, kostet der Umstieg einmalig Stunden. Ob das in Kauf genommen wird oder die Bereiche aus der
  Haupt-Bank herausbleiben, entscheidet der Nutzer dann, vor dem Umstieg.
- Jeder Lauf schreibt ein **Laufprotokoll** in die SSOT-Datei: Beginn, Ende, Zählwerte je Stufe und
  Sink, Fehler. So ist der Status ohne die CLI-Ausgabe lesbar. Geplant wird weiter von außen (cron,
  launchd, Zeitplan des Containers); ob die App in Projekt 3 selbst plant, wird dort entschieden.

### 5.5 Wiki-Sink

**Aufteilung im Code:** ein dünner Adapter in `spine/sink/wiki.py`, die eigentliche Logik in einem
eigenen Paket `spine/wiki/` (Themen, Seiten, Repo, Forge-Adapter).

**Ablauf eines Laufs**

1. `upsert` je ausgeliefertem Chat: Zusammenfassung als Datei `chats/<jahr>/<source>-<kurz-id>.md`
   schreiben und den Chat als „einzuarbeiten“ vormerken. Die Datei ändert sich nur, wenn sich der
   Chat selbst ändert.
2. `finish`:
   1. `_meta/topics.toml` aus dem Repo lesen; menschliche Overrides gewinnen immer.
   2. Roh-Labels auf Themen abbilden, Promotion prüfen.
   3. Betroffene Themenseiten fortschreiben, streng in `chat_date`-Reihenfolge, bei Gleichstand nach
      SSOT-Offset. (Das betrifft etwa alle 346 Perplexity-Chats, die denselben Zeitstempel
      `2025-01-01T00:00:00` tragen; sie sind alt, eine Sonderbehandlung braucht es nicht.)
   4. Seiten validieren: Front Matter, Pflichtabschnitte, Links zeigen auf existierende
      Zusammenfassungen.
   5. Index-Seiten und `_meta/review.md` aktualisieren.
   6. Ein Commit pro Lauf, Push über den Forge-Adapter.
3. Scheitert `finish`, holt der nächste Lauf nach. Welche Zusammenfassung schon in welche Seite
   eingeflossen ist, hält der eigene Zustand fest (§5.5.4).

#### 5.5.1 Themen

Vier Schichten wie im Konzept, mit einer Änderung:

1. Feste oberste Ebene ist die Bereichsliste (§5.3).
2. Kontrolliertes Vokabular im Prompt: alle kanonischen Themen mit Aliases werden mitgegeben, das LLM
   wählt primär daraus und darf neue vorschlagen.
3. **Kein Embedding-Abgleich in der ersten Fassung.** Erst in M1 messen, ob die Schichten 1, 2 und 4
   tragen. Ein Embedding-Endpunkt kommt nur dazu, wenn nötig, dann als Adapter.
4. Menschliche Korrektur in `_meta/topics.toml`: kanonische Themen, Aliases, Overrides, Bereich je
   Thema. `set_by = human` gewinnt immer gegen `auto`.

Roh-Labels werden nie verändert. Split, Merge und Umbenennen sind Änderungen am Mapping plus
Neuerzeugung der betroffenen Seiten.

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
- **Woher das Vokabular kommt:** Die Anreicherung läuft vor allen Sinks und kennt kein Wiki-Repo.
  Deshalb veröffentlicht die Wiki, die das Vokabular liefert, nach jedem `finish` ihre kanonischen
  Themen samt Aliases in eine Tabelle der SSOT-Datei. Die Anreicherung liest beim nächsten Lauf diese
  Tabelle; ein Lauf Verzögerung ist in Ordnung. Genau eine Wiki liefert das Vokabular, festgelegt in
  der Konfiguration; in Projekt 1 ist es die eigene. Team-Wikis ordnen Roh-Labels über ihre eigene
  `topics.toml` zu. Ohne Wiki bekommt die Anreicherung kein Vokabular und liefert nur Roh-Labels.

- **Promotion:** Ein Thema bekommt eine Seite ab 3 verschiedenen Chats über mindestens 14 Tage
  (Startwerte, konfigurierbar). Darunter bleibt es Kandidat: gezählt, im Index sichtbar, ohne Seite.
  Ohne Aktivität über 6 Monate wird es `dormant`; die Seite bleibt.
- **Split:** dieselbe Regel rekursiv; zusätzlich ein Vorschlag im Bericht, wenn eine Seite etwa 4k
  Tokens überschreitet.
- **Merge:** Vorschlag, wenn zwei Seiten einen großen Teil ihrer Quell-Chats teilen.
- Splits und Merges sind anfangs nur Vorschläge in `review.md`. Umgesetzt wird in `topics.toml`.

#### 5.5.2 Themenseiten

```markdown
---
type: topic
topic_id: homelab/reverse-proxy
title: Reverse Proxy
area: homelab
updated: 2026-11-10
status: active
synthesized: true
sources: 9
parent: homelab
---
# Reverse Proxy

## Aktueller Stand
- Caddy ersetzt nginx als Reverse Proxy ([2026-11-10](../../chats/2026/claude-code-1a2b3c4d.md))

## Geltende Entscheidungen
## Verworfen
## Verlauf
## Unterthemen
## Quellen
```

Die Überschriften stehen in der konfigurierten Sprache.

- **Fortschreiben:** Eingabe sind die aktuelle Seite, die themenrelevanten Teile einer neuen
  Zusammenfassung und deren Datum. Regel: Späteres löst Früheres ab, außer es wird ausdrücklich
  verworfen; Ablösungen kommen in den Verlauf. Jede Aussage im Stand verlinkt ihre Zusammenfassung.
- **Gewolltes Vergessen:** Der Verlauf behält die letzten 10 Einträge ausführlich. Ältere werden
  quartalsweise zu einer datierten Kurzfassung verdichtet.
- **Neuerzeugung als Prüfung:** Nach 10 neuen Quellen (oder periodisch) wird eine Seite aus allen
  ihren Zusammenfassungen neu erzeugt und mit der fortgeschriebenen verglichen. Abweichung nur im
  Verlauf: nichts tun. Abweichung im Stand oder bei Entscheidungen: Eintrag in `review.md`, der
  Nutzer entscheidet. Bei dieser Prüfung wird nie automatisch ersetzt.
- **Wenn sich Quellen nicht nur anhängen:** Fortgeschrieben wird nur im Normalfall, also bei einem
  neuen Chat, dessen Datum nicht vor der jüngsten Quelle der Seite liegt. In drei Fällen wird die
  Seite stattdessen aus all ihren Zusammenfassungen in Datumsreihenfolge neu erzeugt und ersetzt:
  wenn sich ein Chat ändert, der schon eingeflossen ist (fortgesetztes Gespräch); wenn ein älterer
  Chat nachträglich dazukommt (später Import); wenn alles neu angereichert wurde. Der Unterschied
  zur vorigen Fassung steht in `review.md`. Fortschreiben würde in diesen Fällen Aussagen doppeln
  oder „Späteres löst Früheres ab“ verletzen.

#### 5.5.3 Repo-Layout

```text
<wiki-repo>/
├── README.md              # Index: alle Themen, Status, Aktivität
├── SCHEMA.md              # Konventionen im Stil der Facts-Wiki
├── wiki-schema.toml       # Seitentypen topic und chat, für den knowledge-proxy
├── _meta/
│   ├── topics.toml        # von Hand gepflegt
│   └── review.md          # neue Mappings, Kandidaten, Split/Merge, Abweichungen
├── pages/<bereich>/<thema>.md
└── chats/<jahr>/<source>-<kurz-id>.md
```

Konventionen der Facts-Wiki: kebab-case, relative Links, Front Matter. Der knowledge-proxy liest das
Repo als weitere Quelle vom Typ `wiki` (Trust `conversational`, nur lesen); dafür braucht das Repo
eine gültige `wiki-schema.toml`.

#### 5.5.4 Eigener Zustand des Wiki-Sinks

Eine eigene SQLite-Datei je Wiki, wegwerfbar und aus SSOT plus Repo rekonstruierbar. Sie hält:
Mapping Roh-Label → Thema (mit `set_by`), Themen (Status, Bereich), welche Zusammenfassung in welche
Seite eingeflossen ist, Seitenstand (letztes Fortschreiben, letzte Neuerzeugung, Commit). Das Konzept
enthält eine Tabellenskizze; sie ist Ausgangspunkt, nicht Vorgabe. Die Zusammenfassungen selbst liegen
in der SSOT-Anreicherung, nicht hier.

#### 5.5.5 Forge-Adapter und Schreibmodi

- git über die Kommandozeile (`subprocess`), Forge-API über `urllib`. Registry `FORGES` wie im
  knowledge-proxy (`src/knowledge_proxy/sources/wiki/forge.py`). Erster Adapter: **Forgejo**. GitLab
  folgt in Projekt 2.
- Jede Wiki ist ein `[[sink]]` mit `provider = "wiki"`, Repo-URL, Token-Quelle (Umgebungsvariable oder
  Datei, wie im knowledge-proxy), Bereichsfilter und zwei Schaltern:
  - `mode = "direct_write" | "pr_only"` (die Begriffe des knowledge-proxy),
  - `approval = "auto" | "manual"`.
- In Projekt 1 gibt es nur die eigene Wiki mit `direct_write` und `auto`. Die übrigen Kombinationen
  sind Projekt 2; die Konfiguration kennt sie trotzdem von Anfang an und weist sie bis dahin mit
  klarer Meldung ab.

### 5.6 Nicht-LLM-Modus

- Fehlt die LLM-Konfiguration, läuft die Anreicherung nicht. Die Pipeline verhält sich wie V1 ohne
  `[tagger]`.
- Ist ein Sink konfiguriert, der eine Anreicherung voraussetzt, bricht `spine` beim Laden der
  Konfiguration mit einer klaren Meldung ab. Kein stilles Zurückhalten mehr wie heute bei
  `require_tags` ohne Tagger.
- Hindsight und radar laufen ohne Anreicherung. Die App blendet Themen und Freigaben aus.

### 5.7 V1-Import

- V2 importiert den V1-JSONL-Export. Ändert V2 das `events`-Schema, übersetzt der Import das
  V1-Format. Die Identitätsprüfung des heutigen `import_jsonl` (ID neu berechnen und vergleichen)
  bleibt erhalten oder wird durch eine gleichwertige ersetzt.
- Tags werden nicht übernommen, sondern neu angereichert. Cursor beginnen neu; zu den Folgen für
  Hindsight siehe §5.4.
- **Der V2-Export trägt die Anreicherung mit.** Sie kostet Stunden an LLM-Zeit und fällt bei
  Wiederholung anders aus. Ein Neubau aus einem V2-Export stellt sie wieder her, statt neu
  anzureichern, und die Wiki kommt gleich heraus. Der V1-Import bringt naturgemäß keine mit.
- Einmal alles anreichern kostet grob 6–10 Mio. Input-Tokens. Bei rund 200 Tokens/s Ausgabe sind das
  einige Stunden. Danach kommen pro Woche etwa 10–15 neue Chats dazu (gemessen Juli/August).
- Prüfung: Export der echten SSOT-Kopie (`knowledge/spine-new.db` im Haupt-Checkout) lässt sich ohne
  ID-Abweichung importieren.

### 5.8 Meilensteine Projekt 1

| | Inhalt | Tor |
|---|---|---|
| M0 | Zweig `v2/develop`; V1-Import; Stufenmodell mit `finish()` und „setzt voraus“-Angaben; Laufprotokoll; Nicht-LLM-Modus | Import der echten SSOT-Kopie ohne ID-Abweichung; Hindsight- und radar-Sink rendern bitgleichen Inhalt wie V1 (Tags fehlen bis M1); an einer Test-Bank geklärt, ob Hindsight bei reiner Tag-Änderung neu extrahiert |
| M1 | Anreicherung ersetzt den Tagger; Lauf zuerst über 30–50 Chats, dann über die letzten zwei Monate | JSON verlässlich; Stichprobe von 50 Zusammenfassungen überzeugt; Label-Verteilung zeigt, dass sich Themen einpendeln und der Long Tail beherrschbar bleibt; Kosten gemessen |
| M2 | Themen-Mapping, Promotion, `topics.toml`, Index, `review.md`; noch keine Seiten | Der Nutzer würde die Themenliste so übernehmen |
| M3 | Seiten fortschreiben, Validator, Backfill nach `chat_date`, Forgejo-Push, Lesen über den knowledge-proxy | Stand stimmt; Quellenlinks führen zum richtigen Chat |
| M4 | Neuerzeugung als Prüfung, Verdichtung des Verlaufs; läuft schon produktiv (§5.9) | Abweichungen landen nachvollziehbar in `review.md` |

Das Tor nach M1 ist das wichtigste: Es prüft die größte Sorge, die Themen, mit einem Bruchteil des
Aufwands. Scheitert es, wird nachgesteuert (Vokabular, Bereiche, Schwellen), bevor Seiten entstehen.

### 5.9 Entwicklung und Umstieg

- Bis zum Umstieg läuft V2 nur gegen SSOT-Kopien, Test-Banken in Hindsight und Test-Repos für die
  Wiki. V1 schreibt weiter in die produktiven Banken.
- V1 und V2 schreiben nie gleichzeitig in dieselbe Bank; sie würden sich gegenseitig die Tags
  überschreiben.
- Der Umstieg auf dem Mini geschieht einmal, **nach M3**: Ab dann ist die Wiki fertig und lesbar.
  M4 braucht echte Wochenläufe (Neuerzeugung nach zehn neuen Quellen, Verdichtung quartalsweise) und
  entsteht deshalb schon im Betrieb.

## 6. Projekt 2: Team-Wikis

Entschieden ist:

- Team-Wikis und die Facts-Wiki sind weitere `[[sink]]`-Ziele mit `approval = "manual"` und
  `mode = "direct_write"` oder `"pr_only"`, je nachdem, was das Projekt erlaubt. Die Facts-Wiki ist ein
  Ziel mit `pr_only`, dessen Inhalt nur harte Fakten sind. Der Sonderweg „Fakten-Vorschläge“ aus dem
  Konzept entfällt.
- **Die Freigabe durch den Autor ist immer das erste Tor.** Vorschläge liegen in einer lokalen
  Warteschlange. Geteilt wird nur der Text; Quellen erscheinen im Team-Wiki als Datum ohne Link auf
  private Chats. Bei `pr_only` entscheidet danach das Team im Merge Request.
- **Vorschläge werden gegen die aktuelle Team-Seite gerechnet**, nicht gegen die eigene. Bevorzugt
  kleine Zeilenänderungen statt ganzer Seiten, damit git parallele Änderungen meist selbst
  zusammenführt.
- **Konfliktschleife:** Bei `direct_write` und abgewiesenem Push neu ziehen, neu rechnen, erneut pushen
  (mit Obergrenze). Bei `pr_only` prüft jeder Lauf die eigenen offenen Merge Requests; hat sich die
  Seite auf `main` geändert, wird der Vorschlag neu gerechnet und der Merge Request aktualisiert. Wer
  zuerst landet, gewinnt. Die inhaltliche Reihenfolge bleibt das Chat-Datum.
- **GitLab-Adapter** für Merge Requests (per API; ob `git push` mit Push-Optionen genügt, ist
  ungeprüft).
- Jeder schreibt mit eigenem Token; Commits tragen seinen Namen.
- **Freigabe-Warteschlange:** ein gemeinsamer Speicher im Kern. Der Runner legt dort Chats für Sinks
  mit `approval = "manual"` ab, statt sie auszuliefern; der Wiki-Sink legt in `finish`
  vorgeschlagene Seitenänderungen dort ab. Freigegebenes wird beim nächsten Lauf ausgeliefert.
- **Sprache je Wiki:** Zusammenfassungen stehen in der Sprache der Instanz. Jede Wiki kann eine
  eigene Sprache haben (Standard: die der Instanz); in ihr schreibt der Seiten-Updater.

**Team-Hindsight.** Ein gemeinsames Hindsight ist im Kern Konfiguration: ein weiterer `[[sink]]`
mit `provider = "hindsight"`, der Bank des Teams und einem Bereichsfilter. Mehrere Sinks mit Filter
kann V1 schon. Zwei Dinge kommen dazu:
- `approval = "manual"` auch für diesen Sink (§5.4), damit kein privater Chat allein deshalb im Team
  landet, weil das LLM ihn einem Team-Bereich zugeordnet hat.
- Der Name des Autors in jedem Dokument (über das `context`-Feld), nur für Sinks, die das per
  Konfiguration verlangen. Sonst schreibt Hindsight die Aussagen aller Nutzer einem namenlosen
  „User“ zu. Das eigene Hindsight bleibt bitgleich (§5.4).

Zurückziehen geht nicht: Sinks löschen nichts, was schon geliefert ist. Was einmal im Team-Hindsight
steht, bleibt dort, bis jemand es dort entfernt.

Offen für das eigene Gespräch zu Projekt 2: Muss der Autor einen neu gerechneten Vorschlag erneut
freigeben? Wie wird verhindert, dass ein abgelehnter Vorschlag wiederkommt?

Nahtstellen, die Projekt 1 offenhalten muss: Schreibmodi und Freigabe in der Konfiguration jedes
Sinks (§5.4, §5.5.5), die Schnittstelle der Freigabe-Warteschlange, die Forge-Registry, eine
Sprachangabe je Wiki und ein Seiten-Updater, der gegen eine beliebige Ausgangsseite rechnen kann.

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
  Quellen, Sprachmodell, Zeitplan). Ohne LLM entfallen Themen und Freigaben.
- Packaging: `pip install`, ein Container, PyInstaller.

Die Entwürfe liegen neben diesem Dokument unter `2026-11-10-v2-mockups/`.

Nahtstellen, die Projekt 1 offenhalten muss: Laufstatus und Zählwerte (Chats, Themen, offene
Freigaben, letzter Lauf) sind über das Laufprotokoll (§5.4) ohne die CLI-Ausgabe abfragbar. Für
„nächster Lauf“ muss die App den Zeitplan kennen; ob sie ihn selbst ausführt oder nur anzeigt, wird
in Projekt 3 entschieden.

## 8. Importwege

- Eigene Quellen wie in V1.
- **OpenWebUI ist ein naheliegender gemeinsamer Nenner**, wo mehrere Nutzer dieselbe Instanz verwenden. Idee: Die lokale Instanz holt die eigenen
  Chats mit dem persönlichen API-Schlüssel des Nutzers über die OpenWebUI-API, also Pull statt Push,
  als Normalizer mit Netzwerkseite. Zu prüfen ist, ob die Instanz persönliche API-Schlüssel erlaubt
  und welche Endpunkte die Chats liefern. Eine bereits laufende Planung für eine OpenWebUI-Anbindung
  ist einzubeziehen.
- Claude Code lokal wie in V1, claude.ai über das Konsolen-Snippet, ChatGPT über den Export.
- Microsoft Copilot: vermutlich über Microsoft Graph. Nur mit einem Tester mit Copilot, sonst später.

## 9. Entscheidungen aus dem Brainstorming, die beim Lesen zu prüfen sind

Diese Punkte hat Claude gesetzt, nicht der Nutzer:

- Anreicherung in der SSOT-Datei, Zustand des Wiki-Sinks in einer eigenen Datei.
- Bei Forks wird der Zweig mit dem jüngsten Blatt angereichert.
- `enrich_version` macht Anreicherungen veraltet, ein Modellwechsel nicht.
- Kein Embedding-Abgleich in der ersten Fassung.
- `_meta/topics.toml` statt `topics.yaml`.
- Paketnamen `spine/wiki/` und `spine/sink/wiki.py`; Zweignamen `v2/develop` und `v2/<thema>`.
- Der Inhalt des Hindsight-Renderings bleibt bitgleich zu V1.
- Ein Commit pro Lauf in die Wiki.
- Die Bereichsliste wird bereinigt statt neben den Tags geführt.
- Ist eine Anreicherung konfiguriert, wartet auch Hindsight auf sie; ein Sink bekommt einen Chat nur
  neu, wenn sich die Teile geändert haben, die er nutzt.
- Themen-ID ist der Pfad mit Bereich; automatische Zuordnung über ID, Alias und Pfad ohne Bereich.
  Unterthemen zählen für das Elternthema mit.
- Das Vokabular liefert genau eine Wiki über eine Tabelle in der SSOT-Datei.
- Ändert sich ein eingeflossener Chat, kommt ein älterer nachträglich dazu oder wird alles neu
  angereichert, wird die Seite automatisch neu erzeugt. „Nie automatisch ersetzen“ gilt nur für die
  Neuerzeugung als Prüfung.
- Der V2-Export trägt die Anreicherung mit.
- Laufprotokoll in der SSOT-Datei; der Zeitplan bleibt bis Projekt 3 extern.
- Freigabe-Warteschlange als gemeinsamer Speicher im Kern; Sprache je Wiki.

## 10. Risiken und offene Fragen

| Risiko | Einschätzung | Wie geprüft oder begrenzt |
|---|---|---|
| Themen pendeln sich nicht ein | hoch, größte Sorge | Tor nach M1; Overrides in `topics.toml` |
| JSON vom gehosteten LLM unzuverlässig | mittel | Spike zu Beginn von M1; Validierung und Wiederholen |
| Ein Fehler im „Aktuellen Stand“ verfestigt sich | mittel | Quellenlinks je Aussage; Neuerzeugung als Prüfung |
| Durchsicht wird zur Last | mittel | Automatisierung erst erhöhen, wenn Vorschläge sich bewähren; Bericht kurz halten |
| Seiten werden nicht genutzt | erst spät sichtbar | Nutzung über die Logs des knowledge-proxy zählen |
| OpenWebUI-Zugriff pro Nutzer | offen | vor Projekt 3 prüfen |
| Copilot nicht testbar | offen | nur mit Tester |

## 11. Dem Bauenden überlassen

- Das genaue Tabellenschema der Anreicherung und des Wiki-Zustands.
- Prompt-Formulierungen, Zahl der Wiederholungen, Schwelle fürs Aufteilen langer Chats.
- CLI-Namen (etwa `spine enrich`).
- Wie das Änderungsprotokoll der Anreicherung technisch aussieht, solange §5.1 gilt.
- Aufbau von `review.md` und der Index-Seiten.
