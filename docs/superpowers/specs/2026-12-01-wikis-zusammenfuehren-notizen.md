# Spine- und Thalamus-Wikis zusammenführen: Notizen, Stand 2026-12-01

**Status: Brainstorming, nichts entschieden, kein Ansatz gewählt.** Gleiches Dokument in beiden Repos (`thalamus`
und `spine`, je `docs/superpowers/specs/`). Hält den Stand des Gesprächs vom 2026-12-01 fest; die große offene
Frage (ist die Komplexität angemessen?) steht am Ende.

## Anlass

- Thalamus pflegt ein Agenten-Wiki und schlägt Ergänzungen für die Facts-Wiki vor (`facts_wiki_propose`, Pull
  Requests). Spine pflegt Wikis in einem sehr engen Format (Chat-Dateien, Themenseiten). Beide passen nicht so
  zusammen, wie es von Anfang an gedacht war; sie sind über mehrere Runden getrennt gewachsen.
- Die Skalierung von LLM-Wikis war bisher fraglich; Tests mit `spine_full` sprechen inzwischen dafür.
- Die Facts-Wiki leidet vor allem daran, dass niemand Zeit findet, überhaupt zu dokumentieren.
- Gewünscht: ein offeneres Format, Vorlagen, Bewertung und Korrekturen durch den Menschen; Spine soll Änderungen
  an der Facts-Wiki vorschlagen, Thalamus die Chat-Wikis korrigieren können.
- Bestehende Inhalte sind kein Hindernis: Spine-Wikis werden nach neuen Regeln neu erzeugt, die Facts-Wiki
  (rund 70 Seiten) wird bei Bedarf umformatiert.
- Zwei Leser: Agenten (über Thalamus) und Menschen (über GitLab, GitHub, Forgejo).

## Andere Projekte (Recherche 2026-12-01)

Kein Framework übernehmen; keins kann mehrere Schreiber oder Vorschläge an ein anderes Wiki. Ideen übernehmen:

- **obsidian-llm-wiki-local** (MIT, Python, Wartungsmodus, Nachfolger Synto): Handänderungen an generierten Seiten
  werden erkannt und übersprungen; Ablehnen mit Begründung fließt in den nächsten Prompt, nach 5 Ablehnungen wird
  das Thema gesperrt; Entwürfe vor Veröffentlichung.
- **llm-wiki-compiler** (MIT, TypeScript, SDK): Prüfregel hält riskante Seiten zurück (Konfidenz, Widerspruch,
  Quellen), Freigabe gilt genau für den geprüften Text; Profile mit Seitentypen und Lebenszyklus.
- **Open Knowledge Format (OKF)** (Google Cloud, Apache-2.0, v0.3, sehr jung): Markdown + YAML-Frontmatter, Pflicht
  nur `type`; `title`, `description`, `tags`, `sources` (Liste, Fußnoten `[^id]`), `generated {by, at}`,
  `verified [{by, at}]` mit `human:<id>`, `status` (`draft|stable|deprecated`), `stale_after`; reserviert
  `index.md` und `log.md`. Ausrichten, aber keine strikte Konformität versprechen. GitLab zeigt `README.md`, nicht
  `index.md`: `README.md` bleibt Einstieg.

## Was schon da ist

- Beide Wikis schreiben Fakten gleich: `- [x] **Schlüssel**: Wert`; Thalamus liest sie als `meta.facts`.
- Spines harte Fakten tragen `status` (`confirmed`/`discussed`; Assistent oder leerer `scope` → `discussed`),
  `scope` und `origin`; `recalled` (aus der Facts-Wiki selbst) wird verworfen, also kein Kreislauf.
- Haken in Chat-Dateien bleiben beim Neuschreiben erhalten.
- Spine: Forge-Anbindung mit Pull Requests (`pr_only`, Fallback), Freigabe-Seite in der App, Beförderung von Themen
  zu Seiten, Neuschreiben der Seiten mit alter Fassung als Vorlage, Aufteilen langer Seiten, stabile Links.
- Thalamus: `propose` (Pull Request) und `write` (direkt, nur für ungeprüfte Wikis), Validator mit
  `wiki-schema.toml`, `status: draft` → `unverified`; `managed_by = "spine"` sperrt Schreiben in Spine-Wikis.
- Heute zählen in Spine Korrekturen nur in Chat-Dateien und `_meta/topics.toml`; Änderungen direkt an einer
  Themenseite überschreibt der nächste Lauf.

