# Lokale App: Ziele zeigen, was sie tun, und Freigaben in der Oberfläche (Umsetzungsplan)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Status:** Entwurf vom 2026-11-15 (nachts), vom Nutzer beauftragt, aber im Einzelnen noch nicht
bestätigt. Er zieht einen Teil von Stufe E (Spec §7: „Freigaben, Team-Wikis“) vor; Team-Wikis als
Formulare bleiben draußen.

**Auftrag des Nutzers (2026-11-15):** „Das Frontend sollte auch etwas näher an die Features
kommen. Ist die Wiki eine push to main oder mergerequest Wiki, kommen alle chats rein oder nur
freigegebene. Bei Hindsight entsprechend. Und so weiter...“ Und vorher: „Was ich noch nicht sehe,
wie man dann Chats frei geben kann etc.“

**Goal:** Ein neuer Nutzer sieht je Ziel (Wiki, Hindsight-Bank), *was* hineinkommt und *wie*: direkt in
den Zweig oder als Pull-Request, alle Chats oder nur freigegebene, alle Bereiche oder nur
bestimmte. Er stellt das im Formular ein und gibt Chats in der App frei oder lehnt sie ab.

**Architecture:** Wie bisher (Spec §4, §5.2, §5.3): Die App **liest** über Kernklassen
(read-only), sie **handelt** über die CLI als Kindprozess (Job des `Runner`): `spine approve …`,
`spine reject …`. Die Lesefunktionen hinter `spine approvals` wandern aus `cli.py` in den Kern
(Spec §5.2, §6 Punkt 6: „Lesefunktionen aus cli.py herauslösen, wo eine Ansicht sie braucht“),
damit CLI und App dieselbe Liste zeigen.

**Grundlage:** `.superpowers/sdd/2026-11-15-v2-app-erster-start-nachbesserungen/feature-inventory.md`
(git-ignoriert; Bestandsaufnahme mit Zeilenverweisen) und Spec
`docs/superpowers/specs/2026-11-14-v2-lokale-app-architektur-design.md` §5.2, §5.3, §5.7, §5.11, §7.

## Global Constraints

- Kern `spine/` stdlib-only. Kern-Meldungen englisch, Oberfläche deutsch, Doku englisch.
- Die App schreibt die SSOT nie selbst: Freigeben/Ablehnen nur über `spine approve|reject … --sink
  NAME` als Job. Lesen read-only (`connect(..., readonly=True)`: kein DDL, kein PRAGMA, keine
  Schreibsperre), auch während ein CLI-Lauf schreibt.
- Jeder POST nur vom eigenen Ursprung (vorhandener Schutz, Spec §5.11). Freigaben nie über MCP.
- Ausgabe von `spine approvals` bleibt Zeichen für Zeichen gleich (vorhandene Tests).
- Gültig ist, was `load_config` annimmt; was er nicht prüft (Bereiche eines Filters gegen die
  Bereichsliste), prüft das Formular.
