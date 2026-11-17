# Quellen-Karte für neue Nutzer (kurzes Design)

Stand 2026-11-17. Kleine Änderung an der App (Einstellungen › Quellen) und an den Normalizern der
Altformate.

## Warum

Die Karte irritiert. Das Pfad-Feld braucht fast niemand: Der offizielle claude.ai-Export, die
Konsole und später OpenWebUI kommen über Uploads oder eine API, nur Claude Code liest am Ort, und
das auch nur abweichend vom Standard. Die Konsole steht vor dem offiziellen Export, obwohl sie der
zweite Weg ist, und der Hinweis aufs Skript im Repository hilft einem neuen Nutzer nicht. Die
Altformate stehen im Dropdown, aber nirgends in der Hilfe. Zielgruppe sind Nutzer ohne Vorwissen.

## Ansätze

- (a) Jedes Format nimmt immer seinen Vorschlag, Abweichungen nur von Hand in der `spine.toml`.
  Am einfachsten, aber ein abweichender Claude-Code-Ordner geht nur in der Datei.
- **(b) gewählt:** Der Vorschlag gilt, nur bei Claude Code klappt „Anderer Ordner…“ ein Feld auf.
- (c) Ein nativer Ordner-Dialog: Der Browser liefert keinen echten Pfad, also müsste der lokale
  Server den Dialog des Systems öffnen (`osascript`, PowerShell), Code je Betriebssystem, der
  Dialog landet gern hinter dem Browser. Verworfen.

## Design

- **Keine Pfade für Upload-Formate.** Jedes Format außer Claude Code liest aus seinem Ordner der
  Instanz, `knowledge/<format>` (angelegt beim Speichern), und bekommt Dateien nur per Upload. Die
  Dateien dort sind nur temporär: Nach dem Einlesen sind sie weg. Darum zeigt die Zeile einer
  solchen Quelle **keinen Ordner** mehr, nur den Namen, wartende Dateien als Chip und die Knöpfe.
- **Claude Code** liest am Ort. Das Formular schlägt den Standardpfad vor (mit
  `CLAUDE_CONFIG_DIR`, wie heute); „Anderer Ordner…“ (`<details>`, ohne JavaScript) zeigt ein
  Feld, vorbelegt mit dem Standardpfad. Die Zeile zeigt den Pfad, weil er hier etwas bedeutet.
- **Dropdown mit lesbaren Namen**, in dieser Reihenfolge, vorausgewählt das erste:
  „claude.ai – offizieller Export“ (`claude-chat-export`), „claude.ai – Konsole (mit Anhängen)“
  (`claude-chat`), „Claude Code“ (`claude-code`), dann eine Gruppe „Ältere Formate“ mit
  „ChatGPT“, „Perplexity“, „Hermes“. Die Zeilen der Karte und ihr Kopf nennen dieselben Namen.
  Ein Test sorgt dafür, dass jedes Format des Kerns (`NORMALIZERS`) einen Namen in der App hat;
  ein neuer Normalizer ohne Namen lässt die Tests scheitern, statt im Dropdown zu fehlen.
- **Ein Upload-Format nur einmal.** Ohne Pfad wären zwei Einträge desselben Upload-Formats gleich;
  das Formular lehnt den zweiten ab („… ist schon eingetragen.“). Claude Code darf mehrfach
  (verschiedene Ordner).
- **Altformate löschen nach dem Einlesen** wie claude.ai (`consume = True` für `chatgpt`,
  `perplexity`, `hermes`). Der Nutzer hat Backups; Einträge, die auf Originalordner zeigen, gelten
  damit als Upload-Ordner (in der Doku gesagt).
- **Die Hilfe** nennt die Wege in dieser Reihenfolge: offizieller Export (Menüpfad, Manifest,
  Zips), Konsole als zweiter Weg (wofür: Anhänge), Claude Code, dann je eine Zeile für ChatGPT
  (`conversations.json` aus dem Zip der E-Mail), Perplexity (`.md` je Chat; ohne Zeitstempel gilt
  der Zeitpunkt des Einlesens), Hermes (`session_export*.jsonl`) und den Satz, dass diese Formate
  wahrscheinlich wegfallen.
- **Skript zum Kopieren.** `tools/claude_chat_export.js` zieht ins App-Paket (einzige Kopie, als
  Paketdaten im Wheel); Doku und Repository verweisen dorthin. In der Zeile einer Konsolen-Quelle
  klappt „Skript zum Kopieren“ (`<details>`) ein schreibgeschütztes Textfeld mit dem Skript auf und
  einen Knopf „Kopieren“ (wenige Zeilen JavaScript, Clipboard-API; ohne JavaScript markiert man
  den Text von Hand).
- **Bestehende Einträge** mit eigenem Pfad in der `spine.toml` lesen weiter von dort; ihre Zeile
  zeigt dann den Pfad, weil er nicht der Ordner der Instanz ist.
- Nebenbei: der veraltete Kommentar an `ClaudeChatNormalizer.files_glob`.

## Nicht jetzt

- Ein nativer Ordner-Dialog.
- Zips der Altformate direkt annehmen (ChatGPT-Zip); der Nutzer packt `conversations.json` aus.
- **Für den Hinterkopf:** eine Einstellung, alle Rohdateien zu behalten (auch künftige
  OpenWebUI-Daten 1:1 als Textdateien), mit möglichst wenig doppelten Daten und stark gepackt;
  alte Claude-Code-Sitzungen belegen heute schon mehrere GB.

## Dem Plan überlassen

Wo die lesbaren Namen stehen (App, nicht Kern), wie das Skript als Paketdaten ins Wheel kommt, die
genauen deutschen Texte im Stil der übrigen Karte, Tests.
