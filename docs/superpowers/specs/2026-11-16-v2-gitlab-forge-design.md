# GitLab als zweite Forge

**Datum:** 2026-11-16
**Status:** Freigegeben am 2026-11-16 (Kurzentwurf im Chat, Nutzer: „Lege los mit der Planung“);
umgesetzt und gegen gitlab.com geprüft am 2026-11-16 (§4, letzter Punkt)
**Bezug:** V2-Spec `2026-11-10-v2-wiki-team-app-design.md` §5.5.4 („GitLab folgt in Projekt 2“,
„GitLab-Adapter für Merge Requests“); Architektur-Spec `2026-11-14-v2-lokale-app-architektur-design.md`
Tabelle „GitLab“ (Voraussetzung der Ziellinie: Andere erreichen das private Forgejo des Nutzers nicht).
Branch: von `v2/develop`.

## 1. Worum es geht und warum

Viele Teams nutzen GitLab, in der Cloud (gitlab.com) oder selbst betrieben. Damit auch sie eine eigene Wiki betreiben können,
muss ein Wiki-`[[sink]]` mit `forge = "gitlab"` genauso holen, veröffentlichen, Merge Requests
stellen und Bearbeiten-/Historien-Links setzen wie heute mit Forgejo. Eigene GitLab-Instanzen
(self-hosted, im Root des Hosts) sollen ohne Mehraufwand ebenso gehen.

Parallel wird das Frontend (`spine_app/`) in einem anderen Branch weiterentwickelt. Dieses
Vorhaben ändert deshalb **nur den Kern** (`spine/`), die Doku und `spine.toml.example`. Was das
Frontend danach nachziehen muss, steht in §7.

## 2. Ziele, Nicht-Ziele, Anti-Ziele

**Ziele**
- `GitLabForge` erfüllt das `Forge`-Protocol (`spine/wiki/forge.py`) vollständig; `FORGES` kennt
  `"gitlab"`.
- Projekte in **Subgruppen** (`https://gitlab.com/gruppe/sub/projekt`) funktionieren überall:
  Config-Prüfung, `spine wiki init`, `spine check`, Origin-Abgleich, Lauf, Merge Request.
- Die Inhaltsverzeichnis-Links einer Seite treffen auf GitLab ihre Überschriften (§5.4).
- Echter Test gegen ein gitlab.com-Testprojekt (§6), nicht nur Mocks.

**Nicht-Ziele**
- Frontend (`spine_app/`) — nur Notizen (§7).
- knowledge-proxy (eigenes Repo) — nur Notiz (§7).
- GitLab unter einem Unterpfad (`https://host/gitlab/gruppe/projekt`): nicht von einer Subgruppe
  unterscheidbar, daher nicht unterstützt; die Doku sagt es.
- GitLabs eingebautes Projekt-Wiki: Die Wiki bleibt ein normales Repo mit Markdown.

**Anti-Ziele** (wäre ein Fehlschlag, auch wenn es „läuft“)
- Das Token landet in einer URL, einer Meldung, einem Log oder folgt einer Weiterleitung.
- Forgejo verhält sich danach anders als vorher (Links, Anker, Meldungen, Origin-Prüfung).
- Ein Mitglied mit Developer-Rolle in einer Obergruppe wird als „darf nicht pushen“ abgewiesen.

## 3. Ansätze

1. **Alles über die REST-API (gewählt).** Merge Requests, Rechte und Branches per `/api/v4`, wie
   bei Forgejo per `urllib`. Ein Adapter, gleiche Sicherheitsregeln, gleiche Testtechnik
   (injizierbarer `transport`).
2. **Merge Requests per `git push -o merge_request.create`** (Push-Optionen, in der V2-Spec als
   ungeprüft notiert). Spart den POST, aber `repository`, `branch_rights`, `find_pull` brauchen die
   API trotzdem, und der `Publisher` erwartet von `open_pull` die URL des Merge Requests. Zwei
   Mechanismen statt einem — verworfen.
3. **Gemeinsamer generischer „REST-Forge“ mit Feldzuordnungen je Forge.** Zu viel Abstraktion für
   zwei Adapter, deren Antworten sich strukturell unterscheiden (Rechte, Pagination, Pfad-IDs) —
   verworfen. Geteilt wird nur der HTTP-Unterbau (§5.1).

## 4. Fakten zu GitLab (aus der Doku geprüft, 2026-11-16)

- API-Basis `https://host/api/v4/projects/<pfad>`, der Pfad `gruppe/sub/projekt` URL-kodiert
  (`%2F`). Token als Header `PRIVATE-TOKEN` (von GitLab empfohlen); ungültiges Token → 401.
