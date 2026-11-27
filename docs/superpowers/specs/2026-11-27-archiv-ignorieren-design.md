# Rohdaten-Archiv: eine Liste von Dateien, die nie archiviert werden

## Warum

Spine V2s erster Lauf auf dem Mac Mini (2026-11-27) archivierte aus dem per rsync kopierten
Claude-Code-Ordner eine `.DS_Store` (und ein 67-MB-Zip). Finder legt `.DS_Store` immer wieder
an; jede Änderung wird im Archiv eine weitere datierte Version (`.DS_Store.<Zeit>.xz`), und das
Archiv löscht nie. Gewünscht: eine Config-Zeile mit Dateien, die das Archiv ignoriert, mit den
üblichen Junk-Dateien von macOS, Windows und Linux darin.

## Ziele

- `[archive] ignore = [...]`: Glob-Muster, verglichen mit dem Namen einer Datei oder eines
  Ordners (nicht dem Pfad), ohne Unterschied von Groß-/Kleinschreibung. Ein passender Ordner
  wird ganz übersprungen.
- Die Liste ist sichtbar: keine eingebaute Standardliste im Code. Ohne `ignore` wird nichts
  ignoriert (wie bisher). Die Junk-Liste steht ausgeschrieben in `spine.toml.example`.
- Die App zeigt die Zeile auf der Karte „Rohdaten archivieren“ als Textfeld (ein Muster pro
  Zeile), dort wird sie erweitert oder gekürzt. Schaltet die App das Archiv neu ein, schreibt
  sie `[archive]` mit der Junk-Liste.
- Config-Prüfung mit klaren Fehlern: keine Liste, ein Eintrag kein Text, leer, oder mit `/`
  bzw. `\` (nur Namen).

## Nicht-Ziele

- Was das Archiv schon hat, bleibt (Spine löscht im Archiv nie); die Doku sagt, wie man alten
  Junk von Hand entfernt.
- Uploads (`Archive.keep`, `keep_latest`) bekommen die Liste nicht: ein Lauf liest nur Namen,
  die zum Muster des Formats passen, eine `.DS_Store` erreicht das Archiv dort nie; eine
  ausdrücklich `spine ingest <datei>` gegebene Datei soll archiviert werden.
- Kein Zähler, keine Ausgabezeile für übersprungene Dateien.
- Bestehende `[archive]`-Tabellen (der Mini) bekommen die Liste nicht von selbst.

## Ansätze

- **Liste in der Config, ausgeschrieben (gewählt, Wunsch des Nutzers):** jeder sieht, was
  ignoriert wird, und kann es ändern; ein Schlüssel, keine versteckte Logik.
- Eingebaute Standardliste, `ignore` ergänzt (abschaltbar oder nicht): verworfen, die Liste
  wäre unsichtbar.
- Ignorieren auch in `keep`: verworfen, dort kommt kein Junk an (siehe Nicht-Ziele).

## Entwurf

- `ArchiveConfig.ignore: tuple[str, ...] = ()`; `_parse_archive` prüft (neue Fehlercodes,
  Texte de/en).
- `Archive(root, level, ignore=())`; `_walk` lässt Dateien und Ordner aus, deren Name
  (casefold) zu einem Muster (casefold, `fnmatch.fnmatchcase`) passt. `n_files` zählt sie nicht.
- `spine/cli.py` reicht `cfg.archive.ignore` durch.
- App: `ARCHIVE_IGNORE` (die Junk-Liste) in `spine_app/web/settings/sources.py`, beim Neu-
  Einschalten geschrieben; Textfeld `ignore` (Textarea, eine Zeile pro Muster, Leerzeilen
  und Ränder weg) speichert `ignore` in die bestehende Tabelle, leer entfernt den Schlüssel.
  Die Query liest `ignore` für die Anzeige.
- Junk-Liste: macOS `.DS_Store`, `._*`, `.AppleDouble`, `.Spotlight-V100`, `.Trashes`,
  `.fseventsd`, `.TemporaryItems`, `.DocumentRevisions-V100`, `__MACOSX`; Windows
  `Thumbs.db`, `ehthumbs.db`, `desktop.ini`, `$RECYCLE.BIN`; Linux `.directory`, `.Trash-*`,
  `*~`, `.nfs*`.
- Doku: `docs/sources.md` (Abschnitt Archiv), `docs/app-settings.md` (Karte),
  `spine.toml.example`; Release: nächste freie rc nach Merge von `v2/develop`, `uv lock`.
