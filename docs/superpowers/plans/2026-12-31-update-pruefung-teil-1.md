# Neue Versionen prüfen und anzeigen (Teil 1): Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Spine sagt auf der Übersicht Bescheid, wenn ein neues Zip von Dr.Thimble veröffentlicht ist, und verlinkt den Download. Der Link bleibt in Teil 2 der Ersatz, wenn der Update-Knopf nicht möglich ist.

**Architecture:** Ein Modul ohne Flask (`spine_app/release_check.py`) fragt GitHub, merkt sich das Ergebnis in `updates/check.json` und entscheidet, wann wieder gefragt wird. Ein kleines Web-Modul (`spine_app/web/release.py`) liefert die Karte. Die Übersicht zeigt das Gemerkte sofort und lädt nur dann per htmx nach, wenn eine Prüfung fällig ist.

**Tech Stack:** Python ≥ 3.14, nur Standardbibliothek (`urllib`), Flask, Jinja, htmx, pytest, ruff.

**Spec:** [2026-12-31-update-pruefung-design.md](../specs/2026-12-31-update-pruefung-design.md), Abschnitte „Prüfen“, „Was man sieht“ und „Reihenfolge“, Punkt 1. Update, Helfer und Sicherung stehen in [Teil 2](2026-12-31-update-pruefung-teil-2.md). **Beide Teile werden nur zusammen veröffentlicht**, sonst müssten alle zweimal von Hand installieren.

## Global Constraints

- Adresse: `https://api.github.com/repos/drthimble/drthimble/releases/latest`; Timeout 10 Sekunden; `User-Agent: drthimble`, ohne Version; Weiterleitungen nur auf https.
- Wieder fällig nach 24 Stunden, nach einem Fehlschlag nach 1 Stunde. Kein Timer.
- Tag genau `build-<build>`, Datei genau `DrThimble-<build>.zip`; `<build>` nach `[0-9]{2}[a-l][0-9]{2}[a-x][0-5][0-9]`.
- Neu heißt: Build des Releases als Text größer als der installierte.
- Ohne installierten Build keine Prüfung, keine Karte, kein Schalter. Dasselbe gilt für einen Entwickler-Build (`26l30o26.dev`, Task 5).
- `[app] update_check`, Standard `true`. In die Datei kommt nur `false`; eingeschaltet verschwindet der Schlüssel. Ein unbrauchbares `[app]` zählt als aus.
- Ein Fehler der Prüfung steht nur in den Einstellungen, nie auf der Übersicht.
- Kein Test spricht mit dem Internet.
- Code, Doku, Changelog auf Englisch, Zeilen bis 100 Zeichen; jeder Text der Oberfläche in `en.toml` und `de.toml`. Keine privaten Beispiele: Das Repo wird öffentlich gespiegelt.
- Tests: `uv run --extra app pytest -q`; Stil: `uvx ruff check`. Kein Push ohne das Ja des Nutzers.

## Review Focus

1. Die Uhr wurde zurückgestellt, die letzte Prüfung liegt in der Zukunft: Es wird wieder geprüft, nicht erst in Monaten (Task 1).
2. Ein Hotelnetz antwortet mit Status 200 und einer Anmeldeseite: kein Hinweis, kein Absturz, neuer Versuch nach einer Stunde (Task 1).
3. `check.json` ist leer oder beschädigt: gilt wie nie geprüft (Task 1).
4. Zwei Tabs öffnen die Übersicht zugleich: eine Anfrage, nicht zwei (Task 1).
5. Ein bekannter Hinweis, dann kein Netz: Der Hinweis bleibt stehen (Task 1 und 3).

## Dateien

| Datei | Aufgabe |
|---|---|
| `spine_app/release_check.py` (neu) | Anfragen, merken, fällig, neuer; ohne Flask |
| `spine_app/web/release.py` (neu) | Was die Seiten davon zeigen, `GET /release` |
| `spine_app/web/templates/_release.html` (neu) | Karte der Übersicht |
| `spine_app/names.py` | `updates_dir`, `PRIVATE` |
| `spine_app/app_table.py` | `update_check` |
| `spine_app/web/overview.py`, `overview.html`, `static/app.css` | Karte in voller Breite und Nachladen |
| `spine_app/web/settings/__init__.py`, `data.py`, `_settings_data.html` | Karte „Neue Versionen“ |