## Was gesagt wurde (Leitlinien)

- **Standards bevorzugt:** Markdown, YAML, Jinja vertraut; JSON und TOML weniger für Inhalte.
- **Fakten sind heilig.** Ziel ist nicht der Merge-Request, sondern: ein missverstandener Chat ändert keine echten
  Daten (Beispiel: ein Chat schlug Portänderungen vor, die nie umgesetzt wurden).
- **Bestätigung im Chat zählt nicht** (Missverständnisse).
- **Bestätigung in der Spine-App**: eine Seite „Unbestätigte Fakten“ mit Ja/Nein, Vorher/Nachher (betroffene Zeile
  ±5 Zeilen, bei neuen Seiten die ganze Seite). Unabhängig von der Forge; in Spine gehen Nutzer ohnehin.
  Checkboxen in der Beschreibung eines Merge-Requests sind eine nette Option, nicht der Hauptweg.
- **Fakten und Haken bleiben in den Chat-Dateien** (Charme einer Dokumentation).
- **Neue Facts-Seiten** ebenfalls in der App vorschlagen und bestätigen, wenn das Thema einem bestehenden Bereich
  nahe ist oder häufig vorkommt (wie die Beförderung von Spine-Themen).
- **Mensch und KI in getrennten Dateien**, daraus wird eine Seite. Der Mensch hat Vorrang; wo Chats seinem Text
  widersprechen, gibt es Hinweise. Möglicher Weg: KI erzeugt eine Seite, Mensch kopiert und passt an, ab dann ist
  es die Mensch-Seite; neue Chats ändern weiter die KI-Seite, beides wird abgeglichen. Die KI schreibt am Ende alle
  sichtbaren Seiten.
- **Das Neuschreiben muss nicht bleiben**, hat aber Vorteile (stabile Links, Aufteilen, alte Fassung als Vorlage).
  Aufteilen wird mit Mensch-Seiten kompliziert.
- **Korrekturen über Thalamus sind conversational, also KI-Text**, nicht Mensch-Text.
- **Agenten-Wikis** wird es vielleicht auch geben: Nutzer geben allerlei in die KI und sagen „pack es mir in ein
  Wiki“.

## Zielbild (Vorschläge aus dem Gespräch, nicht entschieden)

**Eine Decke:** alle Wikis nutzen denselben Mechanismus; pro Wiki nur eine Regel, wie viel die KI direkt ändern
darf (Agenten- und Spine-Wikis: alles; Facts-Wiki: nur nach Ja des Menschen).

**Seitenmodell:** KI-Seite (Spine) + Mensch-Seite (nie von einem LLM geschrieben) → Endseite, die Spine bei jedem
Lauf erzeugt. Ohne Mensch-Seite ist die Endseite die KI-Seite, als ungeprüft markiert; mit Mensch-Seite deren Text
plus „Abweichungen aus Chats“ mit Fußnoten. Der Abgleich ist ein LLM-Aufruf, der nur Abweichungen listet, keinen
Text umschreibt, und nur läuft, wenn sich eine Seite geändert hat. Oben ein Link „Bearbeiten: …“ zur Mensch-Seite,
damit niemand die Endseite im Web-Editor ändert. Aufteilen: die Mensch-Seite bleibt ganz, bis der Mensch sie teilt;
Abweichungen der Unterseiten gehen an sie (Idee, offen).

**Weg eines Fakts:**

1. Chat → Anreicherung → harte Fakten (gibt es).
2. Abgleich mit der Facts-Wiki: steht so drin / weicht ab / neu in vorhandenem Bereich / kein Bereich (neu).
3. App-Seite „Unbestätigte Fakten“, nur mit Fakten, die die Facts-Wiki ändern würden (neu).
4. Ja → Haken in der Chat-Datei; Spine schreibt die eine Zeile in die Facts-Seite, `verified: human:…`; kein
   Merge-Request. Neue Seite → als Vorschlag in der App (oder Merge-Request).
5. Nein → gemerkt, kommt nicht wieder.

Spine schreibt so nie freien LLM-Text in die Facts-Wiki, nur einzelne bestätigte Fakt-Zeilen.

