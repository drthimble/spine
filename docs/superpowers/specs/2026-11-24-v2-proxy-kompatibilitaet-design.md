# Pipeline V2 und knowledge-proxy V2: eine Config-Sprache, zwei Oberflächen — Entwurf

Status: **Freigegeben (2026-11-24).**
Stand: Pipeline `v2/develop` 6de1380, Proxy `main` fa41fcd (dazu der nicht gemergte Branch
`claude/wiki-index-struktur-d03818`, Commit `da8a830`).

Dieses Dokument ist zugleich die **Vorlage für eine eigene V2 des knowledge-proxy**. Der Teil, der nur
den Proxy betrifft (§5.2–§5.7, §5.8 Proxy-Seite), wird im Proxy-Repo in einer eigenen Spec weitergeführt.

**Umfang der Umsetzung aus diesem Dokument** (Claudes Entscheidung): §5.8 (beide Seiten), die neue
Config-Form in Spine (§5.2) und die Markierung (§5.9). Einbinden, Gruppen, Oberfläche und Login des
Proxys (§5.3–§5.7, §5.1 Proxy-Seite) baut die Proxy-V2 nach ihrer eigenen Spec. Die Karte in der
Pipeline-App (§5.1) kommt erst, wenn die Proxy-Oberfläche existiert; gegen den heutigen `kp serve` wird
keine Zwischenlösung gebaut.

**Proxy V1 auf dem Mini** (Claudes Entscheidung, wie bei der Pipeline): Die Proxy-V2 entsteht auf einem
eigenen langlebigen Branch, `main` bleibt V1 und läuft auf dem Mini weiter. Die Proxy-Config bricht in V2
genauso wie die `spine.toml`; es gibt keinen zweiten Loader für das alte Format. Der Wechsel auf dem
Mini ist ein einmaliger Umbau von Hand, den die Proxy-V2-Spec plant.

## 1. Worum es geht

Neben der Pipeline gibt es den knowledge-proxy (eigenes Repo `~/PycharmProjects/knowledge-proxy`):
ein MCP-Endpunkt, über den Agenten Hindsight, git-Wikis und LightRAG lesen und in eigene Agenten-Wikis
schreiben. Er wurde für V1 der Pipeline geschrieben und läuft heute zentral als Container auf dem Mini,
mit eigenen Tokens je Client. Die Pipeline V2 ist eine lokale App für eine Person.

Der Nutzer will zweierlei:

1. **Ein lokaler Proxy für jeden App-Nutzer, als Angebot.** Ob jemand ihn nutzt, ist offen. Er
   ermöglicht, Claude Desktop und Claude Code an die eigenen Wikis und Banken anzubinden, und ist ein
   Labor (Quellen, `purpose`, Trust ausprobieren, sehen, was Agenten aufrufen). OpenWebUI, wie es in der
   Firma genutzt wird, erreicht keine lokalen MCP-Server; das bleibt ein eigenes Thema.
2. **Ein Proxy-V2 mit eigener Oberfläche**, der weiter auch als Webdienst im Container mit mehreren
   Nutzern laufen kann. Klare Trennung wie im Backend, aber für den Nutzer „aus einem Guss“.

Dazu sollen beide Projekte kompatibler werden: Der Proxy liest die Wikis und Banken der Pipeline ohne
Handarbeit, und beide Configs sprechen dieselbe Sprache.

## 2. Ziele, Nicht-Ziele, Anti-Ziele

**Ziele**
- Eine Wiki oder Bank, die in der Pipeline-App angelegt wird, steht im lokalen Proxy ohne weitere
  Eingabe als Quelle bereit; Änderungen und Entfernungen kommen von selbst nach.
- Beide Configs beschreiben *wo etwas liegt* (Verbindungen) mit denselben Blöcken und Schlüsseln und
  trennen das von *was das Programm damit tut* (Rollen).
- Der Proxy kann weiterhin Quellen haben, die es in der Pipeline nicht gibt (Facts-Wiki, Agenten-Wiki,
  LightRAG).
- Der Proxy liest Pipeline-Wikis ohne Fehler und ohne falsche Warnungen, auch auf GitLab.
- Später passt der News-Radar nach demselben Muster daneben.

