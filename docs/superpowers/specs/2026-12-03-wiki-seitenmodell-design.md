# Ein Seitenmodell für alle Wikis: Design, Stand 2026-12-03

**Status: freigegeben (2026-12-03).** Gleiches Dokument in `spine` und `thalamus` (je `docs/superpowers/specs/`, Branch
`feature/fakten-abgleich`). Folgt auf die Übergabe `2026-12-03-wiki-seitenmodell-uebergabe.md`, die Notizen
`2026-12-01-wikis-zusammenfuehren-notizen.md`, die Spec `2026-12-01-fakten-abgleich-design.md` (gilt wie gebaut) und
den Entwurf `2026-12-03-fakten-ohne-seite-entwurf.md` (dessen „neue Seiten“ entfallen, siehe §6). Das Modell stammt aus
den Notizen des Users vom 2026-12-02/03 und dem Gespräch danach.

## Absicht

Spine pflegt heute zwei Arten von Wikis, die getrennt gewachsen sind: Spine-Wikis (rein automatisch aus Chats, ein
Mensch ist nicht vorgesehen) und die Facts-Wiki (rein vom Menschen, Spine schlägt seit dem Fakten-Abgleich nur
Änderungen vor). Beides reicht nicht:

- **Spine-Wikis nehmen alles auf**, auch Irrsinn, Überholtes und den Müll eines Mitschreibers. Die Erfahrung aus
  der Praxis: Am Ende muss doch eine Person den Text korrigieren. Bearbeitet sie aber die generierte Seite, überschreibt
  sie der nächste Lauf, und das Neuschreiben will man behalten: Es bringt die Updates und hält die Wiki stabil (Links,
  Aufteilen in Unterthemen).
- **Die Facts-Wiki** leidet daran, dass niemand Zeit zum Dokumentieren findet; Spine schlägt dort Updates vor.
- **Merge-Requests** als Prüfebene sind umständlich, in der Umsetzung wie in der Pflege einer Wiki.

Das Ziel ist **ein Wiki-Typ mit einem Seitenmodell**: Jede Seite sagt im Kopf, wer sie geschrieben hat. Daraus folgt,
wer sie ändern darf und wie sehr man ihr traut. Was eine Wiki ist (Facts-Wiki, Spine-Wiki, gemischt), ergibt sich
nur daraus, welche Seiten in ihr liegen.

## Das Modell

### Vier Arten von Seiten, erkannt am Autor

| Seite | `author` im Kopf | Wer schreibt | Spine darf | Rang bei Widerspruch | Thalamus-Vertrauen |
|---|---|---|---|---|---|
| Mensch-Seite | ein Name (`tcgoellnitz`) | ein Mensch | nur vorschlagen (Ja/Nein in der App) | 1 | curated |
| Chat-Datei | `spine:<name>` (`spine:tcgoellnitz`) | Spine, aus einem Chat dieses Menschen | direkt schreiben | 2 | conversational |
| Agenten-Seite | `agent:<client>` (`agent:claude`) | ein Agent über Thalamus | nichts | 3 | unverified |
| Themenseite | `spine` | Spine, aus allen Quellen eines Themas | direkt schreiben | – | conversational |

- **Mensch-Seite:** freier Pfad, freie Form, schlanker Kopf (§1). Spine ändert sie nur über einen Vorschlag, den der
  Maintainer bestätigt (der Weg des Fakten-Abgleichs).
- **Chat-Datei:** die heutige Zusammenfassung je Chat, rein automatisch, unter `chats/<jahr>/`. Chat-Zusammenfassungen
  kommen nur aus Chats.
- **Agenten-Seite:** schreibt ein Agent über Thalamus direkt, ohne Prüfung. Löst die Korrekturnotizen (Prio 3), das
  eigene Agenten-Wiki und `<wiki>_propose` ab.
- **Themenseite:** generiert; fasst alle Quellen eines Themas zusammen (Mensch-Seiten, Chat-Dateien, Agenten-Seiten)
  und verlinkt sie (§4). Dazu erzeugt Spine `INDEX.md` und `README.md` (§5).

Ein `type` im Kopf gibt es nicht mehr: der Autor sagt, was eine Seite ist.

### Wiki-Arten sind nur Inhalt

- **Facts-Wiki:** Mensch-Seiten + Themenseiten (eine Art Inhaltsverzeichnis). Nimmt Fakten an, keine Chats.
- **Spine-Wiki (alt):** Chat-Dateien + Themenseiten. Nimmt Chats an.
- **Misch-Wiki:** beides.
- Agenten-Seiten in jeder Wiki, die sie erlaubt.

Es gibt eine Sink-Art für Wikis; `provider = "facts"` entfällt (§6).

### Wer was darf

- **Der Kopf entscheidet, nicht der Ordner.** Spine schreibt, verschiebt und löscht nur Dateien mit `author: spine`
  oder `author: spine:…`. Thalamus lässt Agenten nur Seiten mit `author: agent:…` ändern, löschen oder neu anlegen.