**Korrekturen über Thalamus:** der Agent legt eine kurze, datierte Korrekturnotiz im Home-Wiki ab; Spine behandelt
sie wie ein weiteres Gespräch (Fakten extrahieren, in die KI-Seite einarbeiten, spätere Chats dürfen sie überholen).
Keine dritte Datei pro Seite. Die Sperre `managed_by` müsste für diesen Weg gelockert werden.

**Agenten-Wikis:** ein Spine-Wiki, dessen Quelle Notizen und Dokumente statt Chats sind; derselbe Mechanismus wie
die Korrekturnotizen.

## Features, Reihenfolge, grobe Komplexität

| Prio | Feature | Apps | Grob |
|---|---|---|---|
| 1 | Gemeinsames Seitenformat (OKF-nah: `type`, `status`, `sources` als Liste, `generated`, `verified`; `README.md` als Einstieg; Fakten-Syntax bleibt; Facts-Wiki umformatieren; Thalamus-Vertrauen pro Seite/Fakt) | beide | M |
| 2 | Abgleich Spine-Fakten ↔ Facts-Wiki | Spine | M–L |
| 2 | App-Seite „Unbestätigte Fakten“ (Ja/Nein, Vorher/Nachher, Haken, Zeile schreiben, Ablehnungen merken) | Spine | M |
| 3 | Korrekturnotizen als Gesprächseingabe | beide | S–M |
| 4 | Mensch-Seite + KI-Seite → Endseite mit Abweichungen, Übernehmen per Kopie, Bearbeiten-Link | Spine | L |
| 5 | Neue Facts-Seiten in der App vorschlagen | Spine | M |
| 5 | Agenten-Wikis (Notizen und Dokumente als Quelle) | Spine, Thalamus | M–L |
| 6 | Weitere Seitentypen und Vorlagen | Spine | L |
| 6 | Checkboxen im Merge-Request als zweiter Bestätigungsweg | Spine | S–M |

Fakten vor Mensch-Seiten: der Fakten-Weg trifft das größte Problem (keine Zeit zum Dokumentieren) und braucht
Prio 4 nicht, weil die Facts-Wiki schon eine reine Mensch-Wiki ist.

## Entschieden

- **Vorgehen: bauen und dann beurteilen.** Die Komplexität wird am gebauten Stand beurteilt, nicht vorab geschätzt.
  Zuerst die kleinste Scheibe (wenige Formatfelder, Fakten-Abgleich, App-Seite „Unbestätigte Fakten“), nicht alles.
- **Ein Branch je Repo, kein Experiment-Schalter.** (Ein Schalter war kurz entschieden und wurde verworfen: die
  Features greifen tief in Bestehendes, ein Schalter erzwänge Parallelstrukturen, z. B. zwei Formate.) Gleicher
  Branch-Name in spine und thalamus, beide werden zusammen installiert. `develop` bekommt bis zum Prüfpunkt nur
  Notfall-Fixes, die sofort in den Branch gemergt werden.
- **Sauber einbauen:** bestehende Strukturen werden, wo nötig, sauber ersetzt; keine Kompatibilitätsschichten, kein
  Nebeneinander von altem und neuem Format. Spine-Wikis werden neu erzeugt.
- **Prüfpunkt nach der ersten Scheibe:** Diff gegen `develop` und Erfahrung im Alltag; dann mergen, weiterbauen oder
  verwerfen.
- Die Facts-Wiki liegt außerhalb des Branches (echte Daten): im Design festlegen, ob die Testphase mit einer Kopie
  arbeitet und ob ein `develop`-Thalamus das neue Format lesen kann.
- Nächster Schritt: Ansätze für die erste Scheibe vorlegen (z. B. wie der Abgleich die Facts-Seite findet, wo
  Bestätigungen liegen), dann ein kurzes Design zur Freigabe.

## Offen

- **Die große Frage:** ist die Komplexität dem Ziel angemessen und wartbar, oder entsteht eine eierlegende
  Vollmilchsau? (siehe unten)
- Agenten-Wikis: wie sieht ein Fall bei anderen Nutzern konkret aus, was geben sie hinein, was wollen sie herausbekommen?
- Mehrere Nutzer: bestätigen andere Nutzer in ihrer eigenen Spine-App?
- Abgleich Fakt ↔ Facts-Seite: wie gut trifft ein LLM Seite und Schlüssel?
- Mensch-Seiten und das Aufteilen langer Seiten.
- Forgejo: sind Checkboxen in Pull-Request-Beschreibungen anklickbar? (nicht geprüft)

