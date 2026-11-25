# Thalamus mit Spine ausliefern und aus der App starten: Entwurf (kurz)

Status: **Freigegeben (2026-11-25).**
Stand: Spine `v2/develop` `2368732`, Thalamus (vormals knowledge-proxy) `v2/develop` `d3c1c85`.

## Warum

Jede Person, die Spine installiert, soll einen lokalen Thalamus haben können: Claude Desktop und Claude
Code lesen damit ihre Wikis und Banken, und er ist ein Labor für Quellen, `purpose` und Trust. Ob jemand
ihn nutzt, ist offen. Vorlage: `2026-11-24-v2-proxy-kompatibilitaet-design.md` §5.1 (Weg C: eigene
Oberfläche des Proxys, die App installiert, startet und verlinkt). Thalamus hat seine Seite gebaut;
in Spine fehlt beides, Auslieferung und Karte.

## Entschieden

1. **Der Installer installiert immer beide** (Nutzer, 2026-11-25). Verworfen: das Wheel nur beilegen und
   über die Karte installieren (zwei Installationswege, uv-Aufrufe in der App) und ein Paketverzeichnis
   (Thalamus müsste veröffentlicht werden, Versionen könnten auseinanderlaufen).
2. **Der Vertrag ist der Aufruf** (Thalamus-Spec `2026-11-25-v2-oberflaeche-config-design.md` §5.10):
   - starten: `thalamus app --include <spine.toml> --no-browser`
   - läuft er und wo: `thalamus app --url` (Exit 0 und die Start-URL auf stdout; Exit 1: läuft nicht)
   - stoppen: `thalamus app --quit`

   Spine kennt die Config von Thalamus nicht und schreibt sie nie.

## Entwurf

**Zip (`tools/build_app_zip.py`).** Neues Pflicht-Argument `--thalamus PATH`, ein Checkout des
Thalamus-Repos; daraus baut das Skript mit `uv build` (erst sdist, dann Wheel) das Wheel `thalamus-<v>-py3-none-any.whl`
und legt es neben das Spine-Wheel. Fehlt das Argument oder ist es kein Thalamus-Checkout, bricht der
Bau ab (kein Zip ohne Thalamus). `README.txt` nennt beide Versionen.

**Installer (`install.sh`, `install.ps1`, `install.cmd`).** Genau ein Thalamus-Wheel muss neben dem
Skript liegen, wie beim Spine-Wheel. Installieren und Aktualisieren:
- vorher einen laufenden Thalamus beenden (`thalamus app --quit`, falls installiert; ein Fehler dabei
  hält nicht auf), wie heute den laufenden Spine;
- `uv tool install --force --python 3.14` mit `UV_PYTHON_PREFERENCE=only-managed`, wie für Spine, in eine
  eigene Umgebung;
- keine Verknüpfung, kein Autostart: Thalamus startet nur über die Karte oder von Hand.

Deinstallieren entfernt auch das Werkzeug (`uv tool uninstall thalamus`); sein Instanz-Ordner bleibt, wie
der von Spine.

**Schalter in den Einstellungen** (Nutzer, 2026-11-25): `[app] thalamus = true|false` in der `spine.toml`
(der Abschnitt `[app]` gehört der App, der Kern prüft nur, dass er eine Tabelle ist), in der App ein
Schalter „Thalamus“ mit einem Satz, wozu er dient. Vorgabe: aus.
- **An:** Die App startet Thalamus bei ihrem eigenen Start mit, falls er nicht schon läuft, und gleich
  beim Einschalten. Die Karte erscheint auf der Übersicht.
- **Aus:** Die App stoppt Thalamus (`--quit`); die Karte verschwindet.
- **Nicht installiert** (Entwickler-Installation): Schalter ausgegraut, mit Hinweis.

**Karte „Agenten-Zugang“ auf der Übersicht**, nur bei eingeschaltetem Schalter (neben „Quellen“ und
„Ziele“, `overview.html`):

```
┌ Agenten-Zugang ─────────────────────────────────────────────┐
│ Thalamus läuft · Claude Desktop und Claude Code lesen damit  │
│ deine Wikis und Banken.                                      │
│ [Thalamus öffnen ↗]   [Stoppen]                              │
└──────────────────────────────────────────────────────────────┘
```

- Zustände: **läuft nicht** (etwa abgestürzt; Knopf „Starten“), **läuft** („Thalamus öffnen“ als Link mit `target="_blank"` auf die URL aus
  `--url`, Knopf „Stoppen“). Ein Fehler beim Starten oder Stoppen erscheint in der Karte mit der Ausgabe
  von Thalamus.
- Der Zustand wird beim Laden der Übersicht einmal mit `thalamus app --url` gelesen (kurzes Timeout).
- Starten (beim Start der App, beim Einschalten, über den Knopf) startet `thalamus app --include <spine.toml> --no-browser` **losgelöst** (eigene Sitzung bzw.
  Prozessgruppe, Ausgabe in `logs/` der Spine-Instanz) und wartet, bis `--url` Exit 0 gibt oder eine
  Grenze abläuft; dann zeigt die Karte „läuft“.
- **Beenden von Spine beendet Thalamus nicht** (Agenten nutzen ihn auch bei geschlossener App); nach einem
  Neustart des Rechners startet er wieder mit Spine.
- Die App findet `thalamus` neben ihrem eigenen Programm (uv legt beide in denselben Ordner); aus dem
  App-Bundle heraus fehlt dieser Ordner oft im `PATH`. Eine Entwickler-Installation ohne Thalamus zeigt
  „nicht installiert“.
- Texte Deutsch und Englisch in `spine_app/i18n/{de,en}.toml`.

**Windows** gehört dazu (Installer-Teil in `install.ps1`, losgelöster Start mit den Windows-Flags) und
gilt wie Thalamus selbst als „gebaut, nicht erprobt“, bis ein Tester unter Windows es im Prototypen-Lauf
testet.

## Claudes Entscheidungen (zum Prüfen)

- Schalter-Vorgabe aus; die Karte nur bei eingeschaltetem Schalter.
- `--thalamus` Pflicht beim Zip-Bau, kein Zip ohne Thalamus.
- Thalamus läuft nach dem Beenden von Spine weiter.
- Keine eigene Verknüpfung und kein Autostart mit dem Betriebssystem für Thalamus.

## Offen

- **Name des Pakets: Dr.Thimble** (Nutzer, 2026-11-25, in der Sitzung „Namensfindung“), voll „Dr. Thaddeus
  C. Thimble's Marvellous Remembering Engine“. Anzeigename mit Punkt; Dateinamen ohne Punkt
  (`DrThimble.app`, `DrThimble-<version>.zip`, Verknüpfung `DrThimble`), Bezeichner `drthimble`. Spine
  und Thalamus behalten Namen und Icons. Icon „der Gentleman“: `icon/drthimble_logo.py` erzeugt
  `icon/drthimble-logo.svg` (Minze) und `icon/drthimble-logo-violet.svg`. Das Umbenennen von Zip,
  Installer, Verknüpfung und App-Bundle ist ein eigener Schritt; bis dahin heißt das Zip weiter
  `spine-app-<version>.zip`.
- **Später (Notiz des Nutzers):** Installer und Icon aus knowledge-pipeline in ein eigenes
  DrThimble-Projekt auslagern.

## Nicht Teil davon

Thalamus' eigene Doku (Plan 17), der Umbau auf dem Mini, Login im Container.