---

### Task 1: Prüfen und merken

**Files:**
- Create: `spine_app/release_check.py`
- Modify: `spine_app/names.py`
- Test: `tests/test_app_release_check.py` (neu), `tests/test_app_instance.py`

**Interfaces:**
- Produces, in `spine_app/names.py`: `OwnPaths.updates_dir -> Path` (`home / "updates"`); `"updates"` in `PRIVATE`.
- Produces, in `spine_app/release_check.py`:
  - `LATEST_URL`, `TIMEOUT = 10.0`, `EVERY = timedelta(hours=24)`, `RETRY = timedelta(hours=1)`
  - `@dataclass(frozen=True) Release(build: str, notes: str, sha256: str | None = None, size: int = 0)` mit den Properties `url` (Seite) und `zip_url` (Download); `sha256` und `size` braucht Teil 2
  - `@dataclass(frozen=True) CheckState(checked_at: datetime | None = None, release: Release | None = None, error: str | None = None, detail: str = "")`; `error` ist `"unreachable"` oder `"answer"`
  - `class CheckError(Exception)` mit `kind: str` und `detail: str`
  - `parse_release(body: bytes) -> Release`
  - `fetch_latest(urlopen=None) -> Release`
  - `read_state(folder: Path) -> CheckState`
  - `due(state: CheckState, now: datetime) -> bool`
  - `newer(state: CheckState, build: str | None) -> Release | None`
  - `refresh(folder: Path, *, force: bool = False, now: datetime | None = None, fetch=fetch_latest) -> CheckState`

- [ ] **Step 1: Tests für die Antwort schreiben**

```python
NOW = datetime(2027, 1, 14, 12, 0, tzinfo=UTC)


def answer(build="27a14p20", **changes) -> bytes:
    data = {"tag_name": f"build-{build}",
            "body": "Finds more.\r\n\r\nHolds [Spine 2.4.0](https://example.com).",
            "assets": [{"name": f"DrThimble-{build}.zip", "size": 2235242,
                        "digest": "sha256:" + "ab" * 32}, {"name": "SHA256SUMS"}]}
    return json.dumps({**data, **changes}).encode()


def test_a_release_is_its_build_and_the_first_paragraph():
    release = parse_release(answer())
    assert release == Release("27a14p20", "Finds more.", "ab" * 32, 2235242)
    assert release.zip_url == ("https://github.com/drthimble/drthimble/releases/download/"
                               "build-27a14p20/DrThimble-27a14p20.zip")
    assert release.url == "https://github.com/drthimble/drthimble/releases/tag/build-27a14p20"
    assert parse_release(answer(body=None)).notes == ""


@pytest.mark.parametrize("digest", [None, "", "md5:abcd", "sha256:short", 7])
def test_a_release_without_a_usable_digest_is_still_told(digest):
    # Part 2 offers no update then, only the download.
    asset = {"name": "DrThimble-27a14p20.zip", "size": 1, "digest": digest}
    assert parse_release(answer(assets=[asset])).sha256 is None


@pytest.mark.parametrize("body", [
    b"<html>Sign in to the hotel's wifi</html>", b"", b"[]", b"\xff",
    answer(tag_name="v2.4.0"), answer(tag_name=None), answer(tag_name="build-27a14p20/../x"),
    answer(assets=[]), answer(assets=None), answer(assets=[{"name": "DrThimble-27a14p21.zip"}])])
def test_an_answer_that_is_no_release_of_ours_is_an_error(body):
    with pytest.raises(CheckError) as failed:
        parse_release(body)
    assert failed.value.kind == "answer"


def test_the_request_tells_nothing_about_the_user():
    asked = []

    def urlopen(request, timeout):
        asked.append((request, timeout))
        return io.BytesIO(answer())

    assert fetch_latest(urlopen).build == "27a14p20"
    [(request, timeout)] = asked
    assert request.full_url == LATEST_URL and timeout == 10.0
    assert dict(request.header_items()) == {"Accept": "application/vnd.github+json",
                                            "User-agent": "drthimble"}


@pytest.mark.parametrize("failure", [
    URLError("no route"), TimeoutError("timed out"), http.client.IncompleteRead(b""),
    HTTPError(LATEST_URL, 403, "rate limit exceeded", None, None)])
def test_a_request_that_fails_is_unreachable(failure):
    def urlopen(request, timeout):
        raise failure

    with pytest.raises(CheckError) as failed:
        fetch_latest(urlopen)
    assert failed.value.kind == "unreachable" and failed.value.detail


def test_a_redirect_leaves_https_never():
    request = urllib.request.Request(LATEST_URL)
    with pytest.raises(URLError):
        HttpsOnly().redirect_request(request, None, 302, "Found", {}, "http://example.com/")
    assert HttpsOnly().redirect_request(request, None, 302, "Found", {}, "https://example.com/")
```