## Notiz zum finalen Ziel (2026-12-02)

Fakten nicht als eigene Art von Wiki (heute ein eigener Sink, `provider = "facts"`), sondern als Haken oder Option
an jeder Wiki: „nimmt Fakten an“. Die Fakten aus den Chats laufen dann in alle gewählten Wikis, ähnlich wie die
freizugebenden Chats (`approval = "manual"`) eine Option jedes Sinks sind.

Erste Einschätzung: denkbar und passt zu „eine Decke, eine Regel pro Wiki“. Heute hängt am Facts-Sink nur wenig
Eigenes: der Eingangskorb (pro Sink), Routing und Seiten-Edits, die App-Seite. Offene Punkte dafür:

- Der Korb ist schon pro Sink geschlüsselt; mehrere Ziele hieße: ein Korb pro Wiki, oder ein Korb mit „entschieden pro
  Wiki“. Ein Nein in Wiki A darf den Fakt für Wiki B nicht sperren.
- Eine Spine-Wiki schreibt Spine heute ganz neu (Chat- und Themenseiten); dort Fakten per Edit einzupflegen, stößt sich
  mit dem Neuschreiben. Vermutlich nur für Wikis, die Menschen pflegen (Facts-Wiki, später Agenten-Wikis?).
- Pro Wiki ein eigener Routing-Lauf kostet LLM-Aufrufe mal Anzahl Wikis.
- Die App-Seite gruppiert dann nach Wiki statt nach Sink (heute: eine Karte pro Facts-Sink, also fast schon so).

**Nachtrag (2026-12-02): vorerst nicht nötig.** Es geht nicht um die Option an sich, sondern um möglichst wenige
Sonderfälle; zwei bis drei klare Sonderfälle sind besser als eine Option, die alles abdecken muss. Die Spine-Wikis
bekommen ihre Updates ohnehin aus den Chats. Es kann aber mehrere Fakten-Wikis geben (zum Beispiel Arbeit, Freizeit,
„alles“), getrennt nach Tags. Das deckt der jetzige Aufbau ab: der Facts-Sink ist ein Sink wie jeder andere, mit
`tags` und `include_untagged`; mehrere `[sinks.*]` mit `provider = "facts"` und je eigener `wiki` geben mehrere
Fakten-Wikis. Korb und Entscheidungen sind pro Sink getrennt (ein Nein in der einen sperrt den Fakt nicht für die
andere), die App zeigt eine Karte pro Facts-Sink, die CLI nimmt `--sink NAME`. Also zwei Sink-Arten (Spine-Wiki,
Facts-Wiki), von jeder beliebig viele. Offen: ein Fakt mit beiden Tags kostet zwei Zuordnungen (je Sink eine);
mehrere Facts-Sinks nebeneinander sind noch nicht ausprobiert (die Tests decken einen ab).

## Erste Einschätzung zur großen Frage (zum Weiterdenken)

**Dafür, dass es angemessen ist:** Die meisten Teile setzen auf Vorhandenes auf: harte Fakten mit
`status`/`scope`/`origin`, erhaltene Haken, Freigabe-Seite, Themenbeförderung, Forge-Code, Thalamus' Fakten-Parser
und Validator. Eine Decke mit einer Regel pro Wiki ist wartbarer als Sonderwege pro Wiki.

**Wo die Vollmilchsau droht:**

- Prio 4 (drei Dateien, Abgleich-LLM pro Seite, Zusammenspiel mit dem Aufteilen, „wo bearbeite ich?“) ist der
  größte und unsicherste Teil.
- Prio 2 (Fakt auf Seite und Schlüssel abbilden) ist das größte technische Risiko.
- Prio 1 kann ausufern, wenn OKF vollständig nachgebaut wird; reicht eine Handvoll Felder?
- Agenten-Wikis und weitere Seitentypen ohne konkreten Fall sind Wünsche, keine Anforderungen.

**Mögliche Schnitte:** zuerst die kleinste Scheibe mit Nutzen bauen (wenige Formatfelder + Fakten-Abgleich +
App-Seite) und ein paar Wochen sehen, ob wirklich bestätigt wird. Prio 4 erst, wenn die Abweichungen ohne
Mensch-Seite fehlen. Agenten-Wikis zunächst über das vorhandene `agent_wiki` mit direktem Schreiben statt einer
neuen Spine-Quelle.