**Nicht-Ziele**
- Eine gemeinsame Oberfläche oder ein gemeinsamer Prozess. Die Projekte importieren einander nie.
- Ein gemeinsames Python-Paket für das Config-Format (zu viel für zwei Projekte mit einem Entwickler).
- Agentenwissen als Eingang der Pipeline (Nutzer, 2026-11-24: „brauchen wir nicht, die Chats wandern eh
  ein“).
- Die Home-Wiki direkt über den Proxy lesbar machen (in der Regel lokal, nur Zusammenfassungen; wer sie lesen
  lassen will, gibt ihr eine Lese-Kopie, §5.10; was Agenten sonst daraus brauchen,
  liefert Hindsight).
- Der Weg für claude.ai im Web und für OpenWebUI (braucht einen öffentlich erreichbaren Server).
- Migrationshilfen für alte `spine.toml`-Dateien: V2 ist vor Version 1; der Nutzer stellt seine Config
  von Hand um (siehe §5.2).

**Anti-Ziele** (wäre ein Fehlschlag, auch wenn es technisch läuft)
- Der Proxy startet nicht, weil in der Pipeline eine Wiki entfernt wurde.
- Ein Client bekommt über den Proxy ein Upstream-Token zu sehen oder Rechte, die ihm niemand gegeben hat.
- Zwei Oberflächen schreiben in dieselbe Datei und überschreiben einander.
- Die Pipeline muss das Config-Format des Proxys kennen, oder der Proxy die Interna der Pipeline.

## 3. Ausgangslage (Befunde vom 2026-11-24)

**Lesen klappt im Kern schon.** V2 schreibt in jede Wiki eine `wiki-schema.toml` für den Proxy und bildet
Anker wie der Proxy. `kp validate` gegen die echte Test-Wiki (`wikis/my-test-wiki`, Forgejo): 0 Fehler,
11 Warnungen, alle `PLACEHOLDER` — keine vergessenen Vorlagen-Reste, sondern Inhalt, den die
Zusammenfassungen aus Chats zitieren (`<wan-port>`, `YYYY-MM-DD`, `<container-ip>`). Die Home-Wiki ist ein
git-Repo ohne Remote, ohne `README.md` und ohne `wiki-schema.toml`. Nicht geprüft: Suchen und Lesen live
über `kp serve`.

**Dieselben Dinge, anders geschrieben:**

| | Spine heute (`[[sink]]`) | Proxy heute (`[sources.<name>]`) |
|---|---|---|
| Form | Liste, Name als Feld `name` | Tabelle, Name als Schlüssel |
| Wiki-Ort | `repo` = lokaler Klon; Klon-URL = `web_url + ".git"` über die Forge | `repo_url` (eigener Klon im Datenordner) |
| Forge | `forge = "forgejo"` (API aus `web_url` abgeleitet) | `forge = { type, api_url }` |
| `web_url` | Seite des Repos | Präfix der Seiten-URLs (`…/src/branch/main/`) |
| Hindsight | `base_url` + `bank` (REST) | `url` = MCP-Adresse `…/mcp/<bank>/` |
| Token | `token_file`/`token_env` (Wiki), `api_key_file`/`api_key_env` (Hindsight) | `token_file`/`token_env` |
| gleich | `branch`, `mode` (`direct_write`/`pr_only`) | dieselben |

Spine schreibt in diese Orte, der Proxy liest aus ihnen. Das ist der ganze inhaltliche Unterschied.

**Weitere Befunde:**
- `updated` meint in V2-Seiten „Datum des neuesten Quell-Chats“, in der Facts-Wiki „zuletzt geprüft“.
- V2-Seiten tragen `status` (z. B. `active`); der Proxy wertet nur `draft` aus. Kein Konflikt.
- Der Proxy erlaubt `repo_url = "file://…"`, verlangt aber eine http(s)-`web_url`.
- Der Proxy stoppt beim Start, wenn ein Client eine Berechtigung für eine unbekannte Quelle hat.
- Spine lehnt unbekannte Schlüssel in `spine.toml` als ConfigError ab.
- Technisch getrennt: Proxy fastmcp/ASGI, Pipeline-App Flask/waitress. Die Python-Version wird für beide auf 3.14 angeglichen (Nutzer, 2026-11-24; läuft in einer eigenen Sitzung).