- **Adoptieren:** Ein Mensch macht jede Seite von Spine zu seiner, indem er sich als `author` einträgt, nach einer
  Korrektur oder ohne. Ab dann ist sie eine Mensch-Seite wie jede andere, ohne Sonderregeln, und Spine fasst sie nicht
  mehr an. Gedacht ist das für Themenseiten; Chat-Dateien fasst man besser nicht an, adoptiert sie aber jemand, ist sie
  adoptiert. Spine schlägt keine neuen Mensch-Seiten vor; die Themenseiten sind das Angebot, adoptiert wird nach Bedarf
  (§7).

### Pfade

**Feste Ordner gibt es nur zwei: `chats/<jahr>/` und den `_`-Bereich** (User). Alle anderen Seiten, auch Spines
Themenseiten, liegen in Ordnern, wie es zur Wiki passt; die Struktur wird nach Bedarf angepasst, nicht täglich. Tags
stehen nur im Kopf und schreiben sich nie in Pfade: Ein umbenannter Tag verschiebt keine Datei.

```text
README.md, INDEX.md, SCHEMA.md, wiki-schema.toml     Spine, fester Ort
chats/2026/claude-chat-3217cd67.md                   Chat-Datei, fester Ort
_meta/  _templates/  _facts/                         Interna (§2, §6), fester Ort
homelab/
  ports.md                         Mensch-Seite
  homelab-1a2b3c.md                Themenseite „homelab“ (von Spine dort angelegt)
  backup-mac-7f3a9c.md             Themenseite „homelab/backup-mac“
garden/backup-4d5e6f.md            Themenseite „garden/backup“ (gleicher Name, anderes Kürzel)
```

- **Spine erkennt seine Seiten am Kopf** (`author: spine` und Themen-Id), nicht am Pfad, und merkt sich in `_meta/`
  den Pfad je Thema.
- **Anlegen:** Eine neue Themenseite legt Spine einmal ab: neben ihre Elternseite; ein Thema ohne Eltern in einen Ordner
  nach dem ersten Segment seines Themenpfads (nur beim Anlegen). Der Name ist der Name des Themas beim Anlegen plus ein
  **Kürzel**, das **immer** anhängt (User): sechs zufällige Zeichen, gespeichert in `_meta/`. Es trennt gleichnamige
  Themen, schließt Kollisionen mit Mensch-Seiten aus, zeigt in Git auf einen Blick, was von der KI stammt, und macht
  Adoptieren ohne Verschieben möglich.
- **Danach verschiebt Spine nie.** Name und Ort bleiben, auch über `spine wiki rewrite`, das Umbenennen eines Themas
  und den Wechsel eines Tags. Ein Mensch darf jede Seite verschieben (in Forgejo: Dateiname beim Bearbeiten ändern);
  Spine findet sie beim nächsten Lauf am Kopf und schreibt sie dort weiter.
- **Links:** Spine rendert seine Seiten bei jedem Lauf aus ihren Daten (ohne LLM; das LLM läuft nur bei neuen
  Informationen) und schreibt eine Datei nur, wenn sich ihr Text ändert. So stimmen Spines Links auf Themenseiten, in
  `INDEX.md` und `README.md` nach einem Verschieben ab dem nächsten Lauf; nur die Seiten mit geänderten Links bekommen
  einen Commit. Chat-Dateien verlinken keine Themenseiten. Links von Mensch- und Agenten-Seiten prüft die Instanz des
  Maintainers bei jedem Lauf, der Seiten baut, und listet kaputte in `_meta/review.md` (reparieren darf sie fremde
  Seiten nicht). Eine eigene Linkprüfung in Thalamus gibt es dafür nicht.
- **Kopien:** Kopiert jemand eine Themenseite, ohne `author` zu ändern, gibt es zwei Spine-Dateien mit derselben
  Themen-Id. Spine schreibt und löscht nur die Datei unter dem gemerkten Pfad; eine zweite fasst es nicht an und meldet
  sie in `review.md` („Kopie? Als Autor eintragen.“). Nur so geht keine Arbeit verloren.
- **Konflikte beim Mergen:** Heute nimmt Spine bei einem Konflikt in seinen erzeugten Dateien seine Seite, erkannt am
  Pfad (`pages/…`). Neu erkennt es sie am Kopf (`author: spine`, Datei unter gemerktem Pfad). Verschiebt ein Mensch
  eine Seite, während Spine sie neu schreibt, und Git erkennt das Umbenennen nicht, legt Spine sie unter dem alten Pfad
  neu an; die Regel zu Kopien fängt die doppelte Datei ab. Selten, und nichts geht verloren.
- **Adoptieren:** Wird eine Themenseite adoptiert, legt Spine die Themenseite des Themas neu an (neben der adoptierten,
  neues Kürzel). Alte Links landen auf der adoptierten Fassung.
