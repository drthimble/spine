# Thalamus in der Seitenleiste und Feinschliff – Entwurf (kurz) und Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

Status: **Freigegeben (Nutzer, 2026-11-26: „Passt“).** Stand: `v2/develop` `c989966`.
Spec der Vorarbeit: `docs/superpowers/specs/2026-11-25-v2-thalamus-mitliefern-design.md`.

**Ziel:** Ist der Schalter `[app] thalamus` an, steht Thalamus als Eintrag in der Seitenleiste jeder
Seite; dazu die ausgewählten kleinen Befunde aus den Reviews der Vorarbeit.

## Entwurf

**Warum:** Wer Thalamus nutzt, will ihn von jeder Seite aus öffnen, nicht nur von der Übersicht
(Nutzer).

**Seitenleiste.** Bei eingeschaltetem Schalter ein Eintrag „Thalamus ↗“ (eigenes Linien-Symbol im Stil
der übrigen 16×16-Symbole in `base.html`, `title` im eingeklappten Zustand wie die anderen) nach
„Einstellungen“, `target="_blank" rel="noreferrer"`, Ziel ist die Spine-Route `GET /thalamus`:
- Schalter aus → 303 auf die Übersicht.
- Schalter an, Thalamus läuft (`running_url` liefert eine URL) → 303 auf diese URL.
- Sonst (nicht installiert, läuft nicht, antwortet nicht) → 303 auf `/#thalamus` (die Karte zeigt den
  Zustand und „Starten“).

**Warum eine Route statt der URL im Link (Claude):** Die Seitenleiste steht auf jeder Seite; die URL
einzubetten hieße, bei jedem Seitenaufruf `thalamus app --url` zu starten (bis zu 3 s). Die Seitenleiste
liest nur den Schalter aus der `spine.toml` (wie `approvals_nav` je Seite einmal liest); Thalamus wird erst
beim Klick gefragt.

**Feinschliff (ausgewählt, Nutzer: „Passt“):**
1. Doku (`docs/app.md`) und Installer-Usage (`install.sh`, `install.ps1`) sagen, dass Thalamus auch von
   Hand gestartet werden kann (`thalamus app`).
2. Windows-Hinweis in `install.ps1` (`$thalamusHint` und die Uninstall-Meldung): beenden „auf seiner Seite
   oder mit ‚Stoppen‘ auf Spines Übersicht“.
3. Die Einstellungskarte zeigt „nicht installiert“ nicht doppelt (Ablehnung beim Einschalten ohne
   Thalamus plus Info-Hinweis): ist die Ablehnung sichtbar, entfällt der Info-Hinweis.
4. `docs/app.md`: ein Satz, dass ein ungültiges `[app]` den Schalter wie „aus“ wirken lässt (Autostart,
   Karte, Seitenleiste), bis `[app]` repariert ist.
5. `spine_app/thalamus.py`: nimmt der Start unter Windows den Rückfall ohne `CREATE_BREAKAWAY_FROM_JOB`,
   schreibt er eine Warnung ins Log (`spine_app`-Logger), dass Thalamus dann mit Spine enden kann.
6. Ein Helfer für das Lesen/Anlegen von `[app]` in tomlkit (ist kein Table → `ConfigRejected.coded(
   "config.app_not_table")`), genutzt von `processing._set_batch` und dem Schalter in `settings/data.py`.
7. `Switched.outcome` in `spine_app/web/thalamus_switch.py` als
   `Literal["not_installed", "running", "stopped", "not_running", "failed"]`.
8. `tools/build_app_zip.py` `_THALAMUS_NAME` nimmt auch `name = 'thalamus'`; `docs/app.md` zeigt im
   Beispiel `--thalamus ../knowledge-proxy`.

Bewusst gelassen (selten, harmlos oder schon abgedeckt): versteckte `--quit`-Ausgabe unter Windows,
Spine bleibt nach gescheitertem Thalamus-Update bis zum erneuten Lauf aus, breites `OSError` beim
Breakaway-Rückfall, Test-Teardown/Fixture-Alias, 422 nach gespeichertem Schalter, doppeltes
`find_thalamus` beim Speichern, verlorene Fehlermeldung bei Config-Wechsel zwischen Laden und Klick,
doppelte Starts (Thalamus löst das selbst).