## 4. Ansätze

### 4.1 Oberfläche

| Weg | Kern | Pro | Contra |
|---|---|---|---|
| A. Verschmolzen | Proxy-Seiten in der Pipeline-App, `kp serve` als Unterprozess | eine Installation, ein Fenster | Oberfläche nur lokal, für den Container doppelt; gekoppelte Releases; zwei Python-Umgebungen in einer App |
| B. Getrennt | Proxy-V2 mit eigener Oberfläche, lokal oder im Container | klare Trennung, Proxy auch ohne Pipeline nutzbar | lokal zwei Programme, Angaben doppelt |
| **C. Zusammen installiert, getrennt bedient** | wie B; die App installiert und startet den lokalen Proxy und verlinkt auf seine Oberfläche | Labor mit einem Klick, keine doppelte Oberfläche, Radar passt später daneben | zwei Oberflächen müssen gleich aussehen |

**Gewählt: C** (Nutzer, 2026-11-24). Das Labor gehört inhaltlich zum Proxy.

### 4.2 Wie der Proxy von den Wikis und Banken erfährt

| Weg | Kern | Pro | Contra |
|---|---|---|---|
| 1. Manifest | Spine übersetzt seine Ziele in eine Datei, der Proxy übernimmt sie | kein Umbau der Configs | dritte Form, die beide pflegen; Update per Knopf |
| **2. Gemeinsame Verbindungs-Blöcke** | beide Configs schreiben Orte gleich; der Proxy bindet die `spine.toml` schreibgeschützt ein | eine Eingabe, Updates von selbst, kleine stabile Kopplung | beide Configs bauen um |
| 3. Gemeinsames Config-Paket | wie 2, Format als kleines Paket | Format im Code gesichert | Aufwand ohne Gegenwert |
| (verworfen) Proxy liest `spine.toml` wie sie heute ist | Proxy versteht die Sinks | kein Umbau in Spine | Proxy müsste Pipeline-Interna kennen (Sink-Arten, REST→MCP, Tokens) |

**Gewählt: 2** (Nutzer, 2026-11-24: „Damit wird eine Config für beide nutzbar. Und man kann trotzdem auch
Sources einbinden, die es nicht als Sink gibt.“).

## 5. Entwurf

### 5.1 Zwei Oberflächen, ein Eindruck

- **Pipeline-App:** eine Karte „Agenten-Zugang“. Sie zeigt, ob der lokale Proxy installiert ist und
  läuft, installiert ihn auf Wunsch (eigene uv-Tool-Umgebung, nie importiert), startet und stoppt ihn
  auf `127.0.0.1` und öffnet seine Oberfläche **in einem neuen Tab**. Mehr nicht.
- **Proxy-Oberfläche:** alles Übrige, auch das Anbinden von Claude Desktop und Claude Code (Befehl zum
  Kopieren, Token einmal zeigen), Clients und Rechte, Quellen, Aufruf-Log.
- **Ein Eindruck:** beide Oberflächen mit derselben Technik der Seiten (server-gerendert, Jinja2,
  vendored htmx, handgeschriebenes CSS) und demselben Aussehen. Gemeinsamer Code ist nicht nötig; das
  CSS darf kopiert werden.
- Lokal läuft der Proxy im Ein-Nutzer-Modus ohne Login, nur auf `127.0.0.1`. Im Container mit Login und
  mehreren Nutzern.

### 5.2 Eine Config-Sprache: Verbindungen und Rollen

Beide V2-Configs teilen sich in zwei Schichten. **Alles, was einen Namen hat, ist eine Tabelle mit dem
Namen als Schlüssel** (Claudes Entscheidung: einheitlich und symmetrisch; doppelte Namen sind so schon von
TOML ausgeschlossen). Aus `[[sink]]` mit `name = …` wird `[sinks.<name>]`; die Reihenfolge bleibt die der
Datei.