- Pre-v1: keine Migrations-Shims. SSOT-Schema unverändert.
- Tests: `uv run --extra app --with pytest python -m pytest -q` und `python3 -m pytest -q` grün.
- Commits mit `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Rulings dieses Entwurfs (Kosten, falls falsch)

- R1: Freigabe-Seite statt Job-und-Parsen: die Liste kommt aus einer Kernfunktion (read-only), nicht
  aus der geparsten Ausgabe von `spine approvals` (Jobs sperren „Jetzt aktualisieren“). Kosten:
  ein Kernmodul mehr.
- R2: Die Übersicht zeigt die *echte* Zahl offener Freigaben je Ziel (aus R1), nicht mehr das
  „ohne Freigabe“ des letzten Laufs (das nach dem nächsten Lauf 0 zeigt, obwohl die Chats offen
  sind). Kosten: eine Berechnung je Laden der Übersicht (messen; bei > 1 s Zwischenspeicher bis
  zum nächsten Job).
- R3: `mode` im Formular: „direkt in den Zweig“ entfernt den Schlüssel (Vorgabe `direct_write`),
  „als Pull-Request“ schreibt `mode = "pr_only"`. Kosten: ein von Hand gesetztes
  `mode = "direct_write"` verschwindet beim Speichern (gleiches Verhalten).
- R4: Bereichsfilter als Häkchen aus `areas.txt`; keins = alle Bereiche (kein `tags`); dazu
  „auch Chats ohne Bereich“ (`include_untagged`, nur mit Filter). Kosten: ein von Hand gesetzter
  Bereich, der nicht in der Liste steht, wird angezeigt und bleibt nur, wenn er angehakt bleibt.
- R5: Team-Wikis (weitere Wikis) bekommen weiterhin keine Formulare; ihre Eigenschaften werden aber
  angezeigt, und ihre Freigaben stehen auf der Freigabe-Seite. Radar bleibt aus den Einstellungen.

## Task E1: Freigabe-Liste und Vorschau als Kernfunktionen, read-only (Kern)

Dateien: `spine/approvals.py`, `spine/enrich/store.py`, neues Modul (Vorschlag
`spine/approval_view.py`), `spine/cli.py` (`_list_approvals`, `_show_chat`, `_with_manual_sink`
nutzen es), ggf. `spine/wiring.py`; Tests.

- `ApprovalStore(db, readonly=False)` und `EnrichStore(db, readonly=False)` mit read-only-Modus wie
  `EventLog`: kein DDL, kein PRAGMA; fehlt die Tabelle (alte Datei), gelten sie als leer.
- Kernfunktion(en), die für einen Sink mit `approval = "manual"` liefern, was `spine approvals`
  heute druckt: je Chat `document_id`, `source`, `last_ts`, `n_events`, `status`
  (`new`/`changed`/`approved`/`rejected`), `title`; Filter `match`, `source`, `include_decided`
  (= `--all`); dazu die Zahl der offenen. Und die Vorschau (`--show`) als Liste von Texten. Mit
  `readonly=True` schreibt nichts in die SSOT (auch kein Cursor-Store, kein Retry-Eintrag).
- Fehler als eigene Ausnahme mit den bisherigen Meldungen (`sink '<name>' has approval = "auto"
  …`, `unknown document`, `is deleted`), damit CLI und App sie zeigen.
- CLI-Ausgabe und Rückgabecodes unverändert (vorhandene Tests bleiben grün).
- Eine Hilfsfunktion „offene Freigaben je manuellem Sink“ (`{name: n_open}`) für die Übersicht;
  gemessen auf einer Instanz mit ~800 Chats (Laufzeit im Bericht).

## Task E2: Seite „Freigaben“ (App)

Dateien: `spine_app/queries/approvals.py` (neu), `spine_app/web/approvals_routes.py` (neu) oder in
`routes.py`, `templates/approvals.html` (neu), `base.html` (Navigation), `routes.py`
(`RUN_BACK`), CSS, Tests, `docs/app.md`.

- Navigation „Freigaben“ mit Zahl der offenen, nur wenn mindestens ein Sink `approval = "manual"`
  hat und die spine.toml gültig ist.
- Je manuellem Sink eine Karte: Name, Art (Wiki/Hindsight), „N offen“; Tabelle der offenen Chats:
  Häkchen, Titel, Quelle, Datum (deutsch), „neu“/„geändert“. Filterfeld (Text → `match`) und
  „auch entschiedene zeigen“. Höchstens 200 Zeilen, darüber ein Hinweis auf den Filter.
- „Ansehen“ je Chat (eigene Seite oder aufklappbar): genau der Text, den das Ziel bekäme
  (Vorschau aus E1), mit Kopier-Knopf; dort „Freigeben“ / „Ablehnen“.
- „Ausgewählte freigeben“ / „Ausgewählte ablehnen“ starten `spine approve|reject <ids> --sink
  <name>` als Job (höchstens 200 IDs je Job); Ausgabe im Laufbereich der Seite, danach lädt die
  Seite neu. Ablehnen sagt vorher, was es tut („entfernt den Chat aus diesem Ziel; ändert er sich,
  wird er wieder gefragt“) – als Hinweistext am Knopf, kein Dialog.
- Gesperrt, solange ein Job läuft (wie „Prüfen“).
- Hilfe oben: was eine Freigabe bindet (die Chat-Inhalte: ein gewachsener Chat wird wieder
  gefragt; eine korrigierte Zusammenfassung geht ohne neue Freigabe weiter), Spec §5.7.

## Task E3: Ziele zeigen, was sie tun (App, nur lesen)

Dateien: `spine_app/queries/overview.py`, `spine_app/queries/settings.py`, `overview.html`,
`settings.html`, Tests, `docs/app.md`.

- Übersicht „Ziele“: je Sink Chips: Wiki „direkt nach <branch>“ / „Pull-Request“; „alle Chats“ /
  „nur freigegebene · N offen“ (Link auf Freigaben); „Bereiche: a, b (+ ohne Bereich)“ oder nichts
  bei allen; Hindsight zusätzlich „ganze Chats“/„Zusammenfassungen“.
- Übersicht „Letzter Lauf“: je Wiki das Ergebnis der Veröffentlichung aus `finish`: „nach <branch>
  gepusht“, „Pull-Request“ als Link (mit „(Zweig geschützt)“ bei `fallback`), `publish_error` rot,
  `page_failures` als „N Seiten gescheitert“ rot. „ohne Freigabe“ aus dem Lauf entfällt (R2).
- Einstellungen: dieselben Chips an der Wiki-Karte, an jeder weiteren Wiki und an jeder Bank.

## Task E4: Formulare: Veröffentlichen, Freigabe, Bereiche (App)

Dateien: `spine_app/web/settings_routes.py`, `spine_app/queries/settings.py`, `settings.html`,
Tests, `docs/app.md`.

- Wiki-Formular: „Veröffentlichen: direkt in den Zweig / als Pull-Request“ (R3; Pull-Request
  braucht ein Token, prüft der Kern), „Freigabe: automatisch / durch mich“ (`approval`; Umbenennen
  eines manuellen Ziels bleibt gesperrt wie bei Hindsight), „Bereiche“ (R4).
- Hindsight-Formular: „Bereiche“ (R4).
- Formularseitige Prüfung: angehakte Bereiche müssen in der Bereichsliste stehen; ohne gültige
  Bereichsliste ist der Filter gesperrt (Hinweis auf „Bereiche“).
- Je Feld ein Satz Hilfe: was „durch mich“ bedeutet (Freigabe-Seite), was ein Pull-Request
  bedeutet (Merge in Forgejo durch dich oder das Team), was der Filter tut (nur Chats mit diesen
  Bereichen; bereits Übertragenes bleibt).

## Task E5: Doku und Spec-Nachtrag

- `docs/app.md`: Freigaben, Chips, neue Formularfelder; Abschnitt „Everything else: the CLI“
  ohne Freigaben.
- Spec-Nachtrag (deutsch) an `docs/superpowers/specs/2026-11-14-v2-lokale-app-architektur-design.md`
  oder als eigener Nachtrag: was aus Stufe E vorgezogen ist, R1–R5, „vom Nutzer zu bestätigen“.
