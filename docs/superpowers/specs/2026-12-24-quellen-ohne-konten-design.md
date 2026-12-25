# Eine Quelle je Anbieter, egal wie viele Konten

Status: vom Nutzer freigegeben (2026-12-25), nach kritischer Prüfung.

## Anlass und Ziel

Das Konsolen-Skript für claude.ai lädt nur, was sich geändert hat. Woher es das weiß, war zweimal
unbefriedigend: Bis 2.1.0 merkte es sich den Stand im Browser und lud alles neu, wenn der
verloren ging. Auf `develop` (nicht veröffentlicht) schreibt Spine das Datum der neuesten
Nachricht je Quelle ins Skript. Damit braucht jedes Konto eine eigene Quelle, und eine Datei in
der falschen Quelle lässt später still Chats aus.

**Ziel:** Ein Nutzer trägt je Anbieter eine Quelle ein, gleich wie viele Konten er dort hat, und
muss sich dafür keinen Namen ausdenken. Kein Browser, kein Rechner und keine Verwechslung führt dazu,
dass still Chats fehlen.

## Grundsatz für alle Quellen

Spine erkennt einen Chat an der Kennung des Anbieters, nie an Konto oder Quelle.

| Format | Kennung | Mehrere Konten in einer Quelle |
|---|---|---|
| `chatgpt` | `conversation_id` | ja; die zweite `conversations.json` erst nach dem Einlesen der ersten |
| `perplexity` | erster Prompt | ja; gleicher erster Prompt wird zu Zweigen eines Chats. Wird der gelöscht, bleibt auch ein späterer mit demselben Prompt draußen |
| `hermes`, `hermes-legacy` | Session-`id` (Zeit und Zufall) | ja |
| `claude-code` | Wurzel des ersten Events | ja, aber ein zweiter Ordner ist ein zweiter Eintrag |
| `openwebui` | Chat-`id` | Uploads ja; der Abruf hat eine URL und einen Schlüssel je Eintrag |
| Claude | Konversations-`uuid` | heute nur beim offiziellen Export, künftig auch beim Skript |

## Rückblick: warum Quellen Namen haben

Entschieden am 2026-11-25 mit OpenWebUI (Ordner, Schlüsseldatei, Archiv je Instanz), für alle
Formate aus Symmetrie zu den Sinks. Dazu ein nie gebauter Gedanke: über `source_name` später
Chats einer Herkunft in ein eigenes Ziel zu leiten. Da `meta` eines Events eingefroren ist, darf
die Herkunft nicht verloren gehen, wenn das Namensfeld verschwindet (Teil 3).

## Wege für das Skript

- **A: Zeit der letzten Nachricht je Chat** aus den Events. Keine Tabelle. Lädt aber je Lauf 17 von
  294 Chats unnötig, in Spine gelöschte Chats jedes Mal wieder.
- **B: der Änderungsstand, den claude.ai meldet, je Chat in einer Tabelle.** An echten Downloads:
  6 von 293 und 1 von 294, keiner unnötig.
- **C: Datum je Konto.** Braucht bei vorhandenen Chats ein Konto, das dort nicht steht.

Vorschlag: **B**.

## Teil 1: das Skript und sein Gedächtnis

```sql
CREATE TABLE IF NOT EXISTS fetched_chats (   -- im Entwurf chat_versions; der Name war vergeben
  source   TEXT NOT NULL,   -- die Quelle der Events: claude-chat
  chat_id  TEXT NOT NULL,   -- die Kennung des Anbieters
  version  TEXT NOT NULL,   -- sein Stand dort, wie das Skript ihn aufgelistet hat
  PRIMARY KEY (source, chat_id)
);
```

- Das Skript schreibt in jeden geladenen Chat ein eigenes Feld `spine` mit dem `updated_at` **der
  Liste**, dem Konto und der Organisation. Nur dieses Feld füllt die Tabelle. Der offizielle Export hat es
  nicht, also gilt ein Chat von dort nie als vollständig geladen (Anhänge fehlen ihm).
- Ein Normalizer nennt die Stände über das optionale Mitglied `versions(text)`. `ingest_path`
  schreibt sie, nachdem die Events festgeschrieben sind und bevor die Datei archiviert und
  entfernt wird. Es wird einfach überschrieben: Eine ältere Datei nach einer neueren kostet
  höchstens einen Abruf zu viel.
- Eine Datei, die Stände, aber keine Events hat (nur Chats ohne Text), wird angenommen.
- Oben im Skript: `const ALL = false;` und `const KNOWN = {…};` (eine Zeile, `json.dumps`). Geladen
  wird, was unbekannt ist oder einen anderen Stand hat. `SINCE` und `SOURCE` entfallen.