**Verbindungen** (gleich in beiden Programmen, gleiche Schlüssel, gleiche Bedeutung):

```toml
[wikis.team_homelab]
web_url     = "https://git.example.com/team/homelab"   # die Seite des Repos, wie Spine sie heute nimmt
repo_url    = "https://git.example.com/team/homelab.git"   # die Klon-URL; Pflicht
branch      = "main"
forge       = "forgejo"            # oder "gitlab"; Pflicht
token_file  = "secrets/wiki-team_homelab-token"   # oder token_env
description = "Homelab: Server, Netzwerk, Container"   # optional, Vorlage für den purpose des Proxys

[hindsight.mini]
url        = "http://192.0.2.10:30007"   # Server; REST und /mcp/<bank>/ leitet jedes Programm ab
token_file = "secrets/hindsight-mini-key"
```

- **`web_url` und `repo_url`, in beiden Programmen gleich** (Nutzer, 2026-11-24: „Besser beides
  gleich“): `web_url` ist die Seite des Repos; aus ihr leiten beide über die Forge die API-Adresse ab,
  der Proxy außerdem den Präfix seiner Seiten-URLs (Forgejo `…/src/branch/<branch>/`, GitLab
  `…/-/blob/<branch>/`). `repo_url` ist die Klon-URL, **Pflicht, ohne abgeleitete Vorgabe** (Nutzer:
  keine unnötigen Sonderfälle). Spine klont `repo_url` und verlangt, dass `origin` genau `repo_url`
  ist (heute leitet es die Klon-URL aus `web_url` ab). Heute meint `web_url` im Proxy den Seiten-Präfix; in V2
  meint es in beiden Programmen die Seite des Repos. `forge` ist Pflicht, eine eigene `api_url` gibt
  es nicht.

**Rollen** (je Programm eigene Blöcke, verweisen auf Verbindungen):

```toml
# spine.toml
[sinks.team_homelab]
wiki      = "team_homelab"
repo      = "wikis/team_homelab"      # lokaler Klon: Sache der Pipeline
approval  = "manual"
mode      = "direct_write"

[sinks.test_install]
hindsight = "mini"
bank      = "testinstall"
content   = "summary"

# knowledge-proxy.toml
[sources.team_homelab]
wiki    = "team_homelab"
trust   = "conversational"
purpose = "…"                       # optional, Vorgabe aus description

[sources.facts_wiki]                # eine Quelle ohne Sink: Verbindung im eigenen File
wiki  = "facts"
trust = "curated"
```

- **Art eines Sinks** (Claudes Entscheidung): `provider` bleibt Pflicht in jedem `[sinks.*]`
  (`wiki`, `hindsight`, `radar`); die Beispiele oben lassen ihn nur der Kürze halber weg. Ein Sink mit
  `provider = "wiki"` und Remote nennt `wiki = "<verbindung>"`, einer mit `provider = "hindsight"` nennt
  `hindsight = "<verbindung>"`. Den alten Weg (`base_url` direkt im Hindsight-Sink) gibt es nicht mehr:
  ein Weg, nicht zwei.
- Der Radar-Sink behält seine Verbindung vorerst im Sink (`base_url`, `bank`, `api_key_*`), bis §5.11
  einen `[radar.*]`-Block bringt. Der Proxy liest ihn nicht.
- Eine lokale Home-Wiki (wie die App sie anlegt) hat keinen `[wikis.*]`-Block; ihr Sink nennt nur
  `repo` (§5.10).