- [ ] **Step 2: Tests für Merken und Fälligkeit schreiben**

```python
def fails(kind="unreachable"):
    def fetch():
        raise CheckError(kind, "no route")
    return fetch


def never():
    raise AssertionError("asked")


def test_a_check_is_kept_for_a_day(tmp_path):
    folder = tmp_path / "updates"
    assert read_state(folder) == CheckState() and not folder.exists()
    found = refresh(folder, now=NOW, fetch=lambda: Release("27a14p20", "Finds more."))
    assert found == CheckState(NOW, Release("27a14p20", "Finds more."))
    assert read_state(folder) == found
    assert refresh(folder, now=NOW + timedelta(hours=23), fetch=never) == found
    assert not due(found, NOW + timedelta(hours=23)) and due(found, NOW + timedelta(hours=24))
    later = refresh(folder, now=NOW, force=True, fetch=lambda: Release("27a15p20", ""))
    assert later.release.build == "27a15p20"


def test_a_failed_check_waits_an_hour_and_keeps_what_is_known(tmp_path):
    refresh(tmp_path, now=NOW, fetch=lambda: Release("27a14p20", ""))
    day = NOW + timedelta(days=1)
    failed = refresh(tmp_path, now=day, fetch=fails())
    assert failed == CheckState(day, Release("27a14p20", ""), "unreachable", "no route")
    assert not due(failed, day + timedelta(minutes=59)) and due(failed, day + timedelta(hours=1))


def test_a_check_from_the_future_is_due():
    assert due(CheckState(NOW + timedelta(days=90)), NOW)


@pytest.mark.parametrize("text", ["", "[]", "{", '{"checked_at": 3}', '{"checked_at": "soon"}',
                                  '{"checked_at": "2027-01-14T12:00:00"}',
                                  '{"checked_at": "2027-01-14T12:00:00+00:00", "build": "x"}'])
def test_a_broken_file_counts_as_never_checked(tmp_path, text):
    (tmp_path / "check.json").write_text(text, encoding="utf-8")
    assert read_state(tmp_path) == CheckState()


def test_a_folder_that_cannot_be_written_does_not_stop_the_check(tmp_path):
    (tmp_path / "updates").write_text("a file", encoding="utf-8")
    state = refresh(tmp_path / "updates", now=NOW, fetch=lambda: Release("27a14p20", ""))
    assert state.release.build == "27a14p20"


def test_two_tabs_ask_once(tmp_path):
    asked = []

    def slow():
        asked.append(1)
        time.sleep(0.2)
        return Release("27a14p20", "")

    with ThreadPoolExecutor(2) as pool:
        states = list(pool.map(lambda _: refresh(tmp_path, now=NOW, fetch=slow), range(2)))
    assert len(asked) == 1 and states[0] == states[1]


@pytest.mark.parametrize("build, found", [("26l30o11", True), ("27a14p20", False),
                                          ("27a14p21", False), (None, False)])
def test_newer_compares_the_builds(build, found):
    state = CheckState(NOW, Release("27a14p20", ""))
    assert (newer(state, build) is not None) is found
    assert newer(CheckState(), build) is None
```