- Das Skript geht alle Organisationen des angemeldeten Kontos durch; eine, die sich nicht auflisten
  lässt, gibt eine Warnung. `window.CLAUDE_EXPORT_ORG` entfällt.
- Ein Chat, der scheitert, wird übersprungen. Nach drei in Folge fragt das Skript die Liste noch
  einmal ab und endet nur, wenn auch das scheitert, spätestens nach zehn in Folge: Sonst hielten
  drei dauerhaft kaputte Chats alle dahinter auf (Befund des Reviews). Das bis dahin Geladene wird
  immer gespeichert, je 500 Chats in einer Datei.
- Hat eine Nachricht im Feld `text` etwas stehen, aber keinen lesbaren Block, wird die Datei
  abgelehnt: Bei einem Formatwechsel gälte der Chat sonst für immer als geladen (Befund des Reviews).
- **Übergang:** einmal alles laden (etwa 18 Minuten bei 294 Chats). Alte Downloads tragen das Feld
  nicht und können die Tabelle nicht füllen.
- Größe: 21 KB bei 294 Chats, 71 KB je 1.000. Nur Kennungen und Zeiten, keine Titel.

## Teil 2: ein Eintrag für Claude

- Der Eintrag „Claude“ nimmt den offiziellen Export (`conversations-*.zip` und die von Safari
  entpackte `conversations*.json`) und die Dateien des Skripts (`claude-export*.json`). Was es ist,
  entscheidet der Inhalt, nie der Name.
- Beide Formatnamen bleiben in `NORMALIZERS` gültig, damit eine `spine.toml` von 2.1.0 weiter läuft.
  Das Formular bietet nur noch einen an. Die Option `unsupported` versteckt künftig das Skript in
  der Zeile, nicht ein Format.
- ChatGPT weist eine Claude-Datei laut ab, statt sie still liegen zu lassen, und umgekehrt.
- Die Anleitung nennt `manifest-*.json` statt `member-manifest-*.json`.

## Teil 3: Namen und Herkunft

- Das Namensfeld bleibt, freiwillig wie heute, und eine zweite Quelle desselben Formats bleibt
  möglich. Nötig ist sie nur noch beim Abruf aus einer zweiten OpenWebUI-Instanz und bei einem
  weiteren Claude-Code-Ordner. Der Hilfetext sagt, dass eine Quelle für mehrere Konten reicht.
  Grund: ChatGPT und Perplexity nennen kein Konto; dort sind zwei benannte Quellen der einzige Weg,
  Konten auseinanderzuhalten.
- Jedes neue Event behält die Herkunft in `meta`, wo die Datei sie nennt: `account_uuid` aus beiden
  Claude-Wegen, dazu `organization_uuid` aus dem Skript. Das Skript fragt das Konto mit
  `GET /api/account` ab (`uuid`). Geprüft am 2026-12-24 an einem echten Konto: Die ersten 8 Zeichen
  stimmen mit `account.uuid` des offiziellen Exports überein. Wer zwischen beiden Wegen wechselt,
  hat so in einem Chat nur einen Vermerk.
- Antwortet `/api/account` nicht wie erwartet, warnt das Skript und lädt ohne Vermerk weiter.
- Nichts wertet die Herkunft heute aus. Sie hält offen, später Ziele nach Herkunft zu wählen.

## Nicht-Ziele

- Keine Ziele nach Herkunft und keine Anzeige des Kontos.
- Kein inkrementeller Abruf für OpenWebUI, kein automatischer Abruf von claude.ai.
- Vorhandene Events bekommen keine Herkunft nachgetragen.

## Reihenfolge

Drei Commits in einem Pull Request, jeder für sich lauffähig: Teil 1, Teil 2, Teil 3.

## Tests

- Skript in Node: unbekannt, geändert, unverändert, `ALL`; ein Fehler überspringt, drei in Folge
  enden; zwei Organisationen, eine davon nicht auflistbar; Stand der Liste im Chat.
- Einlesen: Stände eingetragen, auch für gelöschte und leere Chats; abgelehnte Datei und
  offizieller Export nicht; ältere Datei nach neuerer; Abbruch zwischen Events und Ständen.
- Claude-Eintrag: Zip, entpackte JSON, Skript-Datei; ChatGPT-Datei abgelehnt und umgekehrt; eine
  `spine.toml` mit den alten Formatnamen.
- Herkunft: dasselbe Konto aus beiden Wegen; fehlendes Konto hält den Lauf nicht auf; beide Wege im
  Wechsel ergeben keine doppelten Events, und das Skript holt Chats des Exports einmal nach.
- Seite: `KNOWN` gefüllt, kaputte Datenbank ergibt `{}`, fremde Werte brechen das Skript nicht.