- **Chat-Dateien** bleiben unter `chats/<jahr>/` wie heute, ohne Unterordner je Nutzer (den Nutzer nennt `author`).
- **Alles neu bauen:** Der Maintainer kann in der App alle Themenseiten einmal neu bauen lassen (heute
  `spine wiki regen --all`), etwa nach einem Umbau der Tags oder einer Änderung des Prompts. Für das Verschieben von
  Dateien braucht es das nicht.

## Entschieden

- Ein Wiki-Typ; jede Seite hat genau eine Zeile `author`: ein Name, `spine:<name>`, `spine`, `agent:<client>`. Trenner
  ist der Doppelpunkt (ein Punkt kann Teil eines Namens sein); kein Name enthält einen Doppelpunkt.
- Mensch-Seiten bekommen nur Vorschläge; Kopf nicht zu voll. Kein `type`.
- Adoptieren durch Eintragen als `author`; eine adoptierte Seite ist eine Mensch-Seite ohne Sonderregeln, auch eine
  adoptierte Chat-Datei. Spine schlägt keine neuen Mensch-Seiten vor.
- Gruppiert wird über Tags; Mensch- und Agenten-Seiten stehen auf dem Thema ihres Tags, Spine verteilt sie nie auf
  Unterthemen (zum Ausprobieren). Eine zu große Themenseite teilt Spine wie heute in Unterthemen auf.
- Alle Quellen gehen in eine Themenseite und in `INDEX.md`/`README.md`. Gibt es zu einem Thema nur Mensch-Seiten, ist
  die Themenseite eine Linkliste ohne LLM. Gibt es mehrere Quellen, zeigt sie die Widersprüche.
- Änderungen an Mensch-Seiten (auch durch Ja) sammeln sich bis zum nächsten Lauf; dann wird jede betroffene
  Themenseite einmal fortgeschrieben, nicht neu gebaut.
- Rang bei Widerspruch: Mensch > Chat > Agent; der Rang entscheidet, was als Stand gilt, Widersprüche werden trotzdem
  angezeigt.
- Seitentypen (`fact`, `recipe`, `plant`) entfallen; Vorlagen bleiben in `_templates/`, eine Mensch-Seite nennt ihre
  in `template` und wird dagegen geprüft; das Alter steht als `stale_after` im Kopf.
- Feste Ordner nur für `chats/<jahr>/` und `_`; alle anderen Seiten, auch Themenseiten, liegen in Ordnern nach
  Bedarf der Wiki. Tags stehen nur im Kopf, nie im Pfad. Themenseiten tragen immer ein Kürzel im Namen. Der
  Maintainer kann alle Themenseiten einmal neu bauen lassen.
- Ein Maintainer je Wiki: wer sie anlegt, bis es umgestellt wird. Er wählt, was hineinkommt (Chats, Fakten), seine
  Instanz baut die Themenseiten, er entscheidet über Vorschläge. Nutzer reichen Chats und Fakten ein; geteilte
  Chat-Zusammenfassungen landen direkt in der Wiki, Fakten im `_`-Bereich, eine Datei je Nutzer.
- Fakten folgen ihrem Chat und tragen dessen Tags; ein Weg für Fakten, auch im Einzelbetrieb: eine Datei je Nutzer
  mit seinen aktuell geteilten Fakten; wird ein Chat gelöscht, gehen seine Fakten mit. Beim Maintainer ein Eintrag je
  Schlüssel, der neueste Wert gewinnt, egal von welchem Nutzer.
- Einstellungen der Wiki stehen im Repo; beim Anlegen in der App eingegeben, aus dem Repo geladen, wenn es sie schon
  gibt; danach änderbar durch den Maintainer.
- Agenten dürfen nur Agenten-Seiten bearbeiten; ob überhaupt, ist eine Einstellung im Repo.
- Aus früheren Gesprächen weiter gültig: Fakten sind heilig (nichts ändert eine Mensch-Seite ohne Ja in der App, eine
  Bestätigung im Chat zählt nicht); KISS; sauber einbauen ohne Kompatibilitätsschichten; Verbesserungen in die Vorgaben
  für alle; zwei Leser (Agenten über Thalamus, Menschen in Forgejo/GitLab).

## Ziele

- Ein Mensch kann jedes Thema einer Spine-Wiki korrigieren, ohne dass der nächste Lauf es überschreibt, und ohne dass
  Neuschreiben, Links und Aufteilen aufhören.
- Widersprüche zwischen Mensch, Chats und Agenten sind auf der Themenseite sichtbar.
- Thalamus vertraut jeder Seite nach ihrem Autor; Agenten können nur Agenten-Seiten schreiben.
- Facts-Wiki und Spine-Wikis laufen über denselben Code; der eigene Facts-Sink entfällt.
- Team-Wikis: Fakten mehrerer Nutzer laufen beim Maintainer zusammen, der sie bestätigt.

## Nicht-Ziele

- Vorschläge für neue Mensch-Seiten (Prio 5 in der bisherigen Form).
- Weitere Vorlagen oder Prüfungen über die heutigen hinaus (Prio 6).
- Checkboxen im Merge-Request.
- Rechte jenseits von Git: Wer Push-Recht hat, kann jede Datei ändern, auch die Einstellungen. Die App und Thalamus
  halten sich an die Regeln, erzwingen sie aber nicht gegen Git.