In `tests/test_app_instance.py`: Ein Ordner `updates` mit Rechten für andere verliert sie beim nächsten `open_instance` (nur POSIX), wie die übrigen Einträge von `PRIVATE`.

- [ ] **Step 3: Tests laufen lassen**

Run: `uv run --extra app pytest -q tests/test_app_release_check.py tests/test_app_instance.py`
Expected: FAIL, `ModuleNotFoundError: spine_app.release_check`.

- [ ] **Step 4: Umsetzen**

- `HttpsOnly(urllib.request.HTTPRedirectHandler)`: `redirect_request` wirft `URLError`, wenn das Ziel nicht mit `https://` beginnt. `fetch_latest` ohne Argument nimmt `build_opener(HttpsOnly).open`.
- Höchstens 1 MiB der Antwort lesen. Den Grund eines Fehlers wie `spine.probe` bilden (`exc_text`), bei `HTTPError` `HTTP <code>`.
- `notes`: Zeilenenden vereinheitlichen, erster Absatz, höchstens 500 Zeichen. `url` und `zip_url` baut `Release` selbst aus dem Build; keine Adresse der Antwort wird benutzt.
- `check.json` ist flach: `checked_at` (ISO mit Zone), `build`, `notes`, `sha256`, `size`, `error`, `detail`. Schreiben mit `config_edit.write_text_file`, Ordner mit Modus 0o700. Ein Schreibfehler geht als Warnung ins Log.
- `refresh` hält eine Sperre des Moduls und liest den Stand darin neu, bevor es über `due` entscheidet. Bei `CheckError` bleibt `release` aus dem alten Stand.

- [ ] **Step 5: Tests laufen lassen**

Run: `uv run --extra app pytest -q tests/test_app_release_check.py tests/test_app_instance.py && uvx ruff check`
Expected: PASS

- [ ] **Step 6: Commit** `feat(app): ask GitHub for the latest Dr.Thimble, at most once a day`

---

### Task 2: Der Schalter `[app] update_check`

**Files:**
- Modify: `spine_app/app_table.py`, `spine.toml.example`
- Test: `tests/test_app_instance.py`, `tests/test_app_settings_web.py`

**Interfaces:**
- Produces: `AppSettings.update_check: bool = True`; Schlüssel in `_SHOWN_APP_KEYS`.

- [ ] **Step 1: Tests schreiben und anpassen**

In `tests/test_app_instance.py`, neben den Tests von `[app]`:

```python
def test_update_check_is_on_unless_switched_off():
    assert app_settings_of({}).update_check is True
    assert app_settings_of({"app": {"update_check": False}}).update_check is False
    assert "update_check" in app_settings_of({"app": {"update_check": "no"}}).error
```

In `tests/test_app_settings_web.py` und `tests/test_app_instance.py` enden die Listen gültiger Schlüssel jetzt auf `summary_versions, thalamus, update_check`.

- [ ] **Step 2: Tests laufen lassen**

Run: `uv run --extra app pytest -q tests/test_app_instance.py tests/test_app_settings_web.py`
Expected: FAIL, `AppSettings` hat kein `update_check`.

- [ ] **Step 3: Umsetzen**

Die Prüfung der Schalter in `app_settings_of` nimmt den Schlüssel mit seinem Standard `True` auf. In `spine.toml.example` nach `colliculus`:

```toml
# update_check = true                     # ask GitHub once a day for a new Dr.Thimble (default true)
```

- [ ] **Step 4: Tests laufen lassen**

Run: wie Step 2, dazu `tests/test_template.py`
Expected: PASS

- [ ] **Step 5: Commit** `feat(app): [app] update_check switches the check for new versions off`