- **Namen** (Nutzer, 2026-11-24: KISS, Teil des gemeinsamen Vertrags): Namen von Verbindungen, Sinks
  und Quellen folgen in beiden Programmen `[a-z][a-z0-9_]*`, der Regel, die der Proxy heute schon hat
  (bisher erlaubt Spine auch `-`, `.` und Großbuchstaben). Der Proxy nimmt den Namen unverändert als
  Quellennamen und als Präfix seiner Werkzeuge (`team_homelab_search`); es gibt keine Umwandlung und
  damit keine Kollisionen. Die Beispiele oben schreiben deshalb `team_homelab` und `test_install`.
  - Die Regel gilt nur für **unsere** Namen, das Namensfeld, das die App beim Anlegen einer Wiki oder
    Bank ohnehin hat. Sie gilt nie für den Namen eines git-Repos (legt ein Mensch an, steht nur in
    `repo_url`) und nie für den Namen einer Hindsight-Bank (eigenes Feld `bank`; die Bank legt meist
    der Sink an). Ein eigenes Anzeigenamen-Feld gibt es nicht; wer mehr sagen will, nutzt
    `description`.
  - Die App erlaubt heute `[a-z0-9][a-z0-9-]{0,39}` (`spine_app/web/settings/sinks.py`, `SINK_NAME`)
    und schlägt bei einem abgelehnten Namen einen passenden vor. Sie wechselt auf
    `[a-z][a-z0-9_]{0,39}`; der Vorschlag macht aus Bindestrichen und Leerzeichen `_`. Der Kern
    prüft dieselbe Regel samt Länge.
- Ein Rollen-Block darf das Token der Verbindung mit eigenem `token_file`/`token_env` überschreiben
  (§5.6).
- `mode` gehört zur Rolle: Spine schreibt mit `direct_write` oder `pr_only`, der Proxy liest nur (§5.9).
- Der Nutzer stellt seine `spine.toml` von Hand um; Spine meldet alte Schlüssel weiterhin als
  ConfigError. Die App (`spine_app/config_edit.py`) schreibt nur noch die neue Form.

### 5.3 Einbinden: zwei Dateien, eine gemeinsame Sprache

- **Jede Oberfläche schreibt nur ihre eigene Datei** (Claudes Entscheidung, Anti-Ziel „überschreiben
  einander“): die Pipeline-App die `spine.toml`, die Proxy-Oberfläche ihre `knowledge-proxy.toml`.
- Der lokale Proxy bindet die `spine.toml` **schreibgeschützt** ein:
  `include = ["~/Library/Application Support/spine/spine.toml"]` (die App trägt den Pfad beim
  Installieren ein). Aus eingebundenen Dateien liest er **nur** `[wikis.*]` und `[hindsight.*]` und
  übersieht alles andere, ohne Fehler.
- Relative Pfade (`token_file`) gelten relativ zur Datei, in der sie stehen.
- Spine liest die Proxy-Datei nie.
- Gleiche Namen: Eine Verbindung in der eigenen Datei schlägt eine gleichnamige aus einer eingebundenen;
  der Proxy meldet das als Warnung.
- Ein Proxy im Container ohne Pipeline schreibt dieselben Blöcke in seine eigene Datei und bindet nichts
  ein.

### 5.4 Quellen aus eingebundenen Verbindungen

- Jede eingebundene `[wikis.*]`- und jede Bank, die ein eingebundener Sink nutzt, wird ohne Nachfrage
  eine Quelle, auch beim ersten Start.
  - Hindsight: Der Proxy braucht die Bank, die Spine in `[sinks.*] bank` nennt. Er liest dafür aus
    eingebundenen `[sinks.*]` **nur** die Paare `hindsight` + `bank` (die einzige Ausnahme von §5.3).
  - Je Paar aus Verbindung und Bank entsteht **eine** Quelle, auch wenn mehrere Sinks dieselbe Bank
    nutzen. Sie heißt wie der erste Sink in der Datei, der diese Bank nennt (Claudes Entscheidung):
    Sink-Namen folgen der Namensregel, Bank-Namen auf dem Hindsight-Server nicht unbedingt.
- Vorgaben einer abgeleiteten Quelle: Trust `conversational` (Pipeline-Inhalte sind LLM-Zusammenfassungen
  und Chats), `purpose` aus einer festen Vorlage des Proxys plus `description`, falls vorhanden.
- Ein gleichnamiger `[sources.<name>]`-Block in der eigenen Datei überschreibt einzelne Felder;
  `enabled = false` schaltet die Quelle ab.

### 5.5 Rechte über Gruppen

- Clients bekommen ihre Rechte im Proxy-V2 über **Gruppen statt Quellennamen**, zum Beispiel „alle
  Quellen aus der Pipeline“, „alle Quellen bis Trust 3“, oder einzeln wie heute.