- Filter A aus dem Entwurf „Fakten ohne Seite“ (Arten, die nie in den Korb gehen): eigenes kleines Thema.

## Anti-Ziele

- Spine schreibt eine Datei, die nicht Spine gehört, oder ändert eine Mensch-Seite ohne Ja.
- Die Themenseite gibt Text einer Mensch-Seite umformuliert als geprüft aus oder versteckt einen Widerspruch.
- Alter und neuer Weg leben nebeneinander (Facts-Sink neben Wiki-Sink, `maintain_pages` neben Maintainer,
  Pull-Request-Weg neben Vorschlägen, `pages/` neben den neuen Pfaden).
- Eine Liste von Vorschlägen, die so lang wird, dass niemand sie pflegt.

## Ansätze (betrachtet)

Für „gemischt“ (Mensch und KI an einem Thema, der Mensch hat Vorrang):

1. **Mensch-Notiz als Quelle mit Vorrang:** eine Notiz unter `notes/`; Spine gibt sie beim Neuschreiben als Quelle
   mit, Widersprüche kommen unter „Abweichungen“. Die Seite bleibt ganz generiert (Links, Aufteilen laufen weiter),
   keine Bestätigungen nötig. Schwäche: den Wortlaut garantiert nur der Prompt.
2. **Zwei Fassungen, eine Endseite:** die Mensch-Fassung wörtlich oben, darunter die KI. Wortlaut garantiert, aber
   zwei Strukturen auf einer Seite, Aufteilen schwierig, eigener Abgleich (die alte Prio 4, groß).
3. **Besitzerwechsel:** die Seite gehört ab einem Zeitpunkt dem Menschen, Spine schlägt nur noch vor. Derselbe
   Mechanismus wie die Facts-Wiki, aber „wer entscheidet?“ bei vielen freien Text-Vorschlägen, und Updates und
   Aufteilen enden.

Dazu die Frage, wo Mensch-Text liegt: nur in einer Mensch-Wiki (der Facts-Wiki) oder auch in der Spine-Wiki.

**Gewählt: das Modell des Users**, das 1 verallgemeinert und die Wiki-Arten aufhebt: Mensch-Seiten sind Quellen mit
Vorrang wie in 1, liegen in jeder Wiki, die sie annimmt, und tragen ihren Besitz im Kopf statt im Ordner; dieselben
Seiten bekommen Vorschläge wie in der Facts-Wiki (aus 3, aber nur für Fakten an Mensch-Seiten). Agenten-Seiten kommen
als dritte Quelle mit niedrigstem Rang dazu. Das ersetzt den Facts-Sink, `notes/`, `maintain_pages`,
Korrekturnotizen und die Pull-Request-Wege, statt neben ihnen zu stehen.

Für die Pfade der Themenseiten (betrachtet): fester Ordner `pages/<tag>/…` wie heute (Kollisionen ausgeschlossen,
aber Tags im Pfad, Adoptieren verlangt Verschieben), Namenskonvention `author_thema.md` (vom User verworfen), flach
in `topics/` (keine Tags im Pfad, aber keine Ordnung nach Bedarf), **freie Ordner, Spine erkennt seine Seiten am Kopf
(gewählt)**; dazu ein Kürzel immer statt nur bei Kollision (sonst hinge der Name von der Geschichte ab).

## Entwurf

### 1. Seitenkopf

Front Matter in YAML; Spine schreibt wie heute eine `key: <JSON>`-Zeile je Schlüssel.

- `author`: Pflicht, genau eine Zeile.
  - Mensch: sein Name. Spine nimmt für den eigenen Nutzer den `author` aus `spine.toml` (bei dir schon `tcgoellnitz`);
    `author` in `spine.toml` wird Pflicht für jede Wiki (die App fragt beim Einrichten; `confirm` verlangt ihn heute
    schon) und darf keinen Doppelpunkt enthalten. Derselbe Name steht in `maintainer` und im Dateinamen
    `_facts/<name>.json`.
  - Chat-Datei: `spine:<name>`, der Name des Menschen, dessen Chat es ist (heute steht der in `author`; `with_author`
    am Wiki-Sink entfällt, die Zeile steht immer). Kopien in anderen Wikis tragen dieselbe Zeile.
  - Themenseite: `spine`.
  - Agenten-Seite: `agent:<client>`, der Name des Thalamus-Clients.
  - Ohne `author` gilt eine Seite als Mensch-Seite eines unbekannten Menschen: Spine fasst sie nicht an, Thalamus
    vertraut ihr wie der Wiki als Ganzes, Spine meldet sie in `_meta/review.md`. So wird ein vergessener Kopf nie
    überschrieben.
- Mensch-Seiten: `author`, `updated` (letzte echte Prüfung), `tags`; optional `template`, `stale_after`,
  `status: draft`, `description`.