---

### Task 3: Der Hinweis auf der Übersicht

**Files:**
- Create: `spine_app/web/release.py`, `spine_app/web/templates/_release.html`
- Modify: `spine_app/web/__init__.py` (Blueprint), `spine_app/web/overview.py` (`_overview`), `spine_app/web/templates/overview.html`, `spine_app/i18n/en.toml`, `spine_app/i18n/de.toml`
- Test: `tests/test_app_release.py` (neu)

**Interfaces:**
- Consumes: alles aus Task 1, `AppSettings.update_check`.
- Produces, in `spine_app/web/release.py`:
  - `installed_build() -> str | None` (über `installed_version`, `split_version`); `None` auch, wenn der Build nicht genau die Form eines veröffentlichten hat (`26l30o26.dev`)
  - `check_enabled() -> bool`: `[app]` ist brauchbar und `update_check` an
  - `release_card() -> dict | None` mit `installed: str`, `release: Release | None`, `due: bool`; `None` ohne Build oder abgeschaltet
  - `GET /release` (Endpunkt `release.card`)

- [ ] **Step 1: Tests schreiben**

`inst` ist eine Instanz mit einer Quelle, damit die Übersicht nicht zu den Einstellungen umleitet. `build(monkeypatch, "26l30o11")` ersetzt `spine_app.web.release.installed_build`; `answers(monkeypatch, fetch)` ersetzt `spine_app.web.release.refresh` durch eine Fassung mit diesem `fetch` und zählt die Aufrufe.

```python
def test_without_a_build_nothing_is_asked_or_shown(client, monkeypatch):
    calls = answers(monkeypatch, never)
    page = parse(client.get(BASE).text)
    assert not page.all("#release") and client.get(f"{BASE}/release").text.strip() == ""
    assert calls == []


@pytest.mark.parametrize("version, build", [
    ("2.2.0+26l30o11", "26l30o11"), ("2.3.0+26l30o26.dev", None), ("2.3.0", None), (None, None)])
def test_only_a_published_build_counts(monkeypatch, version, build):
    monkeypatch.setattr(release, "installed_version", lambda: version)
    assert release.installed_build() == build


def test_the_overview_opens_at_once_and_asks_afterwards(client, monkeypatch):
    build(monkeypatch, "26l30o11")
    calls = answers(monkeypatch, lambda: Release("27a14p20", "Finds <b>more</b>."))
    [waiting] = parse(client.get(BASE).text).all("#release")
    assert waiting.get("hx-get") == "/release" and waiting.get("hx-trigger") == "load"
    assert waiting.text == "" and calls == []
    answer = client.get(f"{BASE}/release")
    assert "Finds &lt;b&gt;more&lt;/b&gt;." in answer.text
    card = parse(answer.text).one("#release")
    assert "Neue Version von Dr.Thimble" in card.text
    assert "27a14p20" in card.text and "26l30o11" in card.text
    link = card.one("a.btn")
    assert link.get("href") == Release("27a14p20", "").url and link.get("target") == "_blank"
    # Known now: the next overview shows it by itself and asks nobody.
    known = parse(client.get(BASE).text).one("#release")
    assert "27a14p20" in known.text and not known.has("hx-get")
    assert known.closest(".cols") is None      # full width, below the other cards
    assert len(calls) == 1


@pytest.mark.parametrize("installed", ["27a14p20", "27a15a00"])
def test_the_installed_or_an_older_release_shows_no_card(client, monkeypatch, installed):
    build(monkeypatch, installed)
    answers(monkeypatch, lambda: Release("27a14p20", ""))
    assert client.get(f"{BASE}/release").text.strip() == ""


def test_a_failure_stays_off_the_overview_and_keeps_the_card(client, inst, monkeypatch):
    build(monkeypatch, "26l30o11")
    answers(monkeypatch, fails())
    first = client.get(f"{BASE}/release")
    assert first.status_code == 200 and first.text.strip() == ""
    refresh(inst.updates_dir, now=datetime.now(UTC) - timedelta(days=2), force=True,
            fetch=lambda: Release("27a14p20", ""))
    card = client.get(f"{BASE}/release").text
    assert "27a14p20" in card and "no route" not in card


@pytest.mark.parametrize("app_table", ["update_check = false", "port = 1"])
def test_switched_off_or_unusable_asks_nobody(client, inst, monkeypatch, app_table):
    build(monkeypatch, "26l30o11")
    calls = answers(monkeypatch, never)
    with inst.config_path.open("a", encoding="utf-8") as config:
        config.write(f"\n[app]\n{app_table}\n")
    assert not parse(client.get(BASE).text).all("#release")
    assert client.get(f"{BASE}/release").text.strip() == "" and calls == []


def test_the_head_points_to_the_card(client, inst, monkeypatch):
    build(monkeypatch, "26l30o11")
    answers(monkeypatch, never)
    assert not parse(client.get(BASE).text).all("a[href='#release']")
    refresh(inst.updates_dir, force=True, fetch=lambda: Release("27a14p20", ""))
    assert parse(client.get(BASE).text).one("a[href='#release']").text == "Neue Version ↓"


def test_the_card_in_english(client, monkeypatch):
    build(monkeypatch, "26l30o11")
    answers(monkeypatch, lambda: Release("27a14p20", ""))
    page = english_page(in_english(client).get(f"{BASE}/release"))
    assert "New version of Dr.Thimble" in page.one("#release").text
```