- Eine verschwundene Quelle fällt aus der Gruppe; ein einzeln vergebenes Recht auf eine Quelle aus einer
  eingebundenen Datei wird zur Warnung, nicht zum Startfehler.

### 5.6 Tokens

- Lokal darf der Proxy das Token der Verbindung mitbenutzen: Es ist derselbe Nutzer. Es ist allerdings
  ein Schreib-Token, wo Lesen reicht; deshalb kann `[sources.*]` ein eigenes setzen.
- Im Container ist ein eigenes Lese-Token Pflicht (es gibt dort keine eingebundene Pipeline).
- Clients sehen nie ein Upstream-Token (wie heute).

### 5.7 Aktualisieren

- Der Proxy liest eingebundene Dateien beim Start und erneut, wenn sich eine davon ändert (Zeitstempel
  beim nächsten Werkzeugaufruf oder alle paar Sekunden, Sache des Builders). Ein Knopf „Neu einlesen“ in
  der Proxy-Oberfläche ist Zusatz, nicht Pflicht.
- Neue Verbindungen werden Quellen, geänderte Werte kommen nach, entfernte fallen weg. Die
  Proxy-Oberfläche zeigt einen Hinweis („team_homelab entfällt, aus 2 Clients entfernt“); gefragt wird
  nicht.
- Eine eingebundene Datei, die gerade nicht lesbar oder kaputt ist (halb geschrieben), ändert nichts:
  Der Proxy behält den letzten guten Stand und warnt.

### 5.8 Lesekompatibilität

**Im Proxy:**
1. `INDEX.md` zählt als Index wie `README.md`: fertig auf `claude/wiki-index-struktur-d03818`
   (`da8a830`), muss gemergt werden. Danach nimmt Spine `INDEX.md` aus `ignore` in
   `spine/wiki/templates/wiki-schema.toml`.
2. GitLab: Ankerregel für Abschnitts-Links (wie Spine sie in `spine/wiki/anchors.py` hat). Der Proxy
   nutzt Anker heute nur in seiner Link-Prüfung (`check_link`); falsche Anker wären also falsche
   Warnungen. Die Regel steht in `wiki-schema.toml` (`anchors = "forgejo" | "gitlab"`, Vorgabe
   `forgejo`), damit auch `kp validate` ohne Config sie kennt (Claudes Entscheidung). Beim Bau prüfen,
   ob GitLab das Klonen mit `kp:<token>` als Basic-Auth annimmt. Die Forge-Registry braucht der Proxy
   nur zum Schreiben und für `kp smoke`.
3. `wiki-schema.toml` darf eine Regel je Seitentyp abschalten (`[types.chat] skip_rules =
   ["PLACEHOLDER"]`). Spine schaltet sie für Chat-Dateien ab.
- **Reihenfolge ist Pflicht:** Der heutige Proxy lehnt jeden unbekannten Schlüssel in
  `wiki-schema.toml` ab (dann scheitert seine Wiki-Prüfung, jede Antwort trägt einen Hinweis, Schreiben
  wird verweigert; Lesen und Suchen gehen weiter). Spine schreibt die neuen Schlüssel deshalb erst, wenn
  der Proxy sie kennt.

**In Spine:**
- `wiki-schema.toml` bekommt `anchors` (je Wiki aus ihrer Forge eingesetzt; heute wird die Vorlage
  unverändert kopiert), die Abschaltung aus Punkt 3 und die Markierung aus §5.9.
- `updated` braucht keine Änderung; die `purpose`-Vorlage für Pipeline-Wikis sagt, was es dort bedeutet.

### 5.9 Schreiben in Pipeline-Wikis: offen

Die Einschätzung des Nutzers: Der Proxy schreibt nicht in Wikis, die die Pipeline führt. Das ist **keine
Entscheidung**. Die Index-Notizen des Proxys sehen es anders (Agenten schreiben dort eigene Seiten und
korrigieren Themenseiten). Unabhängig davon:

- Spine trägt in seine `wiki-schema.toml` ein, dass es die Wiki führt (z. B. `managed_by = "spine"`).
- Der Proxy erkennt daran eine Pipeline-Wiki. Er sieht die Markierung erst nach dem Klonen und kann
  sie nach einem Pull neu sehen, deshalb wirkt sie zur Laufzeit, nicht beim Start (Claudes
  Entscheidung): Solange die Frage offen ist, **verweigert** er für eine markierte Wiki jeden
  Schreibaufruf mit einer klaren Meldung, und seine Wiki-Prüfung warnt, wenn ein Schreib-`mode`
  eingestellt ist. Er startet trotzdem. Die Werkzeuge bleiben sichtbar: Der Proxy meldet seine
  Werkzeuge einmal beim Start an, ein Aus- und Einblenden zur Laufzeit wäre neue Mechanik für einen
  Fall, den ohnehin nur eine falsche Config auslöst. Fällt die Entscheidung
  anders aus, ist die Markierung die Stelle, an der er nur `pr_only` oder nur einen eigenen Bereich
  (etwa `notes/`) zulässt.

### 5.10 Vertrag der Chat-Datei, Tags und die Home-Wiki

Entschieden mit dem Nutzer am 2026-11-24, zusammen mit der Frage nach einem Umbau der Anreicherung
(Übergabe aus der Sitzung „Projekt-Komplexität reviewen“).

- **Kein Umbau der Anreicherung** (Nutzer: Komplexität). Erwogen wurden zwei Stufen („Einordnen“ in
  die DB, „Zusammenfassen“ nur in die Home-Wiki) und als Mittelweg eine Home-Wiki, die beim Schreiben
  selbst zusammenfasst. Beide bringen mehr neue Begriffe, als sie entfernen, für seltene Probleme. Die
  DB behält das ganze Ergebnis der Anreicherung; dass eine von Hand gelöschte Chat-Datei beim
  Wachsen des Chats oder nach einem Restore nur der DB als Rohfassung zurückkommt, wird dokumentiert.
  Der Mittelweg bleibt die Option, falls das Doppel aus DB und Datei im Alltag stört.
- **Die Home-Wiki ist in der Regel lokal**, so wie die App sie anlegt. Sie ist der persönliche
  Arbeitsstand, in dem man Zusammenfassungen korrigiert (die Historie liegt in git). Eine Regel, die
  das erzwingt, gibt es nicht (Nutzer: die Zusammenfassung bleibt in der DB, ein LLM-Aufruf, das spart
  Umbauten und hält die Home-Wiki flexibel); die heutigen Regeln zur Home-Wiki bleiben, wie sie sind.
  Wer sie lesen lassen will (Browser, Proxy), legt eine **zweite Wiki ohne Filter und Freigabe** an:
  Sie kopiert wie jede andere Wiki alle Chat-Dateien der Home-Wiki, kein Sonderfall. Gemessen am
  2026-11-24 in der lokalen V2-Instanz: die gespeicherten Anreicherungen (122) belegen 0,6 MB, die
  Chat-Inhalte 10,3 MB (gut 6 %).
- **`tags` überall** (Nutzer: „Tagging ist einfach gewohnter“, die Beschreibungen lesen sich wie
  Tags). Was V2 „areas“/„Bereiche“ nannte, heißt in Spine, App und Doku `tags`/„Tags“:
  `[enrich] tags`, `_meta/tags.txt`, `tags` im Kopf der Chat-Datei, die App-Texte. Der Filter der
  Sinks heißt schon `tags`/`include_untagged`, Hindsight und der Proxy sagen ebenfalls `tags`; es gibt
  keine Ausnahme mehr. Tags kommen aus einer festen, kleinen Liste und steuern das Routing; Themen
  (`topics`) erzeugt das LLM, sie werden Seiten.
- **Vertrag der Chat-Datei:** Der Kopf trägt `type = "chat"`, `chat_id`, `source`, `chat_date`,
  `content_fingerprint`, `tags`, `topics`; die Wiki liest `topics`, `chat_id` und
  `content_fingerprint` zurück, der Proxy wertet `type` und `tags` aus und gibt Agenten die einfachen
  Werte mit. `[types.chat]` in `wiki-schema.toml` verlangt genau diese Felder.

### 5.11 Später: News-Radar