- Agenten-Seiten: `author`, `updated`, `tags`; optional `description`.
- Chat-Dateien und Themenseiten: ihre heutigen Schlüssel ohne `type`. Die `tags` einer Themenseite sind ihr ganzer
  Themenpfad (`homelab/backup-mac`); eine adoptierte Themenseite landet so von selbst auf ihrem Thema (§3).
- `stale_after` (aus OKF): Tage oder `never`; ohne gilt das Alter der Wiki (heute 365 Tage). Thalamus sagt den
  Agenten, dass eine Seite veraltet sein kann, nach `updated` + `stale_after`.

### 2. Einstellungen, Schema, Vorlagen

Eine Datei `_meta/wiki.toml` in jeder Wiki (`_` heißt: Interna, gepflegt über App und Thalamus):

```toml
maintainer = "tcgoellnitz"        # wessen Instanz Themenseiten baut und wer Vorschläge entscheidet
accepts    = ["chats", "facts"]   # was Nutzer einreichen
pages      = true                 # Themenseiten, INDEX.md, README.md bauen
agents     = true                 # Agenten dürfen Agenten-Seiten schreiben
```

- **Maintainer:** immer einer; beim Anlegen der, der anlegt, bis er es umstellt. Ohne Maintainer bauten mehrere
  Instanzen dieselben Seiten (die Konfliktschleife, die heute `maintain_pages` verhindert). Im Einzelbetrieb ist der
  Nutzer Maintainer, ohne dass er etwas merkt.
- **`pages = false`:** Eine Wiki nur mit Chat-Dateien bleibt möglich, wie heute die Home-Wiki mit
  `maintain_pages = false`, aus der die anderen Wikis ihre Chat-Dateien kopieren. Sie kostet keine Seiten-Aufrufe;
  Spine schreibt dort Chat-Dateien und Jahres-READMEs wie heute.
- **Anlegen und Ändern:** Beim Anlegen einer Wiki in der App gibt der Nutzer die Werte ein; gibt es die Datei im Repo
  schon, gelten die Werte von dort und die Eingaben werden ignoriert. Danach ändert sie nur der Maintainer in der App.
  Spine schreibt die Datei (Commit wie jede Wiki-Änderung).
- **`spine.toml`** behält die Verbindung (`[wikis.*]`, `[sinks.*]` mit `repo`, Tags, `approval`, Prompts, Sprache);
  `maintain_pages`, `provider = "facts"` und `with_author` am Wiki-Sink entfallen.
- **Wikis ohne Spine-Sink** (etwa das heutige `agent_wiki`) bleiben erlaubt: Thalamus liest sie und vertraut je Seite,
  es gibt keine Themenseiten. Ihre `_meta/wiki.toml` legt die Umstellung an (§9) oder die App beim Einrichten. Ohne die
  Datei dürfen Agenten nicht schreiben.
- **`SCHEMA.md` und `wiki-schema.toml` gehören Spine** in jeder Wiki mit Spine-Sink und werden bei jedem Lauf
  geschrieben. `wiki-schema.toml` beschreibt den Seitenkopf (§1) und die Arten nach `author`; Seitentypen mit Ordnern,
  Pflichtabschnitten und eigenem Alter entfallen; `managed_by` entfällt (Thalamus liest `agents` aus `_meta/wiki.toml`).
- **Vorlagen:** liegen in `_templates/<name>.md` und werden vom Menschen gepflegt (wie `_meta/topics.toml` eine
  Ausnahme von „`_` fasst kein Mensch an“; Agenten durchsuchen sie nicht). Eine Mensch-Seite mit `template: recipe` wird
  gegen `_templates/recipe.md` geprüft: Die `##`-Überschriften der Vorlage sind Pflichtabschnitte, ihre Zeilen
  `- **Schlüssel**:` Pflichtschlüssel (die beiden Prüfungen, die `wiki-schema.toml` heute kennt; genaues Lesen der
  Vorlage: dem Bauer überlassen). Die Prüfung macht Thalamus' `<wiki>_check` wie heute; Spine prüft nicht. Das Front
  Matter einer Vorlage ist die Vorgabe für neue Seiten (etwa `stale_after: never` für Rezepte).

### 3. Quellen eines Themas

Ein Thema hat bis zu drei Arten von Quellen: Mensch-Seiten, Chat-Dateien, Agenten-Seiten.

- **Chat-Dateien** bekommen ihre Themen wie heute aus der Anreicherung (`topics` im Kopf) und zählen für die
  Beförderung wie heute (`promote_chats`, `promote_days`).
- **Mensch- und Agenten-Seiten stehen auf dem Thema ihres Tags:** Eine Seite mit `tags: [homelab]` ist Quelle der
  Themenseite `homelab`; mit mehreren Tags ist sie Quelle mehrerer Themenseiten. Ein Tag mit `/` (`homelab/backup`) ist
  ein feinerer Themenpfad und stellt die Seite direkt dorthin. Kein Zuordnungsaufruf, keine Beförderungsschwelle: Ein
  Tag mit mindestens einer Mensch- oder Agenten-Seite hat eine Themenseite. In der Facts-Wiki ergibt das zunächst je
  Bereich eine Seite (`homelab`, `kitchen`, `garden`): das Inhaltsverzeichnis.