- [ ] **Step 2: Tests laufen lassen**

Run: `uv run --extra app pytest -q tests/test_app_release.py`
Expected: FAIL, `spine_app.web.release` fehlt.

- [ ] **Step 3: Umsetzen**

- `_release.html` zeigt eine Karte (Makro `card`, `id="release"`, `data-card="release"`), wenn `release` gesetzt ist. Ist die Prüfung fällig, trägt das Element `hx-get`, `hx-trigger="load"` und `hx-swap="outerHTML"`; ohne bekanntes Release ist es ein leeres `div`. Weder fällig noch neu: nichts.
- `overview.html` bindet es als Letztes ein, nach dem schließenden `</div>` von `.cols`: volle Breite, unter allen anderen Karten, unabhängig von **Begleit-Apps**. Der Abstand nach oben ist der von `.cols` (20px), in `app.css`: `base.css` ist in allen drei Apps gleich und bleibt unberührt.
- Der Kopf der Übersicht (`crumbs` neben dem Datum) bekommt den Link **Neue Version ↓** auf `#release`, sobald ein neues Release bekannt ist. Wird die Karte gerade erst nachgeladen, steht er ab dem nächsten Laden der Seite da; das genügt.
- `GET /release` ruft `refresh`, antwortet immer mit 200 (htmx tauscht bei 204 nichts) und ohne `hx-get`, damit keine Schleife entsteht. `Cache-Control: no-store`.

Texte, Abschnitt `[release]`:

| Schlüssel | en | de |
|---|---|---|
| `title` | New version of Dr.Thimble | Neue Version von Dr.Thimble |
| `jump` | New version ↓ | Neue Version ↓ |
| `builds` | {new} is out, {installed} is installed. | {new} ist da, installiert ist {installed}. |
| `how` | Download the zip, extract it and run its installer as you did the first time. Your data stay. | Lade das Zip herunter, entpacke es und starte den Installer wie beim ersten Mal. Deine Daten bleiben. |
| `open` | Changes and download ↗ | Änderungen und Download ↗ |

- [ ] **Step 4: Tests laufen lassen**

Run: `uv run --extra app pytest -q tests/test_app_release.py tests/test_app_web.py tests/test_app_i18n.py`
Expected: PASS

- [ ] **Step 5: Commit** `feat(app): the overview tells of a new version of Dr.Thimble`

---

### Task 4: Die Karte „Neue Versionen“ in den Einstellungen