Der Radar ist schon ein Sink der Pipeline (`provider = "radar"`). Wird er ein eigener Dienst mit
Oberfläche, folgt er demselben Muster: eigene Oberfläche, Karte in der Pipeline-App, Verbindungs-Block
`[radar.<name>]` in beiden Dateien. Nichts davon wird jetzt gebaut.

## 6. Rahmen

- Die Projekte importieren einander nie; eigene Umgebungen, beide auf Python 3.14.
- Spines Kern liest TOML mit `tomllib`, die App schreibt mit `tomlkit` (Kommentare bleiben). Alles muss
  ohne Oberfläche verständlich und von Hand editierbar bleiben.
- Die Kopplung zwischen den Repos ist genau: die Schlüssel von `[wikis.*]`, `[hindsight.*]` und das Paar
  `hindsight`/`bank` in `[sinks.*]`. Beide Repos prüfen sie gegen **dieselbe Beispieldatei**
  (eine Kopie je Repo; eine Abweichung fällt im Test auf).
- V2 der Pipeline läuft zum Testen auf dem Laptop gegen eigene Test-Banken, nie gegen die Live-Banken.
- **Windows gehört dazu** (Nutzer, 2026-11-24): Außerhalb seines Teams ist Windows Standard, die
  Mehrheit der Nutzer wird es haben. Der lokale Proxy und die Karte laufen auf macOS, Linux und Windows.
  Pfade in `include` sind je Betriebssystem die Instanz-Pfade der App. Was der Proxy dafür ändern muss
  (Befund 2026-11-24, nur aus dem Code, nichts auf Windows ausprobiert):
  1. git-Prozesse beim Abbruch eines Syncs beenden: heute `start_new_session` + `os.killpg`
     (`sources/wiki/repo.py`), unter Windows mit dem Bordmittel `taskkill /T /F /PID <pid>` (beendet
     git samt `git-remote-http`). Kein Job-Objekt über ctypes: Das Komplexitäts-Review der Pipeline
     hat genau das gerade gestrichen (`a59494a`, `spine_app/winjob.py` entfällt).
  2. Klone löschen: Dateien in `.git/objects` sind unter Windows schreibgeschützt; `shutil.rmtree(...,
     ignore_errors=True)` scheitert still, das folgende `rename` danach laut. Handler, der den
     Schreibschutz aufhebt.
  3. Lange Pfade: Der Proxy schaltet die System-Config von git ab, damit fehlt `core.longpaths`; jeder
     git-Aufruf bekommt unter Windows `-c core.longpaths=true` (die Pipeline hatte dasselbe Problem).
  4. `os.fchmod` im Aufruf-Log (`core/observability.py`) prüfen; wo es fehlt oder nichts bewirkt,
     überspringen.
  - Voraussetzungen beim Nutzer: Git for Windows (braucht die Pipeline für Wikis ohnehin), Python 3.14
    holt `uv tool install` selbst.
  - **Testen:** Vorerst gibt es keinen Windows-Rechner und keinen Windows-CI-Lauf. Der Code wird für
    Windows geschrieben und unter macOS getestet. Ausprobiert wird er im Prototypen-Lauf von einem
    Tester unter Windows, den der Nutzer im Blick hat. Bis dahin gilt Windows als „gebaut, nicht
    erprobt“, und die Doku sagt das.

## 7. Reihenfolge (Vorschlag)

1. Proxy, unabhängig von allem anderen: §5.8 Punkte 1–3 und die Windows-Punkte aus §6.
2. Spine: neue Config-Form (§5.2), `wiki-schema.toml` mit Abschaltung und Markierung.
3. Proxy-V2-Spec im Proxy-Repo auf Basis von §5.2–§5.7, dann Config und Einbinden, dann Oberfläche.
4. Pipeline-App: Karte „Agenten-Zugang“ (§5.1).

## 8. Dem Builder überlassen

- Name und genaue Form des `include`-Schlüssels, die Erkennung geänderter Dateien.
- Die feste `purpose`-Vorlage für Pipeline-Quellen.
- Die Benennung der Gruppen in §5.5.
- Wie die App den Proxy installiert und aktualisiert (Muster: das Installieren der App selbst).