- **Spine verteilt sie nie** (zum Ausprobieren): Wird eine Themenseite zu groß, teilt Spine sie wie heute in
  Unterthemen und verteilt dabei nur Chat-Dateien (wie heute über ihr `topics`). Mensch- und Agenten-Seiten bleiben auf
  dem Thema ihres Tags. Folge: Eine grob getaggte Mensch-Seite (`homelab`) wird nicht mit den Chats in
  `homelab/backup-mac` verglichen; wer den Vergleich will, taggt genauer. Eine adoptierte Themenseite trägt ihren
  genauen Themenpfad schon im Tag (§1).
- **Neu bauen und fortschreiben:** Ändert sich eine Chat-Datei, baut Spine ihre Themenseiten wie heute neu. Ändert
  sich eine Mensch- oder Agenten-Seite (auch durch ein Ja), schreibt Spine die Themenseite im nächsten Lauf fort: die
  geänderte Seite geht wie eine neue Quelle in die bestehende Seite (ein Aufruf je Themenseite und Lauf, egal wie viele
  ihrer Seiten sich geändert haben), statt alles neu zu bauen.

### 4. Die Themenseite

Zwei Formen:

- **Nur Mensch-Seiten: eine Linkliste ohne LLM.** Spine rendert Titel des Themas und je Mensch-Seite einen Link mit
  ihrem Titel und ihrer `description` (ohne `description`: nur der Titel). Das kostet nichts, auch nicht bei jedem Ja,
  formuliert keinen geprüften Text um und muss nie aufgeteilt werden. In der Facts-Wiki ist das das
  Inhaltsverzeichnis. Kommen zum Thema Chats oder Agenten-Seiten dazu, wird daraus die zweite Form.
- **Mehrere Quellen (LLM):** wie heute (Überblick, Stand, Abschnitte, Entscheidungen, Verworfen, Verlauf), dazu:
  - Oben die Links auf die Mensch-Seiten des Themas („Geprüft: …“).
  - Aussagen aus einer Mensch-Seite zitieren sie und sind beim Rendern markiert (✓ und Link); der Prompt verlangt, sie
    im Wortlaut der Mensch-Seite zu halten.
  - Ein Teil **„Widersprüche“**: je Eintrag, was die Quellen sagen, mit Quelle und Datum. Der Rang (Mensch > Chat >
    Agent) entscheidet, was unter „Stand“ steht; der Widerspruch steht trotzdem da. Widersprüche sind Aussagen
    verschiedener Autoren (Mensch gegen Chat, Chat gegen Agent, die Chats von Otto gegen die von Karl). Ändert sich
    bei derselben Person ein Wert über die Zeit, ist das kein Widerspruch, sondern wie heute Verlauf: das Neuere gilt.
- Aufteilen in Unterthemen wie heute, nur mit Chat-Dateien (§3).
- Quellenmarker bleiben Refs; Mensch- und Agenten-Seiten bekommen eigene Refs (ihr Pfad; genaue Form: dem Bauer
  überlassen).

### 5. INDEX.md und README.md

Spine erzeugt beide in jeder Wiki mit `pages = true` wie heute für Spine-Wikis, aus allen Themenseiten. In der
Facts-Wiki ersetzt das die handgeschriebene `README.md`; ihr Inhalt (Bereiche, Konventionen) geht in die Themenseiten
und `SCHEMA.md`.

### 6. Fakten im neuen Modell

Der Fakten-Abgleich bleibt in seinem Kern (Korb, Zuordnung, ein Aufruf je Seite, Prüfung, Ja/Nein, Grabsteine), mit
diesen Änderungen:

- **Ziel sind Mensch-Seiten jeder Wiki mit `facts` in `accepts`**, nicht mehr eine eigene Facts-Wiki: Der Seitenindex
  der Zuordnung enthält nur Mensch-Seiten. Der Sink ist der Wiki-Sink; der Facts-Sink entfällt.
- **Fakten folgen ihrem Chat:** Ein Nutzer reicht die Fakten der Chats ein, die er mit der Wiki teilt (Tags,
  `approval`); es gibt keine Auswahl je Fakt. Ein Ja, beim Maintainer.