- `GET /projects/:id`: `empty_repo` (bool). `permissions.project_access` / `group_access` mit
  `access_level` (30 Developer, 40 Maintainer); für vererbte Mitgliedschaft aus Obergruppen nicht
  verlässlich, deshalb nicht genutzt (§5.2).
- `GET /projects/:id/repository/branches/:branch` (Name URL-kodiert, `/` → `%2F`): `protected`,
  `can_push` („whether the authenticated user can push to this branch“). Liste: `per_page` max 100.
- `GET /projects/:id/merge_requests?state=opened&source_branch=…&target_branch=…`: Felder
  `source_project_id`, `target_project_id` (gleich, außer bei Forks), `web_url`.
  `POST /projects/:id/merge_requests` mit `source_branch`, `target_branch`, `title`, `description`.
- git über HTTPS: Benutzername beliebig, nicht leer, wird nicht geprüft; das Token ist das
  Passwort. Unser `Basic spine:<token>` (`remote.auth_env`) passt also unverändert.
- Überschriften-Anker: kleingeschrieben, alles außer Buchstaben, Ziffern, `-`, `_` und Leerzeichen
  entfernt, **jedes** Leerzeichen → `-`, keine Zusammenfassung von `-`-Folgen; Dubletten `-1`,
  `-2`, … Beispiel: „Fragen & Antworten“ → `fragen--antworten`, „Version 3.5“ → `version-35`.
  Forgejo (und unser `slug`): `fragen-antworten`, `version-3-5`.
- Im echten Test gegen gitlab.com geklärt (§6; Projekt in einer Subgruppe, Projekt-Access-Token):
  - MR anlegen (201) funktioniert: `direct_write` auf den geschützten `main` → MR !1, der
    nächste Lauf und `pr_only` aktualisieren !1 (kein zweiter MR).
  - 404 für ein Projekt, das es nicht gibt: bestätigt.
  - Redirects: GitLab leitet die nackte git-Adresse auf `.git` um; deshalb klont `spine wiki
    init` von `<web_url>.git` (Entscheidung 2026-11-16).
  - Scopes: am wenigsten = Rolle Developer mit `api` + `write_repository`; `read_api` reicht
    nicht.
  - Der erste Push in ein leeres Projekt braucht auf gitlab.com einen Maintainer (Schutz des
    initialen Branches, je Gruppe/Instanz eingestellt); die Projekt-API zeigt das nicht, `spine
    check` meldet vorher „can push“, und ein MR-Fallback geht nicht (noch kein Ziel-Branch).
    Danach reicht Developer.
  - Anker: GitLabs Markdown-API ergab für 9 Überschriften (`&`, `.`, `/`, „ - “, Dubletten,
    Umlaute) genau die Anker von `gitlab_slug`; `-`-Folgen werden nicht zusammengefasst.
    Bearbeiten-/Verlaufs-Links (`/-/edit/…`, `/-/commits/…`, auch mit `/` im Branch) öffnen die
    richtige Datei.
  - Noch ungeprüft: 404 für ein privates Projekt ohne Zugriff (laut GitLab-Doku 404); vererbte
    Mitgliedschaft über `members/all` (der Bot-Nutzer des Tokens war direktes Mitglied); eine
    verschobene Projekt-URL (nicht getestet).

## 5. Entwurf

### 5.1 HTTP-Unterbau teilen
`_NoRedirect`, `_send`, `_parse`, `_check`, `_excerpt`, `_http` und die Fehlerform sind heute
`ForgejoForge`-intern bzw. sprechen in `_where` fest von „Forgejo API“. Sie werden zu einem
gemeinsamen Unterbau (Basisklasse oder Hilfsfunktionen — Wahl des Builders), der den Namen der
Forge („Forgejo API“ / „GitLab API“) und den Auth-Header (`Authorization: token …` /
`PRIVATE-TOKEN: …`) als Parameter nimmt. Forgejo-Meldungen bleiben wortgleich.

### 5.2 `GitLabForge`
Konstruktor `(web_url, token, *, transport=None)` wie `ForgejoForge`.
- `full_name` = der ganze Pfad, z.B. `gruppe/sub/projekt`.
- `edit_url` = `{web}/-/edit/{branch}/{path}`, `history_url` = `{web}/-/commits/{branch}/{path}`
  (Branch und Pfad mit `quote`, `/` bleibt).
- `repository()` → `(empty_repo, user_can_push)`. 404 → `RepositoryNotFound` mit denselben zwei
  Texten wie Forgejo (mit/ohne Token). **Push-Recht:** mit Token `GET /user` (eigene `id`), dann
  `GET /projects/:id/members/all/:user_id` → `access_level >= 30`; 404 dort = kein Mitglied →
  `False`. `members/all` schließt vererbte Mitgliedschaft (Obergruppen) ein, `permissions` nicht
  verlässlich. Ohne Token: `False` (der Aufrufer wertet es ohne Token nicht aus, `check.py`).
  „Best effort“ wie bei Forgejo: Developer darf auf ungeschützte Branches pushen; was für den
  konkreten Branch gilt, sagt `branch_rights`.