## Global Constraints

- Die Seitenleiste ruft Thalamus nie auf; nur `GET /thalamus` ruft `running_url` (höchstens einmal je Klick).
- Texte Deutsch und Englisch (`spine_app/i18n/{de,en}.toml`); `tests/test_app_i18n.py` muss grün bleiben.
- `install.ps1` bleibt ASCII. Windows „gebaut, nicht erprobt“.
- Volle Suite: `uv run --extra app --with pytest pytest -q`; kein Fake-Thalamus-Prozess bleibt übrig.
- Commits enden mit `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. Schalter aus: kein Eintrag in der Seitenleiste, `/thalamus` ruft Thalamus nicht auf.
2. `[app]` ungültig: kein Eintrag, kein Fehler auf jeder Seite.
3. Thalamus antwortet nicht: `/thalamus` endet nach höchstens `STATUS_TIMEOUT` auf der Übersicht.

---

### Task 1: Thalamus in der Seitenleiste

**Files:** `spine_app/web/templates/base.html` (nav :44-50), die Stelle, die `approvals_nav` als
Jinja-Global bereitstellt (`spine_app/web/__init__.py` bzw. `approvals.py`), `spine_app/web/overview.py`
(neue Route `GET /thalamus`, Endpunkt `overview.thalamus`), `spine_app/i18n/{de,en}.toml`
(`base.nav.thalamus`), `docs/app.md` (Seitenleiste/Navigation, Thalamus-Abschnitt), Tests in
`tests/test_app_web.py`.

**Interfaces:** Jinja-Global `thalamus_nav() -> bool` (Schalter an; `read_app_settings(...).thalamus`,
`False` bei Fehler). Route `thalamus()` wie im Entwurf.

- [ ] **Step 1: Failing tests:** `test_sidebar_has_no_thalamus_when_switched_off`,
  `test_sidebar_links_thalamus_when_switched_on` (Link auf `/thalamus`, `target=_blank`, auf Übersicht
  und einer Einstellungsseite; kein Aufruf von `running_url` beim Seitenaufbau),
  `test_thalamus_route_redirects_to_its_url` (Fake läuft), `test_thalamus_route_goes_to_the_card`
  (läuft nicht / nicht installiert → `/#thalamus`), `test_thalamus_route_while_switched_off`
  (→ Übersicht, kein Aufruf), `test_sidebar_with_invalid_app_table` (kein Eintrag, Seite 200).
- [ ] **Step 2:** Run `uv run --extra app --with pytest pytest tests/test_app_web.py -k "sidebar or thalamus_route" -q` → FAIL
- [ ] **Step 3:** Implementieren.
- [ ] **Step 4:** Volle Suite → PASS; im Browser gegen den Fake prüfen (eingeklappt und ausgeklappt),
  danach App und Fake beenden.
- [ ] **Step 5: Commit** `feat(app): Thalamus in the sidebar while it is switched on`

### Task 2: Feinschliff 1–8

**Files:** wie im Entwurf genannt; Tests in `tests/test_app_thalamus.py`, `tests/test_app_settings_web.py`,
`tests/test_app_zip.py`, `tests/test_installer_windows.py` (falls Texte geprüft werden).

- [ ] **Step 1: Failing tests:** Punkt 3 (`test_not_installed_shown_once_on_refusal`), Punkt 5
  (`test_breakaway_fallback_is_logged` mit `caplog`), Punkt 6 (beide Aufrufer nutzen den Helfer; bestehende
  `[app]`-Tests bleiben grün), Punkt 8 (`test_single_quoted_thalamus_name_is_a_checkout`).
- [ ] **Step 2:** Run die betroffenen Testdateien → FAIL
- [ ] **Step 3:** Implementieren (Punkte 1, 2, 4, 7 ohne eigenen Test, 7 nur Typ).
- [ ] **Step 4:** Volle Suite → PASS
- [ ] **Step 5: Commit** `fix(app): Thalamus polish from the review` (gern auch mehrere Commits)