- **Ein Weg, über das Repo, auch im Einzelbetrieb: eine Datei je Nutzer** (User). Jede Instanz schreibt die aktuell
  geteilten Fakten ihres Nutzers in `_facts/<name>.json`, ein Eintrag je Schlüssel und Scope, und schreibt die Datei
  nur, wenn sich etwas ändert. Ein Nutzer schreibt nur seine eigene Datei: keine Merge-Konflikte, wie bei den
  Chat-Dateien. Das braucht es, weil die harten Fakten nicht mehr in den Chat-Dateien stehen.
  - **Mehrere Instanzen eines Nutzers** (User, 2026-12-07; die absolute Ausnahme): Sie pflegen dieselbe Datei und
    erweitern sie, statt sie zu ersetzen; einen Instanznamen gibt es nicht. Eine Instanz entscheidet nur über die
    Chats, die sie kennt (in ihrer SSOT, auch gelöschte), und lässt die Einträge fremder Chats stehen; je Schlüssel
    gewinnt der neueste Chat. Ein fremder Eintrag verlässt die Datei, wenn seine Instanz ihn herausnimmt oder sein
    Chat zu alt ist. Schreiben beide zugleich, führt der Merge-Konflikt in der Datei beide Seiten zusammen.
  - **Neuer Wert:** Ein neuerer Chat überschreibt den Wert eines Fakts in der Datei (wie heute im Korb).
  - **Raus aus der Datei:** wenn der Nutzer den Fakt nicht mehr teilt (Tags, `approval`) oder wenn er zu alt ist
    (`max_chat_age_days`), dazu die übrigen Regeln des Korbs, nach denen ein Fakt ihn heute verlässt.
  - **Chat gelöscht:** Seine Fakten gehen mit raus, wie heute (`spine delete` löscht die Einträge eines Chats schon;
    der User hätte sie auch liegen lassen können, Mitlöschen ist aber vorhanden und klein).
- **Jeder Fakt trägt die Tags seines Chats.** Ein Fakt, dessen Tags auf keiner Mensch-Seite stehen, braucht keinen
  Zuordnungsaufruf, und der Seitenindex des Aufrufs enthält nur Seiten mit passenden Tags.
- **Fakten ohne Seite** bleiben `unrouted` wie heute; sie stehen ohnehin in ihrer Chat-Zusammenfassung und damit auf
  der Themenseite. Wer eine Seite will, adoptiert die Themenseite oder schreibt eine.
- **Beim Maintainer ein Eintrag je Schlüssel** (wie heute, nicht je Nutzer): Die Instanz des Maintainers liest alle
  `_facts/*.json`; der Korb (SSOT) hält je (Wiki, Schlüssel, Scope) den neuesten Wert aus allen Dateien, egal von
  welchem Nutzer, und ordnet zu, schlägt vor, bestätigt wie heute. Sagen Otto und Karl Verschiedenes, steht das als
  Widerspruch auf der Themenseite. Verschwindet der Wert aus allen Dateien, löscht der Maintainer den offenen Eintrag
  und den offenen Vorschlag, zu dem er gehört (dessen übrige Einträge zurück in den Korb); kommt ein älterer Wert eines
  anderen Nutzers nach vorn, gilt er wie ein neuer Wert. Grabsteine bleiben und altern wie heute.
- **Beleg:** Jeder Eintrag trägt Nutzer, Chat-Id, Datum, Titel und den Pfad der Chat-Datei in der Wiki; die App des
  Maintainers verlinkt auf die Forge statt auf die eigene Chat-Seite.

### 7. Adoptierte Seiten

Eine adoptierte Seite ist eine Mensch-Seite, ohne Sonderregeln:

- **Adoptierte Themenseite:** Über ihre `tags` (der ganze Themenpfad, §1) ist sie Quelle ihres Themas mit Rang 1;
  Spine legt die Themenseite des Themas neu an (§Pfade). Sie bekommt Fakten-Vorschläge wie jede Mensch-Seite.
- **Adoptierte Chat-Datei:** ebenso eine Mensch-Seite (Quelle über ihre `tags`, Ziel von Fakten-Vorschlägen). Spine
  schreibt sie nicht mehr neu, auch nicht, wenn der Chat wächst, und löscht sie nicht. Chat-Zusammenfassungen
  korrigiert man besser wie heute direkt im Text, ohne zu adoptieren.

### 8. Thalamus

- **Vertrauen je Seite** aus `author`: Name → curated, `spine:…` und `spine` → conversational, `agent:…` → unverified;
  `status: draft` → unverified wie heute; ohne `author` das Vertrauen der Wiki aus der Konfiguration.
- **Filter je Seite:** `max_trust` eines Clients und von `memory_search_all` blendet Seiten aus, nicht mehr ganze
  Wikis; ein Client mit `max_trust = "curated"` sieht in einer Misch-Wiki nur die Mensch-Seiten. Das `trust` einer
  Wiki in der Konfiguration gilt nur noch für Seiten ohne `author`. Die Texte zu Zweck und Vorrang (`purpose`, „bei
  Widerspruch gewinnt die Facts-Wiki“) sprechen von Autoren statt von Wikis.