- `has_branch(b)`: `GET …/repository/branches/<b kodiert>` — 2xx True, 404 False.
- `branches()`: eine Seite, `per_page=100`.
- `branch_rights(b)`: `(protected, can_push)` aus der Branch-Antwort; 404 → wie Forgejo (mit Token
  `(False, repository()[1])`, ohne `(False, True)`).
- `find_pull(head, base)`: gefiltert per Query (`state=opened`, `source_branch`, `target_branch`),
  nur ein MR mit `source_project_id == target_project_id`; seine `web_url`.
- `open_pull(head, base, title, body)`: POST mit `description = body`; `web_url` der Antwort.
- Fehler: jede Abweichung ist `ForgeError` mit Methode, Pfad (ohne Host), Status, Auszug; Token
  geschwärzt; keinem Redirect folgen.

### 5.3 Adressen je Forge
`parse_web_url` prüft heute fest `http(s)://host/owner/repo`. Jede Forge-Klasse bekommt ihre eigene
Prüfung (z.B. `parse_web_url` als statische Methode je Klasse, `FORGES[forge].parse_web_url(…)` in
`config._parse_forge`); Forgejos Regeln bleiben gleich. GitLab: mindestens zwei Pfadteile, beliebig
viele Subgruppen, Zeichen wie bei Forgejo, kein Teil `.`/`..`/`-` (GitLab reserviert `/-/`), kein
`.git` am Ende, keine Credentials, kein `/` am Ende.

Der **Origin-Abgleich** (`remote._repository_of`, nimmt heute die letzten zwei Pfadteile) und
`init.py` (rechnet `full_name` aus der `web_url`) müssen den ganzen `full_name` vergleichen: Der
Origin passt, wenn die letzten *n* Pfadteile (n = Teile von `full_name`, `.git` ab) gleich sind,
ohne Groß-/Kleinschreibung wie bisher. `init.py` nimmt `full_name` von der Forge-Klasse statt aus
`_repository_of(web_url)`. Für Forgejo (n = 2) ändert sich nichts.

### 5.4 Überschriften-Anker je Forge
`pagefile.slug` bildet Anker wie Forgejo. Er wird im Inhaltsverzeichnis (`_contents`) und in der
Anker-Prüfung (`validate_page`) benutzt; Abschnittsüberschriften schreibt das LLM, also kommen
„&“, „.“, „/“ vor. Neu: eine Anker-Regel je Forge (`slug` für Forgejo und Wikis ohne Forge,
`gitlab_slug` nach §4). Die Regel kommt über den Seiten-Kontext (`PageContext`) in `render_page`
und `validate_page`; der Wiki-Builder wählt sie aus `[[sink]] forge`. Wie die Regel an die Forge
gehängt wird (Attribut der Forge-Klasse oder eigene Zuordnung), ist Sache des Builders —
Bedingung: eine Wiki ohne Forge braucht keine Forge-Instanz dafür.

### 5.5 Config, Doku, Beispiel
- `[[sink]] forge = "gitlab"` wird durch `FORGES` gültig; sonst keine neuen Schlüssel.
- `docs/wiki.md` Abschnitt „A forge“ für beide Forges (Anker heißt heute `#a-forge-forgejo`, alle
  Links darauf mitziehen): Token für GitLab — Projekt-Access-Token (Rolle Developer, für
  direktes Schreiben in einen geschützten `main` Maintainer) oder Personal Access Token, Scopes
  laut echtem Test (§6, erwartet `api` + `write_repository`); Subgruppen ja, Unterpfad-Installation
  nein; „Pull Request“ heißt dort Merge Request; gitlab.com schützt `main` standardmäßig gegen
  Developer → mit `direct_write` kommt dann ein MR (vorhandenes Verhalten des `Publisher`).
- `docs/extending.md`: „GitLab follows…“ ersetzen, Abschnitt zu Adressen und Ankern je Forge.
- `docs/architecture.md`, `docs/sinks.md`, `spine.toml.example`: GitLab nennen.
- Die Docstrings in `forge.py` („GitLab follows with project 2“) und `pagefile.py` nachziehen.

## 6. Prüfen

- **Tests ohne Netz** (TDD): `tests/test_wiki_forge.py`-Muster für `GitLabForge` (jede Anfrage
  aufgezeichnet, Token nie in URL/Meldung, Redirect abgelehnt, Subgruppen-Kodierung, Branch mit
  `/`, MR aus Fork ignoriert, `members/all`-404 = kein Push); Config-, Origin-, `init`- und
  Anker-Tests; die bestehenden Forgejo-Tests bleiben unverändert grün.