**Files:**
- Modify: `spine_app/web/settings/__init__.py` (`PARTS`, `SECTIONS`, `DONE`), `spine_app/web/settings/data.py`, `spine_app/web/templates/_settings_data.html`, `en.toml`, `de.toml`
- Test: `tests/test_app_settings_data.py`

**Interfaces:**
- Consumes: `installed_build`, `check_enabled`, `refresh`, `read_state`, `newer`.
- Produces: Karte `versions` nach `colliculus`; `POST /settings/versions` (`data.save_versions`), `POST /settings/versions/check` (`data.check_versions`); `DONE["checked"]`.

- [ ] **Step 1: Tests schreiben**

Mit den Helfern `build` und `answers` aus Task 3 (nach `tests/app_helpers.py` verschieben; `answers` ersetzt `refresh` in beiden Modulen):

- `test_versions_card_needs_a_build`: Ohne Build kein `[data-card=versions]`, beide POSTs antworten 404.
- `test_versions_switch_writes_only_off`: Aus: Datei ist `SOURCE + "\n[app]\nupdate_check = false\n"`, Weiterleitung auf `/settings/data?saved=versions#versions`, Zustand „aus“. Wieder an: Datei ist `SOURCE`. Steht daneben `port = 50000`, bleibt `[app]` mit dieser Zeile.
- `test_check_now_asks_although_a_check_is_fresh`: Zwei Klicks, zwei Aufrufe, beide mit `force=True`; Weiterleitung `?checked=versions#versions`; die Karte nennt `27a14p20` und verlinkt `Release.url`.
- `test_check_now_works_while_switched_off`: Mit `update_check = false` fragt der Klick, die Übersicht zeigt weiterhin nichts.
- `test_a_failed_check_is_told_here`: `CheckError("unreachable", "no route")` zeigt eine Warnung mit „no route“, `CheckError("answer", "")` die andere; die Zeit der Prüfung steht dabei.
- `test_versions_card_in_english`: mit `english_page`.
- `test_a_post_from_elsewhere_checks_nothing`: ohne `OWN` 403, kein Aufruf.

- [ ] **Step 2: Tests laufen lassen**

Run: `uv run --extra app pytest -q tests/test_app_settings_data.py`
Expected: FAIL, die Karte fehlt.

- [ ] **Step 3: Umsetzen**

Formular mit Häkchen `on` und **Speichern** wie bei den Begleit-Apps, geschrieben über `_edit` und `app_table`; daneben ein eigenes Formular **Jetzt prüfen**, das nicht vom Schalter abhängt. Während `spine.toml` unbrauchbar ist, ist nur das erste gesperrt.

Texte, Abschnitt `[settings.versions]`, dazu `settings.done.checked` („Checked.“ / „Geprüft.“):

| Schlüssel | en | de |
|---|---|---|
| `title` | New versions | Neue Versionen |
| `switch` | Look for new versions of Dr.Thimble | Nach neuen Versionen von Dr.Thimble suchen |
| `check` | Check now | Jetzt prüfen |
| `state_new` | {build} is out | {build} ist da |
| `state_none` | up to date | aktuell |
| `state_never` | not checked yet | noch nicht geprüft |
| `state_off` | off | aus |
| `last` | Last checked {time} | Zuletzt geprüft {time} |
| `unreachable` | GitHub did not answer: {detail} | GitHub hat nicht geantwortet: {detail} |
| `answer` | GitHub's answer names no release of Dr.Thimble. | Die Antwort von GitHub nennt kein Release von Dr.Thimble. |
| `help` | When you open the overview, Spine asks GitHub for the latest release, at most once a day. It sends nothing about you or your chats; GitHub sees your IP address, as with every visit. Nothing is installed by itself. | Öffnest du die Übersicht, fragt Spine höchstens einmal am Tag bei GitHub nach dem neuesten Release. Über dich oder deine Chats wird nichts gesendet; GitHub sieht wie bei jedem Aufruf deine IP-Adresse. Von selbst wird nichts installiert. |

- [ ] **Step 4: Alle Tests laufen lassen**