- **Schreiben:** Agenten legen Seiten mit `author: agent:<client>` an und ändern oder löschen jede Seite mit
  `author: agent:…`, direkt (ein Commit je Aufruf), wenn `_meta/wiki.toml` `agents = true` sagt und der Client die
  Wiki in `write` hat. Wer schreibt, setzt `author` auf sich (der Text ist dann seiner; die Geschichte steht in Git).
  Mensch- und Spine-Seiten sind für Agenten nur lesbar. `mode` (`read`/`pr_only`/`direct_write`), die Regel
  „direct_write braucht unverified“, `<wiki>_propose` und `managed_by` entfallen: Korrekturen eines Agenten sind
  Agenten-Seiten, die auf der Themenseite gegen Mensch und Chats abgewogen werden.
- **Liste und Einstieg:** `<wiki>_list` filtert nach Autor statt nach `type` (Themenseiten: `author = spine`). Einstieg
  über `INDEX.md` wie heute, jetzt in jeder Wiki mit `pages = true`.
- Die Server-Anweisungen beschreiben das Modell (Autor, Rang, Widersprüche) statt Wiki-Arten.

### 9. Umstellung

- **Spine-Wikis** werden neu erzeugt (`spine wiki rewrite`): `author` statt `type`, Themenseiten aus `pages/` an ihren
  ersten Ort nach der Regel „Anlegen“ (§Pfade) mit Kürzel, `_meta/wiki.toml` aus den bisherigen Einstellungen
  (`maintain_pages` → `pages`).
- **Facts-Wiki** (echte Daten, außerhalb der Branches): einmalig per Spine-Befehl als ein Commit, den der Mensch
  vorher als Diff sieht (Name des Befehls: dem Bauer überlassen); vorher an der Kopie `facts_test`.
  - `author: <name>` in jede Seite; `type` wird `template` (`fact`, `recipe`, `plant`).
  - `_template.md` und `kitchen/_recipe_template.md` ziehen nach `_templates/fact.md` und `_templates/recipe.md`;
    `_templates/plant.md` entsteht aus den Pflichtabschnitten und -schlüsseln des Typs `plant`.
  - Rezepte bekommen `stale_after: never`, Pflanzen `stale_after: 730` (die Vorlagen als Vorgabe für neue Seiten).
  - `_meta/wiki.toml` anlegen; die handgeschriebene `README.md` wird erzeugt (§5).
- **Agenten-Wiki** (`agent_wiki`): einmalig `author: agent:unknown` in jede Seite, `_meta/wiki.toml` mit
  `agents = true`.
- **SSOT:** der Korb bekommt die Tags je Fakt und den Nutzer als Beleg; die Tabellen des Facts-Sinks gehen auf den
  Wiki-Sink über.

### 10. Was wegfällt

- Spine: `provider = "facts"` und `spine/sink/facts.py` als eigener Sink (der Code des Abgleichs wandert in den
  Wiki-Sink), `maintain_pages`, `with_author` am Wiki-Sink, `type` im Seitenkopf, `pages/` und Pfade, die sich aus dem
  Thema ergeben (auch in der Erkennung erzeugter Dateien beim Mergen), `notes/` als Sonderordner
  (jede Mensch-Seite), der Pull-Request-Weg für Wikis (`mode = "pr_only"`, Fallback; Prüfebene ist jetzt der
  Maintainer mit den Vorschlägen).
- Thalamus: `mode`, `pr_only`, `<wiki>_propose`, `managed_by`, Seitentypen im Schema.

## Reihenfolge (Scheiben)

Jede Scheibe nützt für sich; Prüfpunkt wie bisher nach jeder: Diff ansehen, Alltag, dann weiter oder umsteuern.

1. **Autor, Einstellungen, Thalamus** (M, beide Repos): `author` statt `type`, `_meta/wiki.toml`, Vorlagen und
   `stale_after`, Spine fasst keine fremde Seite an, Thalamus vertraut und filtert je Seite und lässt Agenten nur
   Agenten-Seiten schreiben; Umstellung der Wikis. Nutzen: klare Rechte, ein Agenten-Wiki ohne Pull Requests,
   Vertrauen je Seite.
2. **Themenseiten aus allen Quellen** (L, Spine): freie Ordner mit Kürzel und Erkennung am Kopf, Adoptieren,
   Gruppieren über Tags, Linkliste ohne LLM, Fortschreiben bei geänderten Mensch-Seiten, Widersprüche, Markierung,
   Linkprüfung, INDEX/README für jede Wiki. Nutzen: der Kern von „gemischt“; die Facts-Wiki bekommt ihr
   Inhaltsverzeichnis.
3. **Ein Wiki-Sink für Fakten** (M, Spine): Facts-Sink in den Wiki-Sink, `_facts/<name>.json`, Maintainer, Tags je
   Fakt; Pull-Request-Weg weg. Nutzen: Team-Wikis mit Fakten; ein Sink weniger.

## Dem Bauer überlassen

Wortlaut der Prompts und JSON-Schemata, Form des Kürzels, Form der Refs für Mensch- und Agenten-Seiten, Format von
`_facts/<name>.json`, Layout der Linkliste und des Teils „Widersprüche“, Lesen der Vorlagen für die Prüfung, Name des Umstellungsbefehls, Texte beider Sprachen, wie die App die
Einstellungen anzeigt.