- **Echter Test gegen gitlab.com** (Runbook im Plan): Der Nutzer legt ein Testprojekt an, möglichst
  in einer Subgruppe, und ein Token in einer Datei (nie im Chat). Dann `spine check`, `spine wiki
  init`, ein Lauf mit `direct_write` (geschützter `main` → MR), einer mit `pr_only`, ein zweiter
  Lauf (findet den offenen MR statt einen zweiten zu stellen); Links und Inhaltsverzeichnis im
  Browser prüfen. Ergebnisse (insb. die ungeprüften Punkte aus §4) in die Doku.

## 7. Notizen für das Frontend (danach nachzuziehen) und Nachbarn

**`spine_app/` (Frontend-Branch):**
1. **Datenverlust-Risiko:** `settings_routes.py` schreibt beim Speichern einer Wiki fest
   `"forge": "forgejo"` (heute Zeile ~418). Eine von Hand angelegte GitLab-Wiki würde beim
   Speichern stillschweigend zu Forgejo. Mindestens: vorhandenes `forge` beibehalten; besser:
   Auswahlfeld Forge (Forgejo/GitLab) im Wiki-Formular.
2. Texte in `settings.html` und `settings_routes.py` (`NO_LOCAL_EDIT`, Label „Adresse in Forgejo
   (web_url)“, Platzhalter, Hilfe zu Token und Repository-Anlage, „die App richtet Wikis nur mit
   Forgejo ein“) forge-neutral oder je Forge formulieren; Hilfe für GitLab: Projekt anlegen
   (ohne README), Projekt-Access-Token mit Rolle/Scopes, Subgruppen-Adresse als Beispiel.
3. Begriff „Pull-Request“ ↔ „Merge-Request“ je Forge in Formular, Übersicht (`queries/overview.py`)
   und Laufberichten.
4. Validierungsmeldungen zur `web_url` kommen aus dem Kern (je Forge); das Formular muss die
   gewählte Forge vor der Prüfung kennen.
5. Die Prüfung „Token kann pushen“ meldet für GitLab das effektive Projektrecht (inkl. Gruppen);
   ein Hinweis zur nötigen Rolle (Developer/Maintainer) gehört in die Hilfe.
6. Tests in `tests/test_app_settings_web.py` & Co. um eine GitLab-Wiki erweitern.
7. Hilfetext: Der erste Push in ein leeres GitLab-Projekt braucht einen Maintainer (Token mit
   Rolle Maintainer für den ersten Lauf, oder ein Maintainer pusht den ersten Commit), danach
   reicht Developer; `spine check` sieht diesen Schutz nicht und meldet vorher „can push“.
8. Token-Hilfe nennt die geringsten Rechte: Rolle Developer, Scopes `api` + `write_repository`
   (`read_api` reicht nicht).
9. `web_url` bleibt im Formular ohne `.git`; spine hängt es zum Klonen selbst an.
10. Die python.org-Python auf macOS bringt keine CA-Zertifikate mit (`CERTIFICATE_VERIFY_FAILED`
    bis „Install Certificates.command“ oder `SSL_CERT_FILE`); das trifft die App, wenn sie nicht
    mit certifi gebündelt ist — Paketierung der App prüfen.

**Stand 2026-11-16:** Die Punkte 1–5 (Forge-Wahl bleibt beim Speichern, forge-neutrale Texte und
GitLab-Hilfe, Pull-/Merge-Request je Forge, `web_url` vom Kern je Forge abgelehnt, Hilfe zur Rolle
Developer) sind in der App erledigt (Commit 5345496), ebenso die Hilfe zu 7–9; Punkt 6 (Tests) ist
erledigt. Die geplanten „Links zum Bearbeiten“ einer Zusammenfassung gingen an den eigenen Entwurf
„Zusammenfassung vor der Freigabe lokal bearbeiten“ (Branch `claude/summary-edit-before-approve`).
Offen bleibt Punkt 10 (python.org-CA): die Paketierung der App prüfen.

**knowledge-proxy (eigenes Repo):** hat eine eigene `FORGES`-Registry und bildet Anker wie Forgejo
(`pagefile.py` verweist darauf). Für Wikis auf GitLab: Adapter dort ergänzen und die GitLab-Anker-
Regel (§4) übernehmen, sonst lösen Links mit Ankern im Proxy anders auf als im Browser.

## 8. Dem Builder überlassen
Form des geteilten HTTP-Unterbaus; wie die Anker-Regel an die Forge gebunden wird; Namen der neuen
Funktionen; Aufteilung der Tests auf Dateien.