Run: `uv run --extra app pytest -q -n auto && uvx ruff check`
Expected: PASS

- [ ] **Step 5: Commit** `feat(settings): the card New versions, with a switch and "Check now"`

---

### Task 5: Entwickler-Builds kenntlich machen (`drthimble`)

Wer `develop` oder einen Feature-Branch installiert, darf nie ein älteres Release als „neu“ angeboten bekommen: Das nächste Release kann später gebaut sein und trotzdem weniger enthalten. Nur `release.yml` gibt die Nummer mit `--build` vor; jeder andere Lauf von `build_zip.py` ist ein Entwickler-Build.

**Files:**
- Modify: `build_zip.py` (`main`), `docs/versions.md`, `docs/building.md`, `CHANGELOG.md`
- Test: `tests/test_build_zip.py`

**Interfaces:**
- Produces: ohne `--build` der Build `<build_number>.dev`, überall gleich: Name des Zips, Wheels (`2.3.0+26l30o26.dev`), Installer, `README.txt`. Mit `--build` unverändert. `build_number` und `build_argument` bleiben, wie sie sind; `--build` nimmt weiterhin kein `.dev`.

- [ ] **Step 1: Test schreiben**: `test_a_build_without_a_given_number_is_marked_as_dev`: Ein Lauf ohne `--build` ergibt `DrThimble-<nummer>.dev.zip`, dessen Wheels der Installer findet (`_WHEELS` passt, `found_version` ist das reine Release); mit `--build 26k26p07` steht nirgends `.dev`. `test_build_argument` um `26k26p07.dev` als abgelehnt ergänzen.
- [ ] **Step 2: Laufen lassen.** Run: `uv run --with pytest pytest -q tests/test_build_zip.py`. Expected: FAIL.
- [ ] **Step 3: Umsetzen.**
- [ ] **Step 4: Alle Tests.** Run: `uv run --with pytest pytest -q && uvx ruff check`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(build): a zip that is no release says so in its build`

---

### Task 6: Doku und Probe am laufenden Spine

**Files:**
Update und Download beschreibt erst Teil 2 (dort Task 9); hier nur die Prüfung.

- Modify in `spine`: `CHANGELOG.md` (Unreleased, Features), `docs/app.md` (Absatz zu `[app]`, Tabelle der Beschriftungen), `docs/app-daily-work.md` (Übersicht), `docs/app-settings.md` (Tabelle der Karten, Data & instance), `docs/architecture.md` (Liste der Module der App)
- Modify in `drthimble` (eigener Commit in dessen Worktree): `README.md` (**Network**), `docs/contract.md`

- [ ] **Step 1: Doku in Spine**

Changelog: neuer Punkt; dazu unter „Breaking changes“ beim Rückweg auf 2.2 auch `update_check` nennen, falls ausgeschaltet. `app-settings.md` nennt Adresse, Häufigkeit, was GitHub sieht und den Schalter.

- [ ] **Step 2: Doku in Dr.Thimble**

README: **Network** nennt die Anfrage samt Schalter. Vertrag: Spine liest aus dem neuesten Release den Tag `build-<build>`, die Datei `DrThimble-<build>.zip` mit Größe und SHA-256-Summe und den ersten Absatz des Texts; wer `release.yml` ändert, ändert auch `spine_app/release_check.py`.

- [ ] **Step 3: Probe am echten GitHub**

In einer Wegwerfinstanz mit einer Quelle, nie der des Nutzers, und mit einem alten Build statt dem der Umgebung (`installed_build` ersetzt, `26a01a00`):
Übersicht öffnen, Karte erscheint nach dem Laden, Link führt zum Release. Neu laden: keine zweite Anfrage, `check.json` unverändert. Netz sperren (`https_proxy=http://127.0.0.1:9`), **Jetzt prüfen**: Warnung nur in den Einstellungen, Hinweis bleibt. Beides hell, dunkel, deutsch und englisch ansehen.

- [ ] **Step 4: Commits** `docs: the check for new versions` (beide Repos)
