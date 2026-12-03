# Ein Seitenmodell für alle Wikis, Scheibe 2 (Themenseiten aus allen Quellen) – Implementierungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Spines Themenseiten liegen in freien Ordnern mit Kürzel, werden am Kopf erkannt und nie verschoben, fassen
Chat-Dateien, Mensch- und Agenten-Seiten eines Themas zusammen (Linkliste ohne LLM, wenn es nur Mensch-Seiten gibt;
sonst mit „Geprüft“-Links, markierten Zitaten und „Widersprüche“), lassen sich adoptieren, und jede Wiki hat einen
gültigen Maintainer in `_meta/wiki.toml`.

**Architecture:** Zwei neue Module in `spine/wiki/`: `sources` liest Mensch- und Agenten-Seiten und Spines Themenseiten
aus dem ganzen Repo (Erkennung am Kopf, Gruppieren über Tags), `paths` merkt sich in `_meta/paths.toml` den Pfad je
Thema und entscheidet, wo eine Seite liegt (hier, verschoben, adoptiert, Kopie, neu). Der Seitenschritt (`pages.py`)
plant, faltet und rendert wie heute, nur mit Seiten als weiterer Quelle und mit Pfaden aus dem Register statt
`pages/<thema>.md`; Commit und Merge erkennen Themenseiten am Kopf. Thalamus prüft `_meta/wiki.toml` (Maintainer
Pflicht) und rechnet Spines feste Dateien (`INDEX.md`, `README.md`, …) Spine zu.

**Tech Stack:** Python ≥ 3.14; spine: Standardbibliothek, Flask/Jinja (App), pytest; thalamus: pydantic, PyYAML,
pytest-asyncio.

**Spec:** `docs/superpowers/specs/2026-12-03-wiki-seitenmodell-design.md` (gleiches Dokument in beiden Repos). Scheibe 2
= Abschnitt „Reihenfolge“, Punkt 2; maßgeblich „Pfade“, §1, §3, §4, §5, §7, §8 (Liste und Einstieg). Was Scheibe 1
gebaut hat und die Entscheidungen des Users dazu: `.superpowers/sdd/2026-12-03-seitenmodell-scheibe-1/global-constraints.md`
und `progress.md` (spine-Worktree, Zeilen U1–U9, „Ruling:“, „deferred“). Dazu die neue Vorgabe des Users nach Scheibe 1:
„Alle Wikis sollen einen Maintainer haben.“

**Arbeitszweig:** `feature/fakten-abgleich` in beiden Repos (spine-Worktree
`/Users/me/PycharmProjects/knowledge-pipeline/.claude/worktrees/seitenmodell-scheibe-1-a62540`, thalamus-Worktree
`/Users/me/PycharmProjects/knowledge-proxy/.claude/worktrees/seitenmodell-scheibe-1-83d211`). Tests: spine
`uv run --extra app --with pytest pytest -q`, thalamus `uv run pytest -q`; Lint in beiden `uv run --with ruff ruff check`
(thalamus: 4 vorbestehende Befunde unter `icon/`).

## Global Constraints

- Feste Ordner gibt es nur zwei: `chats/<jahr>/` und den `_`-Bereich. Dazu Spines feste Dateien `README.md`,
  `INDEX.md`, `SCHEMA.md`, `wiki-schema.toml` an der Wurzel. Alle anderen Seiten, auch Themenseiten, liegen in Ordnern
  nach Bedarf; Tags stehen nur im Kopf und schreiben sich nie in Pfade.
- Spine erkennt seine Themenseiten am Kopf (`author: spine` und `topic_id`), nicht am Pfad, und merkt sich in `_meta/`
  den Pfad je Thema.
- Anlegen: neben die Elternseite; ein Thema ohne Eltern in einen Ordner nach dem ersten Segment seines Themenpfads. Name
  = Name des Themas beim Anlegen (letztes Segment) + `-` + Kürzel; das Kürzel hängt **immer** an: sechs zufällige
  Zeichen.
- Danach verschiebt Spine nie, auch nicht über `spine wiki rewrite`, das Umbenennen eines Themas oder einen
  Tag-Wechsel. Ein Mensch darf verschieben; Spine findet die Seite am Kopf und schreibt sie dort weiter.
- Kopien (zweite Spine-Datei mit derselben Themen-Id): Spine schreibt und löscht nur die Datei unter dem gemerkten Pfad,
  fasst die zweite nicht an und meldet sie in `_meta/review.md` („Kopie? Als Autor eintragen.“).
- Adoptieren: Wird eine Themenseite adoptiert, legt Spine die Themenseite des Themas neu an, neben der adoptierten, mit
  neuem Kürzel. Eine adoptierte Seite ist eine Mensch-Seite ohne Sonderregeln, auch eine adoptierte Chat-Datei.
- Mensch- und Agenten-Seiten stehen auf dem Thema ihres Tags; ein Tag mit `/` ist ein feinerer Themenpfad. Jeder Tag mit
  mindestens einer Mensch- oder Agenten-Seite hat eine Themenseite. Spine verteilt sie nie auf Unterthemen; Aufteilen
  verteilt nur Chat-Dateien.
- Nur Mensch-Seiten: Linkliste ohne LLM (Titel des Themas, je Mensch-Seite Link mit Titel und `description`). Sonst LLM
  wie heute, dazu oben „Geprüft: …“, markierte Zitate (✓ und Link), ein Teil „Widersprüche“ (was die Quellen sagen, mit
  Quelle und Datum). Rang bei Widerspruch: Mensch > Chat > Agent; der Rang entscheidet „Stand“, der Widerspruch steht
  trotzdem da. Gleiche Person, Wert über die Zeit geändert: Verlauf, kein Widerspruch.
- Geänderte Chat-Datei: neu bauen wie heute. Geänderte Mensch-/Agenten-Seite: im nächsten Lauf fortschreiben, ein
  Aufruf je Themenseite und Lauf, egal wie viele ihrer Seiten sich geändert haben.
- Spine rendert seine Seiten bei jedem Lauf ohne LLM und schreibt nur bei geändertem Text. Chat-Dateien verlinken keine
  Themenseiten. Links von Mensch- und Agenten-Seiten prüft die Instanz des Maintainers und listet kaputte in
  `_meta/review.md`; reparieren darf sie sie nicht.
- `INDEX.md`/`README.md` in jeder Wiki mit `pages = true`, aus allen Themenseiten; in der Facts-Wiki ersetzt das die
  handgeschriebene `README.md`.
- Jede Wiki hat `_meta/wiki.toml` mit gültigem `maintainer` (Regeln von `name_problem`: nicht leer, ohne Rand-Leerzeichen,
  ohne `:`, nicht `spine`, ohne Steuerzeichen). Ohne gültige Datei läuft kein Sink und schreibt kein Agent.
- Fakten sind heilig: Spine ändert nie eine Mensch-Seite; Text einer Mensch-Seite erscheint auf einer Themenseite nie
  umformuliert als geprüft. Bestehende Spine-Wikis werden gelöscht und mit `spine wiki init` neu angelegt: kein Code,
  der alte `pages/`-Dateien verschiebt, kein Nebeneinander von `pages/` und freien Pfaden.
- Texte der App, der Sprachpakete und der Meldungen de/en; `_meta/review.md` bleibt Englisch. Keine Versionsnummern
  ändern.

## Review Focus

- **Paraphrase als geprüft:** Das LLM gibt in „Aktueller Stand“ einen Satz einer Mensch-Seite umformuliert wieder und
  zitiert die Seite. Erwartet: Link ohne ✓; ✓ nur, wenn der Text wörtlich in der Mensch-Seite steht. Test in Task 6.
- **Mensch verschiebt eine Themenseite im Browser:** Der nächste Lauf schreibt sie am neuen Ort weiter, legt am alten
  keine neue an, und `INDEX.md`, `README.md`, Eltern- und Unterseiten verlinken den neuen Pfad. Test in Task 7.
- **Adoptieren im selben Lauf wie ein neuer Chat:** Die adoptierte Datei bleibt Byte für Byte, Spine committet sie
  nicht mit (auch nicht, wenn die Änderung des Menschen noch uncommittet im Klon liegt), die neue Themenseite liegt
  daneben. Tests in Task 7 und Task 8.
- **Tags, wie Menschen sie tippen:** `Homelab`, `homelab/Backup Mac`, `kitchen/`, ein Tag mit `?`, ein `tags`-Wert, der
  kein Liste ist. Erwartet: normalisiert wie Labels, Ungültiges in `review.md`, die Seite steht trotzdem in `INDEX.md`
  (unter „ohne Thema“), kein Abbruch. Tests in Task 1 und Task 9.
- **Wiki ohne Chats (Facts-Wiki):** Kein LLM-Aufruf, Linklisten je Tag, `README.md` ohne Link auf `chats/`, keine
  Jahreslisten. Tests in Task 7 und Task 9.

## Entscheidungen des Planers

Je Zeile: Entscheidung — warum — Kosten, falls falsch.

1. „Alle Wikis haben einen Maintainer“ heißt: jede Wiki (Spine-Wikis, Facts-Wiki, Wikis ohne Spine-Sink wie
   `agent_wiki`) trägt eine gültige `_meta/wiki.toml`; Wiki- **und** Facts-Sink laufen ohne sie nicht,
   `spine wiki init` schreibt sie auch für Facts-Sinks (`accepts = ["facts"]`), `spine check` meldet sie für beide;
   Thalamus' `agents_allowed` verlangt einen gültigen Maintainer und `<wiki>_check` meldet eine fehlende oder ungültige
   Datei als Fehler `SETTINGS`; die Agenten-Wiki bekommt ihre Datei in der Umstellung von Hand — die neue Vorgabe
   überstimmt U4 („Facts-Sink unverändert bis Scheibe 3“) in diesem einen Punkt; es gibt kein CLI für Wikis ohne Sink
   — falls falsch: eine Prüfung im Facts-Sink und ein Zweig in `wiki init` zurückbauen.
2. Pfade je Thema stehen in einer eigenen Datei `_meta/paths.toml`, nicht in den Seitendaten — Linklisten haben keine
   Seitendaten, und Adoptieren behält die Seitendaten — eine Datei mehr unter `_meta/`.
3. Kürzel = `secrets.token_hex(3)` (sechs Hex-Zeichen) — passt zu den Beispielen der Spec (`7f3a9c`) — keine.
4. Ein-Segment-Themen (`homelab`) entstehen nur aus Tags, nie im Themenmodell; Chats fließen nie in sie (`owner()`
   bleibt) — das Modell (Beförderung, `same_path`, Merges) bleibt unberührt — eine grob getaggte Seite sieht keine
   Chats unbeförderter Unterthemen (laut Spec ohnehin gewollt: „wer den Vergleich will, taggt genauer“).
5. Eltern einer Themenseite = nächster Vorfahr mit Seite, das erste Segment eingeschlossen (`page_parent`); gilt für
   Ort beim Anlegen, Elternlink und Unterthemen — ein Begriff statt drei — eine Unterseite, deren direkter Vorfahr
   keine Seite hat, erscheint jetzt unter dem nächsten mit Seite.
6. Tags folgen `_meta/topics.toml` (`canonical`), nicht `mapping.toml` und nicht den Pfad-Regeln der Labels — ein
   umbenanntes Thema nimmt seine Mensch-Seiten mit, ohne Raten — ein Tag, der nur über `mapping.toml` passt, landet auf
   einem eigenen Thema.
7. Ref einer Mensch-/Agenten-Seite = `@` + URL-kodierter Pfad (`@homelab/ports.md`); Fingerabdruck = Rumpf ohne Kopf —
   eindeutig, rückführbar, in `[…]`-Markern lesbar; Kopfänderungen (`updated`, `tags`) lösen kein Fortschreiben aus —
   eine reine Kopfänderung erreicht die Themenseite erst mit der nächsten Rumpfänderung.
8. Neue oder geänderte Seiten werden fortgeschrieben, alle im ersten Bündel des Aufrufs (ohne Budget); eine Seite, die
   das Thema verlässt (gelöscht, Tag weg), baut neu („source removed“) — „ein Aufruf je Themenseite“, und Aussagen
   einer entfernten Seite verschwinden sicher — riesige Mensch-Seiten machen einen großen Aufruf.
9. ✓ nur an Listeneinträgen (Stand, Entscheidungen, Verworfen, Verlauf, Widersprüche), deren Text ohne Marker wörtlich
   (Leerraum zusammengefasst) im Rumpf der zitierten Mensch-Seite steht; Marker im Fließtext rendern ohne ✓ — die Spec
   verlangt Wortlaut nur über den Prompt, das Anti-Ziel verbietet Paraphrase als geprüft; ein billiger Vergleich hält
   es ein — weniger ✓ als erhofft.
10. „Widersprüche“ sind ein neues Feld `PageContent.conflicts`; dass sie verschiedene Autoren betreffen, regelt nur der
    Prompt (dazu bekommt jede Quelle ihren Autor im Aufruf); `$conflicts` ist Pflicht-Platzhalter der Seitenvorlage —
    ein Widerspruch darf nie verschwinden — eigene Sprachpakete müssen `$conflicts` ergänzen.
11. Linklisten-Form genau dann, wenn kein Chat und keine Agenten-Seite in die Seite fließt; sie ersetzt auch die heutige
    leere Seite ohne Aufruf; beim Wechsel LLM → Liste fallen die Seitendaten weg — eine Regel statt zwei — kommt der
    Chat zurück, baut die Seite neu („new“).
12. Datei unter dem gemerkten Pfad ist nicht Spines (adoptiert oder unlesbarer Kopf) → neue Themenseite daneben, die
    Seitendaten bleiben, der nächste Lauf schreibt die adoptierte Seite als Quelle fort; ersetzt das Pausieren aus
    Scheibe 1 (`_View.foreign`) — Spec §Pfade „Adoptieren“ — ein kaputter Kopf führt zu einer zweiten Seite, bis er
    repariert ist (beide in `review.md`).
13. Gemerkter Pfad leer, keine Spine-Datei des Themas: neu anlegen am gemerkten Pfad; keine am gemerkten Pfad, aber
    genau eine anderswo: verschoben; zwei oder mehr anderswo: das Thema pausiert und alle stehen als Kopien in
    `review.md` — die Spec regelt nur die ersten beiden Fälle; Pausieren verliert nichts — das Thema ruht, bis ein Mensch
    eine Kopie entfernt oder adoptiert.
14. `scan_chats` lässt Chat-Dateien mit lesbarem Kopf und fremdem Autor aus (sie sind Mensch-Seiten, Quelle über ihre
    `tags`); der Abschnitt „Not written: not spine's“ in `review.md` weicht „Unreadable front matter“ — Adoptieren ist
    normal, kein Befund (Scheibe 1 deferred: Rauschen) — die Jahresliste nennt adoptierte Chat-Dateien nicht mehr.
15. Spine liest `ignore` aus der `wiki-schema.toml` der Wiki, überspringt diese Pfade beim Lesen der Seiten und behält
    Globs, die nicht in seiner Vorlage stehen, beim Neuschreiben der Datei — sonst würden die Hermes-Dateien der
    Facts-Wiki (`skill/**`) Mensch-Seiten und Spine löschte beim ersten Lauf die übernommenen Globs — `ignore` wird zur
    einzigen von Menschen gepflegten Zeile einer Spine-Datei.
16. `INDEX.md` listet unter jedem Thema seine Mensch- und Agenten-Seiten und am Ende die Seiten ohne gültigen Tag —
    „alle Quellen gehen in INDEX.md“, und Thalamus' Regel `INDEX` (jede Seite aus einem Index verlinkt) bleibt still —
    ein längerer Index.
17. `README.md` verlinkt `chats/` nur, wenn die Wiki Chats hat (neuer Platzhalter `$years`) — die Facts-Wiki hat keine —
    keine.
18. Linkprüfung: relative Links auf fehlende Dateien und Links aus dem Repo heraus; Anker werden nicht geprüft — das
    deckt verschobene/umbenannte Seiten ab, Anker prüft Thalamus' Wiki-Check — kaputte Anker bleiben in `review.md`
    unsichtbar.
19. Thalamus rechnet `README.md`, `INDEX.md`, `SCHEMA.md` an der Wurzel und `chats/<jahr>/README.md` ohne `author`
    Spine zu (`author` gilt als `spine`), wenn `_meta/wiki.toml` `pages = true` sagt; Spine schreibt keinen Kopf in diese
    Dateien — Scheibe 1 deferred „README/INDEX ohne author → curated“; Forgejo zeigt Front Matter als Tabelle über der
    Startseite — ein Mensch, der eine Wurzel-`README.md` in einer Seiten-Wiki selbst schreibt, bekommt `selected`.
20. U9 („How to choose“) bleibt in der Reihenfolge; die Server-Anweisungen bekommen einen Satz zu Rang und
    „Widersprüche“ auf Themenseiten — eine Wiki rangiert schon nach ihren vertrauenswürdigsten Seiten — keine.
21. Die Facts-Wiki bekommt ihre Themenseiten bis Scheibe 3 über einen zweiten Sink (`provider = "wiki"`, eigener Klon,
    `accepts = ["facts"]`) neben dem Facts-Sink; nur Konfiguration, kein Code — Scheibe 3 legt beide zusammen — bis dahin
    zwei Klone derselben Wiki.
22. Das Einmal-Skript der Facts-Wiki (Scheibe 1, `docs/superpowers/scripts/`) setzt zusätzlich `tags: [<erster
    Ordner>]` an Seiten ohne `tags`, nimmt `README.md` in Unterordnern als Seiten und benennt die handgeschriebene
    Wurzel-`README.md` in `startseite-vorher.md` um (mit `author`) — die echten Facts-Seiten haben keine Tags (geprüft an
    `facts_test`: nur `type`, `updated`), sonst bliebe das Inhaltsverzeichnis leer; Spec §3 „zunächst je Bereich eine
    Seite“ — der Mensch sieht den Diff und sagt Ja; feinere Tags setzt er selbst.
23. `links.md` wird Pflichtdatei jedes Sprachpakets; neue Zähl-Arten `checked`, `agent_pages` und der Text `years` sind
    optional mit Rückfall auf `en` wie `page_from` — eine Vorlage braucht Pflicht, Wörter nicht — eigene Pakete ohne
    `links.md` sind kaputt, bis sie eine bekommen.
24. Die App bekommt einen Knopf „Alle Themenseiten neu bauen“ (nur Maintainer, `pages = true`, mit Rückfrage) als Job
    `spine wiki regen --sink NAME --all` — Spec §Pfade „in der App“ — keine.
25. Merge-Konflikt: eine Datei gilt als Spines Themenseite, wenn ihre eigene Seite (Stufe 2) `author: spine` hat und
    ihr Pfad in der eigenen `_meta/paths.toml` steht; sonst wie heute — Spec „am Kopf (`author: spine`, Datei unter
    gemerktem Pfad)“ — keine.
26. Commit: `WIKI_PATHS` ohne `pages/**`, mit `_meta/paths.toml`; Themenseiten werden mit ihrem Pfad aus dem Register
    (nur, wenn die Datei fehlt oder Spines ist) und den in diesem Lauf gelöschten Pfaden committet — so committet Spine
    nie eine adoptierte Seite — eine nach Absturz verwaiste Löschung bleibt uncommittet im Klon.
27. Titel einer Linkliste = letztes Segment des Themas, Wörter groß (wie `PageContent.empty`) — kein LLM, keine Titel in
    `topics.toml` — „Kitchen“ statt „Küche“; wer es anders will, adoptiert die Seite.
28. `ChatRecord.author` kommt dazu (aus dem Kopf der Chat-Datei) — der Prompt braucht den Autor jeder Quelle, um
    Widersprüche von Verlauf zu trennen — keine.
29. Umbenennen eines Themas: `topic_id` im Kopf und Schlüssel des Registers laufen durch `canonical`; legt ein Alias
    zwei Themen zusammen, bleibt die zweite Datei als Kopie stehen (nicht gelöscht) — Spec „Name und Ort bleiben …
    über das Umbenennen eines Themas“, „nichts geht verloren“ — nach einem Zusammenlegen eine Kopie-Zeile, bis ein
    Mensch die Datei löscht.

---

## Teil A: Spine

### Task 1: Quellen lesen: Mensch-, Agenten- und Themenseiten im ganzen Repo

**Files:**
- Create: `spine/wiki/sources.py`
- Modify: `spine/wiki/topics.py` (`ChatRecord`), `spine/wiki/chatfile.py` (`scan_chats`), `spine/wiki/pagefile.py`
  (`_hrefs` → öffentlich `hrefs`)
- Test: `tests/test_wiki_sources.py` (neu), `tests/test_wiki_chatfile.py`

**Interfaces:**
- Consumes: `kind_of` (`spine/wiki/authors.py`; `authors` importiert `chatfile`, also in `scan_chats` lokal
  importieren wie `repo.owned`), `refuse_linked`, `read_wiki_file`, `parse_front_matter`, `body_fingerprint`,
  `normalize_label`, `canonical`, `TOPIC_PATH`.
- Produces:
  - `ChatRecord.author: str = ""` (der `author` der Chat-Datei, getrimmt).
  - `scan_chats(repo)`: eine Datei unter `chats/<jahr>/` mit lesbarem Kopf, deren `kind_of(author) != "chat"`, steht
    weder in den Records noch unter den unlesbaren (sie ist eine Mensch-Seite).
  - `PAGE_REF = r"@[A-Za-z0-9_.~%/-]+"`; `page_ref(path: str) -> str` = `"@" + quote(path, safe="/")`;
    `page_path_of(ref: str) -> str` (Umkehrung).
  - `@dataclass(frozen=True) class PageRecord: path: str; kind: Literal["human", "agent"]; author: str | None;
    title: str; description: str; updated: str | None; tags: tuple[str, ...]; body: str; body_fp: str` mit
    Eigenschaft `ref -> str` (`page_ref(path)`). `title`: `title` im Kopf (String), sonst erste H1, sonst Dateiname
    ohne `.md`; `updated` nur bei gültigem Datum (`is_date`); `tags` nur Strings einer Liste, sonst `()`.
  - `@dataclass(frozen=True) class PageScan: pages: dict[str, PageRecord]` (Mensch- und Agenten-Seiten nach Pfad),
    `spine: dict[str, tuple[str, ...]]` (Themen-Id → Pfade der Dateien mit `author: spine` und dieser `topic_id`,
    sortiert), `unreadable: tuple[tuple[str, str], ...]` (Pfad, Grund), `without_author: tuple[str, ...]`.
  - `read_ignore(repo: Path) -> tuple[str, ...]`: `ignore` der `wiki-schema.toml` der Wiki; fehlt oder ungültig → `()`.
  - `scan_pages(repo: Path, ignore: Sequence[str]) -> PageScan`: jede `*.md` außer `README.md`, `INDEX.md`,
    `SCHEMA.md` an der Wurzel, `chats/*/README.md`, Pfaden mit einem Segment, das mit `_` beginnt, Pfaden, die ein Glob
    aus `ignore` trifft (`PurePosixPath.full_match`, wie Thalamus), und Spines Chat-Dateien. Symbolischer Link,
    Nicht-UTF-8, unlesbarer Kopf, `author: spine` ohne gültige `topic_id` → `unreadable`. Ohne Kopf oder ohne `author`
    → Mensch-Seite und in `without_author`.
  - `SEGMENT = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")`; `page_topics_of(page: PageRecord, topics: TopicsFile) ->
    tuple[tuple[str, ...], tuple[str, ...]]`: (gültige Themen, ungültige Tags wie geschrieben); je Tag
    `normalize_label`; ein Segment, das `SEGMENT` erfüllt → so; `TOPIC_PATH` → `canonical(…, topics)`; sonst ungültig.
  - `tagged(pages: Mapping[str, PageRecord], topics: TopicsFile) -> tuple[dict[str, dict[str, PageRecord]],
    list[tuple[str, str]]]`: Thema → Ref → Seite (jedes Thema mit ≥ 1 Seite), dazu (Pfad, Tag) je ungültigem Tag.
  - `broken_links(page: PageRecord, exists: Callable[[str], bool]) -> list[str]`: die Ziele (wie geschrieben) der
    relativen Links im Rumpf (`pagefile.hrefs`), die das Repo verlassen oder deren Datei `exists` nicht kennt; Links mit
    Schema und reine Anker zählen nicht.

- [ ] **Step 1: Failing tests** in `tests/test_wiki_sources.py`:
  - `test_scan_pages_sorts_by_author`: Repo mit `homelab/ports.md` (`author: "tcgoellnitz"`, `tags: ["homelab"]`),
    `notes/fix.md` (`author: "agent:claude"`), `homelab/homelab-1a2b3c.md` (`author: "spine"`, `topic_id: "homelab"`),
    `chats/2026/a-1.md` (`spine:tcgoellnitz`), `chats/2026/b-2.md` (`author: "tcgoellnitz"`, Kopf ohne `chat_id`),
    `chats/2026/README.md`, `README.md`, `INDEX.md`, `_templates/fact.md`, `skill/s.md`, `loose.md` (ohne Kopf), mit
    `ignore = ("skill/**",)` → `set(scan.pages) == {"chats/2026/b-2.md", "homelab/ports.md", "loose.md",
    "notes/fix.md"}`, `scan.spine == {"homelab": ("homelab/homelab-1a2b3c.md",)}`, `scan.without_author ==
    ("loose.md",)`, `scan.pages["notes/fix.md"].kind == "agent"`, `scan.pages["loose.md"].title == "loose"`.
  - `test_scan_pages_unreadable`: kaputter Kopf, `author: "spine"` ohne `topic_id`, ein Symlink → je in
    `scan.unreadable`, nicht in `pages`/`spine`.
  - `test_page_ref_roundtrip`: `page_ref("kitchen/Mains Ö.md")` erfüllt `re.fullmatch(PAGE_REF, …)`, und
    `page_path_of` gibt den Pfad zurück.
  - `test_tags_like_people_type_them` (Review Focus): Tags `["Homelab", "homelab/Backup Mac", "kitchen/", "a/b?"]`
    → Themen `("homelab", "homelab/backup-mac", "kitchen")`, ungültig `("a/b?",)`; `tags: "homelab"` (kein Liste) →
    keine Themen, kein Fehler; Alias `homelab/backup-old` in `topics.toml` → Thema `homelab/backup`.
  - `test_broken_links`: Rumpf mit `[a](ports.md)`, `[b](fehlt.md)`, `[c](../../raus.md)`, `[d](https://x.y)`,
    `[e](#abschnitt)` → `["fehlt.md", "../../raus.md"]`.
  In `tests/test_wiki_chatfile.py`: `test_scan_chats_leaves_adopted_files`: `chats/2026/b-2.md` mit Mensch-Autor (Kopf
  voll und gekürzt) steht weder in den Records noch in `unreadable`; ein Record trägt `author == "spine:tcgoellnitz"`.
- [ ] **Step 2:** `uv run --extra app --with pytest pytest -q tests/test_wiki_sources.py tests/test_wiki_chatfile.py`
  → FAIL (Modul fehlt).
- [ ] **Step 3:** Implementieren.
- [ ] **Step 4:** Ganze Suite → PASS (Tests, die adoptierte Chat-Dateien in den Records oder in „Not written“
  erwarteten, auf das neue Verhalten umstellen).
- [ ] **Step 5:** Commit `feat(wiki): read human, agent and topic pages from the whole repo`.

### Task 2: Pfad-Register und Ort einer Themenseite

**Files:**
- Create: `spine/wiki/paths.py`
- Test: `tests/test_wiki_paths.py` (neu)

**Interfaces:**
- Produces:
  - `PATHS_FILE = "_meta/paths.toml"`; `class PathsFileError(ValueError)` (Meldung beginnt mit `_meta/paths.toml`).
  - `load_paths(repo: Path) -> dict[str, str]`: fehlt → `{}`; Tabelle `[paths]`, Schlüssel = Themen-Id (`TOPIC_PATH`
    oder `SEGMENT`), Wert = relativer Pfad auf `.md`, der das Repo nicht verlässt und nicht unter `chats/` oder einem
    `_`-Ordner liegt; sonst `PathsFileError`. Gelesen über `refuse_linked` wie `topics.toml`.
  - `render_paths(paths: Mapping[str, str]) -> str`: Kommentarzeile („written by spine: where each topic page lies;
    move a page in the wiki, not here“), `[paths]`, je Thema eine Zeile `"<thema>" = "<pfad>"`, nach Thema sortiert.
  - `suffix() -> str` = `secrets.token_hex(3)`.
  - `creation_folder(topic: str, parent_path: str | None) -> str`: Ordner von `parent_path`, sonst erstes Segment.
  - `new_path(topic: str, folder: str, taken: Callable[[str], bool], make_suffix: Callable[[], str] = suffix) -> str`:
    `"<folder>/<letztes Segment>-<kürzel>.md"` (ohne Ordner: an der Wurzel), neues Kürzel, solange `taken(pfad)`;
    nach 20 Versuchen `RuntimeError`.
  - `@dataclass(frozen=True) class Located: how: Literal["here", "moved", "recreate", "adopted", "new", "paused"];
    path: str | None; copies: tuple[str, ...]`.
  - `locate(registered: str | None, found: Sequence[str], registered_taken: bool) -> Located` (`found`: Spine-Dateien
    des Themas; `registered_taken`: unter `registered` liegt eine Datei, die nicht in `found` ist). Regeln in dieser
    Reihenfolge: `registered in found` → `here`, Kopien = übrige; `registered_taken` → `adopted`, `path = None`, Kopien =
    `found`; genau eine in `found` → `moved` dorthin; mehrere → `paused`, Kopien = alle; `registered` gesetzt →
    `recreate` dort; sonst `new`.

- [ ] **Step 1: Failing tests:** Rundreise `render_paths` → Datei → `load_paths`; fehlende Datei → `{}`; Wert unter
  `chats/`, mit `..`, ohne `.md`, Schlüssel `A B` → je `PathsFileError`; `creation_folder("homelab/backup-mac",
  "homelab/homelab-aaaaaa.md") == "homelab"`, `creation_folder("garden/backup", None) == "garden"`;
  `new_path("garden/backup", "garden", taken, iter(["aaaaaa", "bbbbbb"]).__next__)` mit `taken` wahr für den ersten →
  `"garden/backup-bbbbbb.md"`; `len(suffix()) == 6`; `locate` je Fall der Regeln (sechs Tests, Namen
  `test_locate_<how>`), dazu `locate("a.md", ["a.md", "b.md"], False).copies == ("b.md",)`.
- [ ] **Step 2:** Test → FAIL.
- [ ] **Step 3:** Implementieren.
- [ ] **Step 4:** Test → PASS.
- [ ] **Step 5:** Commit `feat(wiki): topic page paths in _meta/paths.toml`.

### Task 3: Seiten als Quellen in den Seitendaten; Widersprüche

**Files:**
- Modify: `spine/wiki/pagefile.py` (`REF`, `CITE`, `_RUN`, `PageContent`, `content_chars`, `parse_page_data`, `_ref`),
  `spine/wiki/synth.py` (`page_format`, `validate_page_content`, `_ENTRIES`)
- Test: `tests/test_wiki_pagefile.py`, `tests/test_wiki_synth.py`

**Interfaces:**
- Consumes: `PAGE_REF` (Task 1).
- Produces:
  - `SOURCE_REF = rf"(?:{REF}|{PAGE_REF})"`; `CITE` und `_RUN` erkennen beide Arten; `REF` bleibt die Chat-Ref.
  - `@dataclass(frozen=True) class Conflict: subject: str; claims: tuple[Statement, ...]`.
  - `PageContent.conflicts: tuple[Conflict, ...] = ()` (letztes Feld); `content_chars` zählt `subject` und Texte.
  - `parse_page_data`: `sources` nimmt beide Ref-Arten; `content.conflicts` optional (fehlt → `()`).
  - `page_format()`: Pflichtschlüssel `conflicts`: Liste von `{subject, claims: [{text, sources}]}`.
  - `validate_page_content`: `conflicts` Pflicht; `subject` wie eine Überschrift (eine Zeile, kein Marker); jeder
    Eintrag hat mindestens zwei `claims`, jeder Claim wie ein Eintrag von `state` (Fehler
    `conflicts[0].claims: at least two claims`); Seiten-Refs gelten wie Chat-Refs, wenn sie in `allowed` stehen.

- [ ] **Step 1: Failing tests:** Seitendaten mit Quelle `@homelab/ports.md` und einem Konflikt → `dump_page_data` →
  `parse_page_data` gleich; alte Datei ohne `conflicts` liest sich mit `()`; Quelle `@` allein → `PageDataError`;
  `validate_page_content` nimmt `[@homelab/ports.md]` in `overview`, wenn erlaubt, lehnt es ab, wenn nicht; Konflikt mit
  einem Claim → `PageResultError` mit `conflicts[0].claims`; fehlender Schlüssel `conflicts` → `PageResultError`.
- [ ] **Step 2:** Tests → FAIL.
- [ ] **Step 3:** Implementieren; Testantworten in `tests/wiki_helpers.py` bekommen `"conflicts": []`.
- [ ] **Step 4:** Ganze Suite → PASS.
- [ ] **Step 5:** Commit `feat(wiki): pages as sources and contradictions in page data`.

### Task 4: Planen mit Seiten, Form und Eltern

**Files:**
- Modify: `spine/wiki/plan.py` (`Action`, `plan_page`, neue Funktionen; Modul-Docstring ohne `pages/`)
- Test: `tests/test_wiki_plan.py`

**Interfaces:**
- Consumes: `PageRecord` (Task 1), `SOURCE_REF`-Refs in `PageData.sources` (Task 3).
- Produces:
  - `Action.pages: tuple[PageRecord, ...] = ()` (nach Pfad sortiert).
  - `plan_page(topic, data, want, forced, unreadable=(), pages: Mapping[str, PageRecord] = {}) -> Action`
    (`pages`: Ref → Seite des Themas). Regeln wie heute für Chats; neu, in dieser Reihenfolge nach „a source's chat
    file cannot be read“: eine Seiten-Ref der Daten fehlt in `pages` → `rebuild "source removed"`; dann die
    Chat-Regeln (`source removed`, `changed chat`, `late chat`); dann `fold` mit den neuen Chats und den neuen oder
    geänderten Seiten (`body_fp` ≠ gespeicherter Fingerabdruck), wenn es welche gibt; sonst `keep`. Jeder `rebuild`
    trägt alle Chats und alle Seiten.
  - `page_form(chats: int, agent_pages: int) -> Literal["links", "llm"]`: `"links"` genau dann, wenn beide 0.
  - `page_parent(topic: str, with_page: Collection[str]) -> str | None`: der erste aus (`ancestors(topic)`…, erstes
    Segment, wenn `topic` ein `/` hat) in `with_page`.
  - `all_topics(model: TopicModel, tagged: Collection[str]) -> list[str]`: `page_topics(model)` ∪ `tagged`, sortiert.

- [ ] **Step 1: Failing tests:** geänderte Mensch-Seite, sonst nichts → `fold`, `chats == ()`, `pages == (seite,)`;
  neuer Chat + geänderte Seite → ein `fold` mit beiden; Seite fehlt → `rebuild "source removed"` mit allen Chats und
  Seiten; geänderter Chat + geänderte Seite → `rebuild "changed chat"`; neue Seite ohne Daten → `rebuild "new"`;
  `page_form(0, 0) == "links"`, `page_form(0, 1) == "llm"`, `page_form(2, 0) == "llm"`;
  `page_parent("homelab/backup-mac/nas", {"homelab"}) == "homelab"`,
  `page_parent("homelab/backup-mac/nas", {"homelab", "homelab/backup-mac"}) == "homelab/backup-mac"`,
  `page_parent("homelab", {"homelab"}) is None`; `all_topics` vereinigt beförderte und getaggte Themen.
- [ ] **Step 2:** Tests → FAIL.
- [ ] **Step 3:** Implementieren.
- [ ] **Step 4:** Test → PASS.
- [ ] **Step 5:** Commit `feat(wiki): plan topic pages with human and agent pages as sources`.

### Task 5: Fortschreiben mit Seiten; Prompt

**Files:**
- Modify: `spine/wiki/synth.py` (`PageWriter.fold`, `_batches`, `_message`, `_chat_block`), `spine/wiki/prompts/page.md`
- Test: `tests/test_wiki_synth.py`

**Interfaces:**
- Consumes: `PageRecord` (Task 1), `ChatRecord.author` (Task 1), `Action.pages` (Task 4), `conflicts` (Task 3).
- Produces:
  - `PageWriter.fold(topic, current, sources: Mapping[str, ChatRecord | PageRecord], chats, tally, checkpoint, *,
    pages: Sequence[PageRecord] = ())`: alle `pages` gehen ins erste Bündel, gleich wie groß; die Chats füllen die
    Bündel wie heute; `allowed` enthält die Refs der Seiten; `checkpoint` bekommt die Refs der gefalteten Chats und
    Seiten. Ohne Chats und Seiten kein Aufruf.
  - Nachricht je Bündel: Quellen auf der Seite als `- <ref> · <art> · <autor> · <datum> · <titel>` (Art `chat`,
    `human`, `agent`); dann „New or changed pages (each replaces its earlier version on the page):“ mit Blöcken
    `### <ref> · human|agent · <autor> · <updated oder none> · <titel>` und dem Rumpf; dann die Chats, deren Kopfzeile
    den Autor trägt (`### <ref> · <datum> · <autor> · <titel>`).
  - `page.md` (Wortlaut dem Bauer überlassen) verlangt zusätzlich: Rang Mensch > Chat > Agent entscheidet „state“;
    Aussagen aus einer Mensch-Seite in `state`, `decisions` und `history` wörtlich übernehmen und die Seite zitieren;
    `conflicts` nur für Aussagen verschiedener Autoren, die sich widersprechen, je Claim mit seinen Quellen; dieselbe
    Person über die Zeit ist Verlauf; ein Widerspruch bleibt in `conflicts`, solange die Quellen ihn tragen; eine
    geänderte Seite ersetzt ihre frühere Fassung.

- [ ] **Step 1: Failing tests:** `fold` mit zwei großen Chats (je über dem Budget) und einer Mensch-Seite → erster
  Aufruf enthält den Block `### @homelab/ports.md · human · tcgoellnitz` vor dem ersten Chat-Block, die Kopfzeile des
  Chats nennt `spine:tcgoellnitz`; der letzte `checkpoint` enthält `@homelab/ports.md`; eine Antwort, die
  `@homelab/ports.md` zitiert, ist gültig; `fold` nur mit einer Seite → genau ein Aufruf; `load_wiki_prompt` lädt die
  ausgelieferte `page.md`, und sie enthält `conflicts`.
- [ ] **Step 2:** Tests → FAIL.
- [ ] **Step 3:** Implementieren.
- [ ] **Step 4:** Test → PASS.
- [ ] **Step 5:** Commit `feat(wiki): fold human and agent pages into topic pages`.

### Task 6: Rendern: freie Pfade, „Geprüft“, ✓, Widersprüche, Linkliste; Sprachpakete

**Files:**
- Modify: `spine/wiki/pagefile.py` (`render_page`, `PageContext`, `validate_page`, `load_page_template`,
  `_PLACEHOLDERS`, `_REQUIRED`, `page_template_findings`, `page_path` entfällt, `data_path` bleibt),
  `spine/wiki/language.py` (`PACK_FILES`, `LanguagePack`, optionale Texte/Zählarten, Platzhalter von README/INDEX),
  `spine/wiki/lang/{de,en}/{page.md,links.md,readme.md,index.md,pack.toml}`
- Test: `tests/test_wiki_pagefile.py`, `tests/test_wiki_language.py`

**Interfaces:**
- Consumes: `PageRecord` (Task 1), `Conflict` (Task 3).
- Produces:
  - `PageContext.pages: Mapping[str, PageRecord] = {}` (Ref → Mensch- und Agenten-Seiten des Themas).
  - `render_page(data, ctx, template, *, path: str) -> str`: Links relativ zum Ordner von `path`; Kopf wie heute, aber
    `tags: [<topic_id>]` (ganzer Themenpfad, §1). Neue Platzhalter: `$checked` (jede Mensch-Seite aus `ctx.pages`:
    `✓ [Titel](pfad)`, mit ` · ` verbunden, sonst `—`) und `$conflicts` (je Konflikt `- **subject**`, darunter
    eingerückt je Claim `  - text (zitate)`; sonst `—`). Zitat einer Seiten-Ref: `[Titel](pfad)`; in einem
    Listeneintrag (Stand, Entscheidungen, Verworfen, Verlauf, Claim) bei einer Mensch-Seite mit `✓ ` davor, wenn
    `quoted(text, seite.body)`. `$sources`: Chats wie heute, dann je Seite `- [Titel](pfad) · <author> · <updated>`.
  - `quoted(text: str, body: str) -> bool`: Text ohne Marker, Leerraum zu einem Leerzeichen, getrimmt, nicht leer und
    Teilstring des ebenso behandelten Rumpfs.
  - `render_link_page(topic: str, ctx: PageContext, template: str, *, path: str) -> str`: Kopf `author: "spine"`,
    `topic_id`, `title` (`PageContent.empty(topic).title`), `description: ""`, `tags: [topic]`, `parent`, `updated`
    (neuestes `updated` der Seiten), `synthesized: false`, `sources` (Zahl der Seiten); Rumpf aus `links.md` mit
    `$title`, `$pages` (Pflicht; je Seite `- [Titel](pfad)`, mit ` — description`, wenn es eine gibt), `$subtopics`,
    `$related`.
  - `validate_page(text, headings, exists, page, *, slug=slug, synthesized: bool = True)`.
  - `load_page_template`: Platzhalter + `checked`, `conflicts`; Pflicht + `conflicts`. `load_links_template(path) ->
    str` (Platzhalter `title`, `pages`, `subtopics`, `related`; Pflicht `pages`).
  - `LanguagePack.links: str`; `PACK_FILES` + `links.md`; optionaler Text `years` (de „Chats nach Jahr“, en „Chats by
    year“); optionale Zählarten `checked` (de „{count} geprüfte Seite/Seiten“) und `agent_pages` (de „{count}
    Agenten-Seite/Seiten“), Rückfall auf `en` wie `page_from`. README-Platzhalter + `years`, INDEX-Platzhalter + `loose`
    (beide optional).
  - Ausgelieferte Pakete: `page.md` mit `**Geprüft:** $checked` (en `**Checked:** $checked`) unter der H1 und
    `## Widersprüche` (en `## Contradictions`) mit `$conflicts` vor `## Entscheidungen`; `links.md` je Sprache;
    `readme.md` ersetzt den festen Link auf `chats/` durch `$years`; `index.md` bekommt `## Seiten ohne Thema` (en
    `## Pages without a topic`) mit `$loose`.

- [ ] **Step 1: Failing tests:**
  - `test_render_at_free_path`: Seite unter `homelab/backup-mac-7f3a9c.md` verlinkt `chats/2026/x.md` als
    `../chats/2026/x.md`; Kopf hat `tags: ["homelab/backup-mac"]`; `validate_page` ohne Befund.
  - `test_checked_only_for_verbatim_quotes` (Review Focus): Mensch-Seite mit Rumpf „Hindsight läuft auf Port 8888.“;
    `state`-Eintrag mit genau diesem Text und Quelle `@homelab/ports.md` → Zeile enthält `✓ [Ports](ports.md)`;
    Eintrag „Hindsight nutzt 8888“ mit derselben Quelle → Link ohne `✓`; Marker im `overview` → nie `✓`.
  - `test_conflicts_rendered`: ein Konflikt mit Claim aus Mensch-Seite und Chat → Abschnitt `## Widersprüche` mit
    `- **Port von Hindsight**` und zwei eingerückten Zeilen, Datum des Chats verlinkt; ohne Konflikt `—`.
  - `test_link_page`: zwei Mensch-Seiten, eine mit `description` → `- [Ports](ports.md) — Alle Ports`; Kopf
    `synthesized: false`; `validate_page(..., synthesized=False)` ohne Befund.
  - Seitenvorlage ohne `$conflicts` → `TemplateFileError`; `links.md` ohne `$pages` ebenso; beide ausgelieferten Pakete
    laden (`tests/test_wiki_language.py`), ein eigenes Paket ohne `links.md` ist `BrokenPack`, eins ohne `years` nimmt
    das englische Wort.
- [ ] **Step 2:** Tests → FAIL.
- [ ] **Step 3:** Implementieren.
- [ ] **Step 4:** Ganze Suite → PASS (Aufrufe von `render_page` und `page_path` vorerst in `pages.py` auf
  `path=f"pages/{topic}.md"` stellen; Task 7 ersetzt das).
- [ ] **Step 5:** Commit `feat(wiki): render topic pages at free paths, checked links, contradictions, link lists`.

### Task 7: Der Seitenschritt: freie Ordner, Erkennung am Kopf, Adoptieren, Formen

**Files:**
- Modify: `spine/wiki/pages.py` (`PageSetup`, `PageStatus`, `PagesReport`, `update_pages`, `_View`, `_Step`; Docstrings
  ohne „pauses“), `spine/sink/wiki.py` (`regenerate`: Themen aus `all_topics`)
- Test: `tests/test_wiki_pages.py`, `tests/test_sink_wiki.py`

**Interfaces:**
- Consumes: alles aus Task 1–6.
- Produces:
  - `PageSetup.suffix: Callable[[], str] = paths.suffix` (Tests geben feste Kürzel).
  - `PageStatus`: `path` aus dem Register; neu `form: str` (`"links"`/`"llm"`), `chats: int`, `pages: tuple[PageRecord,
    ...]` (Mensch- und Agenten-Seiten des Themas).
  - `PagesReport`: neu `copies: tuple[tuple[str, str], ...]` (Pfad, Thema), `broken_links: tuple[tuple[str, str],
    ...]` (Seite, Ziel), `without_author: tuple[str, ...]`, `unreadable_pages: tuple[tuple[str, str], ...]`,
    `loose: tuple[PageRecord, ...]` (Seiten ohne gültigen Tag), `deleted_paths: tuple[str, ...]`; ungültige Tags als
    `problems` (`<pfad>: tag '<tag>' is no topic path`).
  - Umbenennen (Alias in `topics.toml`): die `topic_id` aus dem Kopf (ab zwei Segmenten) und die Schlüssel des Registers
    gehen durch `canonical`, so behält ein umbenanntes Thema Ort und Namen seiner Seite; fallen zwei Schlüssel auf eine
    Id, gilt der, der ihr gleicht, sonst der erste nach Sortierung, und die Datei des anderen steht als Kopie in
    `review.md`.
  - Ablauf je Lauf: `scan_pages(root, read_ignore(root))`, `tagged`, `load_paths`; Themen = `all_topics`; Ort je Thema
    über `locate`, Themen nach Zahl der Segmente (Eltern zuerst): `adopted` → `new_path` im Ordner des gemerkten Pfads;
    `new` → `new_path(…, creation_folder(topic, Pfad von page_parent))`; `paused` → das Thema wird weder gefaltet noch
    gerendert; `taken` prüft Groß-/Kleinschreibung ignorierend gegen Dateien auf der Platte und die in diesem Lauf
    vergebenen Pfade. Form über `page_form(chats, agent_pages)`: `llm` → planen, falten, teilen, `render_page`;
    `links` → `render_link_page`, vorhandene Seitendaten löschen, kein Aufruf. Geschrieben wird nur, wo keine Datei liegt
    oder Spines Datei dieses Themas (sonst Fehler des Themas `path taken`). Verwaiste Themen: Datei unter dem gemerkten
    Pfad löschen, wenn sie Spines Seite dieses Themas ist, Seitendaten löschen, Eintrag entfernen (`deleted_paths`).
    Am Ende `_meta/paths.toml` schreiben. Linkprüfung jeder Mensch-/Agenten-Seite (`exists`: Datei im Repo nach dem
    Schritt).
  - `_View.foreign` und das Pausieren fremder Themen entfallen; `PagesReport.foreign` bleibt für Chat-Dateien, die ein
    Teilen nicht umschreibt.
  - `WikiSink.regenerate(topics)`: gültig ist jedes Thema aus `all_topics` (auch ein Tag-Thema).

- [ ] **Step 1: Failing tests** in `tests/test_wiki_pages.py` (mit dem Fake-Client der Datei und Kürzeln
  `aaaaaa`, `bbbbbb`, `cccccc` …):
  - `test_new_pages_beside_parent`: Mensch-Seite `homelab/ports.md` mit `tags: ["homelab"]`, beförderte Chats in
    `homelab/backup-mac` → `homelab/homelab-aaaaaa.md` ist Linkliste ohne Aufruf, `homelab/backup-mac-bbbbbb.md`
    LLM-Seite mit Elternlink `homelab-aaaaaa.md`; `load_paths` hat beide.
  - `test_moved_page_written_where_it_lies` (Review Focus): nach einem Lauf `homelab/backup-mac-bbbbbb.md` nach
    `infra/backup.md` verschieben, neuer Chat → nächster Lauf schreibt `infra/backup.md`, am alten Pfad liegt nichts,
    Register zeigt `infra/backup.md`, die Linkliste `homelab` verlinkt `../infra/backup.md`.
  - `test_copy_left_and_reported`: Kopie nach `other/copy.md` → Kopie Byte für Byte gleich, `report.copies ==
    (("other/copy.md", "homelab/backup-mac"),)`, das Original wird weiter geschrieben.
  - `test_adopted_page_gets_new_page_beside_it` (Review Focus): `author` der Seite auf `tcgoellnitz` und ein neuer
    Chat im selben Lauf → adoptierte Datei Byte für Byte gleich; neue Seite `homelab/backup-mac-cccccc.md`; der Aufruf
    enthält den Block der adoptierten Seite (Quelle über `tags: ["homelab/backup-mac"]`).
  - `test_changed_human_pages_fold_once`: zwei getaggte Mensch-Seiten geändert und ein neuer Chat → genau ein Aufruf,
    Seitendaten `reason` unverändert, `since_regen` + 3.
  - `test_facts_wiki_without_chats` (Review Focus): nur Mensch-Seiten in `homelab/`, `kitchen/` → null Aufrufe, zwei
    Linklisten, keine Seitendaten.
  - `test_renamed_topic_keeps_its_page`: `homelab/backup-mac` wird in `topics.toml` Alias von `homelab/backup` →
    nächster Lauf schreibt dieselbe Datei `homelab/backup-mac-bbbbbb.md` (jetzt `topic_id: "homelab/backup"`), keine
    neue Datei, Register-Schlüssel `homelab/backup`.
  - `test_registered_missing_recreated`, `test_two_copies_none_registered_pause` (keine Datei geschrieben, beide in
    `copies`), `test_orphan_deleted_only_if_spines` (eine adoptierte verwaiste Seite bleibt), `test_links_form_drops_page_data`
    (alle Chats weg, Mensch-Seite bleibt → Seitendaten gelöscht, Linkliste am selben Pfad).
  - In `tests/test_sink_wiki.py`: `regenerate(["kitchen"])` auf einem Tag-Thema wirft nicht.
- [ ] **Step 2:** Tests → FAIL.
- [ ] **Step 3:** Implementieren; Tests, die `pages/<thema>.md` erwarten, auf Register-Pfade umstellen (Helfer
  `page_file(repo, topic)` in `tests/wiki_helpers.py`: Pfad aus `load_paths`).
- [ ] **Step 4:** Ganze Suite → PASS.
- [ ] **Step 5:** Commit `feat(wiki): topic pages in free folders, found by their head, adoptable`.

### Task 8: Commit und Merge erkennen Themenseiten am Kopf

**Files:**
- Modify: `spine/wiki/repo.py` (`WIKI_PATHS`, `commit_all`, `check_case`-Docstring), `spine/wiki/remote.py`
  (`_GENERATED`, `merge_remote`, `_adopted`, neue `_topic_pages`), `spine/sink/wiki.py` (`_finish`: `commit_all(…,
  pages=report.deleted_paths)`)
- Test: `tests/test_wiki_repo.py`, `tests/test_wiki_remote.py`, `tests/test_sink_wiki.py`

**Interfaces:**
- Consumes: `load_paths` (Task 2), `may_change`, `PagesReport.deleted_paths` (Task 7).
- Produces:
  - `WIKI_PATHS` ohne `:(glob)pages/**/*.md`, mit `_meta/paths.toml`.
  - `commit_all(repo, message, *, author=None, pages: Collection[str] = ())`: committet zusätzlich
    `:(literal)<pfad>` für jeden Pfad aus `pages` und jeden Wert von `load_paths(repo)`, dessen Datei fehlt oder
    `may_change` erfüllt. `commit_pending` erbt das.
  - `_GENERATED` ohne `pages/.+`, mit `_meta/paths\.toml`; `_topic_pages(repo, files) -> set[str]`: konfliktbehaftete
    Dateien außerhalb `_GENERATED`, deren Stufe 2 eine Themenseite ist (`kind_of(author) == "topic"`) und deren Pfad ein
    Wert der eigenen `_meta/paths.toml` ist (Stufe 2, wenn sie selbst im Konflikt steht, sonst `HEAD`). Ein Merge löst
    sich selbst, wenn jede Konfliktdatei in `_GENERATED` oder `_topic_pages` liegt; `_adopted` prüft alle diese
    Themenseiten (nicht mehr das Präfix `pages/`).

- [ ] **Step 1: Failing tests:** nach einem Lauf sind `homelab/backup-mac-aaaaaa.md` und `_meta/paths.toml`
  committet; eine Mensch-Seite mit uncommitteter Änderung bleibt uncommittet; eine im Klon adoptierte, noch nicht
  committete Themenseite (`author` geändert) bleibt nach dem Lauf uncommittet (Review Focus); eine verwaiste gelöschte
  Seite ist mit gelöscht committet. Merge: Konflikt in `homelab/backup-mac-aaaaaa.md`, fremde Seite adoptiert → ihre
  Fassung bleibt, Merge committet; fremde Seite Spines → eigene Fassung; Konflikt in einer Mensch-Seite → Abbruch mit
  `conflict in <pfad>`, Baum wie vorher.
- [ ] **Step 2:** Tests → FAIL.
- [ ] **Step 3:** Implementieren.
- [ ] **Step 4:** Ganze Suite → PASS.
- [ ] **Step 5:** Commit `feat(wiki): commit and merge topic pages by their head and _meta/paths.toml`.

### Task 9: INDEX.md, README.md, review.md, wiki-schema.toml

**Files:**
- Modify: `spine/wiki/report.py` (`render_index`, `render_readme`, `render_review`, `_NOT_SPINES`, `_page_line`),
  `spine/wiki/pagefile.py` (`render_wiki_schema`), `spine/sink/wiki.py` (`_write_derived`, `_foreign_paths`),
  `spine_app/queries/overview.py` (`_count_topics`)
- Test: `tests/test_wiki_report.py`, `tests/test_sink_wiki.py`, `tests/test_app_overview.py`

**Interfaces:**
- Consumes: `PagesReport`/`PageStatus` (Task 7), `read_ignore` (Task 1), `load_paths` (Task 2), Pakete (Task 6).
- Produces:
  - `render_index(model, chats, pages, rules, pack, *, loose: Sequence[PageRecord] = ())`: der Baum umfasst jedes
    Thema mit Seite (auch Tag-Themen ohne Modell-Eintrag, deren Zeile statt Chats und Daten die Zahl der Seiten nennt,
    `pack.count("checked"/"agent_pages", …)`), gruppiert nach erstem Segment, eingerückt nach `page_parent`; unter jeder
    Themenzeile eingerückt ihre Mensch- und Agenten-Seiten als `- [Titel](pfad)` (Agenten mit ` · agent:<client>`);
    `$loose` listet `loose` (sonst `- <pack.none>`).
  - `render_readme(...)`: Zeilen je Tag und „zuletzt dazugekommen“ mit Tag-Themen (Datum: letzter Chat, sonst
    neuestes `updated` der Seiten); `$years` = ` · [<years>](chats/)` nur, wenn es Chats gibt, sonst `""`.
  - `render_review(..., *, unreadable_pages=(), copies=(), broken_links=(), without_author=(), links=None)`: neue
    Abschnitte, ungekürzt: „Copies“ (Hinweis „a copy of a topic page? Put your name in `author` to keep it.“; Zeile
    `- <pfad>: copy of **<thema>**`), „Broken links“ (`- <seite> → <ziel>`), „Without author“ (`- <pfad>`; Hinweis:
    Spine reads them as a person's pages), „Unreadable front matter“ (ersetzt „Not written: not spine's“; Zeile mit
    Grund und ✎-Link). Adoptierte Seiten erscheinen nirgends als Befund.
  - `render_wiki_schema(forge, keep: Sequence[str] = ())`: `ignore` der Vorlage, dann die Globs aus `keep`, die dort
    fehlen, in ihrer Reihenfolge; der Sink übergibt `read_ignore(root)`.
  - `_count_topics` zählt die Einträge von `_meta/paths.toml` (None ohne die Datei).

- [ ] **Step 1: Failing tests:** INDEX einer Wiki ohne Chats mit `kitchen/seitan.md` (`tags: ["kitchen"]`) und
  `loose.md` (Tag `a/b?`) → Zeile mit Link auf `kitchen/kitchen-aaaaaa.md`, darunter `[Seitan](kitchen/seitan.md)`,
  Abschnitt „Seiten ohne Thema“ mit `[loose](loose.md)` (Review Focus); README ohne Chats enthält kein `chats/`, mit
  Chats `[Chats nach Jahr](chats/)`; `review.md` mit je einem Eintrag der vier neuen Abschnitte und ohne „Not written“;
  vorhandene `wiki-schema.toml` mit `ignore = [..., "skill/**"]` behält `skill/**` nach einem Lauf; `_count_topics` = 2
  bei zwei Einträgen.
- [ ] **Step 2:** Tests → FAIL.
- [ ] **Step 3:** Implementieren.
- [ ] **Step 4:** Ganze Suite → PASS.
- [ ] **Step 5:** Commit `feat(wiki): index, readme and review for pages from every source`.

### Task 10: Jede Wiki hat einen Maintainer (Spine)

**Files:**
- Modify: `spine/wiring.py` (Aufbau des Facts-Sinks, `wiki_settings`), `spine/cli.py` (`wiki init`, `wiki settings`
  für Facts-Sinks), `spine/check.py` (`_check_settings` auch für Facts-Sinks), `spine/messages.py`
- Test: `tests/test_sink_facts.py`, `tests/test_cli_wiki.py`, `tests/test_check.py`

**Interfaces:**
- Consumes: `wiki_settings`, `present_settings`, `read_settings`, `write_settings`, `WikiSettings`.
- Produces:
  - Ein Facts-Sink wird nur mit gültiger `_meta/wiki.toml` seines Klons gebaut; sonst `SinkSetupError` mit dem
    codierten `wiki.settings_missing` (wie der Wiki-Sink), ohne einen Aufruf des LLM.
  - `spine wiki init --sink <facts-sink> [--pages yes|no]` legt nach dem Klonen fehlende Einstellungen an:
    `maintainer = author`, `accepts = ("facts",)`, `pages` wie angegeben (Vorgabe `yes`), `agents = False`; Commit und
    Push wie beim Wiki-Sink. `spine wiki settings --sink <facts-sink> …` wie beim Wiki-Sink (die Auswahl, die heute schon
    Facts-Sinks zurückgibt, `spine/wiring.py` um Zeile 95).
  - `spine check`: `_check_settings` läuft für Wiki- und Facts-Sinks.

- [ ] **Step 1: Failing tests:** Facts-Sink ohne `_meta/wiki.toml` → `wiki.settings_missing`, nichts geschrieben;
  mit `maintainer = "a:b"` → Fehler mit `_meta/wiki.toml: maintainer`; `wiki init` für einen Facts-Sink schreibt
  `accepts = ["facts"]`, eine vorhandene Datei bleibt; `wiki settings --sink facts --pages no` schreibt und committet;
  `spine check` meldet einen Facts-Sink ohne Datei als `fail`.
- [ ] **Step 2:** Tests → FAIL.
- [ ] **Step 3:** Implementieren; Facts-Fixtures bekommen eine `_meta/wiki.toml` (`write_wiki_settings` aus
  `tests/wiki_helpers.py`).
- [ ] **Step 4:** Ganze Suite → PASS.
- [ ] **Step 5:** Commit `feat(wiki): every wiki has a maintainer, the facts wiki too`.

### Task 11: App: alle Themenseiten neu bauen

**Files:**
- Modify: `spine_app/web/settings/sinks.py` (neue Route neben `save_wiki_settings`),
  `spine_app/web/templates/_settings_sinks.html`, `spine_app/i18n/{de,en}.toml`
- Test: `tests/test_app_settings_sinks.py`

**Interfaces:**
- Consumes: `start_job`, `one_step` (wie `init_wiki`), `builds_pages_in`.
- Produces: `POST /settings/sinks/<name>/regen` → `regen_wiki(name)`: nur wenn `builds_pages_in(repo, author)`
  (sonst Hinweis, kein Job); startet `start_job(t(WIKI_REGEN_TITLE), one_step(("wiki", "regen", "--sink", name,
  "--all")))`. Der Knopf „Alle Themenseiten neu bauen“ (en „Rebuild all topic pages“) steht in der Wiki-Zeile des
  Maintainers mit Rückfrage („baut jede Themenseite über das LLM neu; kostet einen Aufruf je Seite“), sonst fehlt er.

- [ ] **Step 1: Failing tests:** Knopf nur beim Maintainer mit `pages = true`; POST startet einen Job mit genau
  `("wiki", "regen", "--sink", "spine_wiki_full", "--all")`; als Nicht-Maintainer kein Job und ein Hinweis.
- [ ] **Step 2:** Tests → FAIL.
- [ ] **Step 3:** Implementieren, Texte de/en.
- [ ] **Step 4:** Ganze Suite → PASS.
- [ ] **Step 5:** Commit `feat(app): rebuild all topic pages`.

### Task 12: Einmal-Skript der Facts-Wiki: Tags und Startseite

**Files:**
- Modify: `docs/superpowers/scripts/2026-12-03-facts-wiki-umstellen.py`

Kein pytest (das Skript liegt nicht im Paket); geprüft wie in Scheibe 1 am frischen Klon von `facts_test` im Scratchpad,
ohne Push.

- [ ] **Step 1:** Erweitern (Docstring nachziehen): eine Seite ohne `tags` bekommt `tags: ["<erster Ordner,
  normalize_label>"]` als Kopfzeile (Seiten an der Wurzel keine); `README.md` in Unterordnern sind Seiten wie alle
  (`author`, `tags`); eine Wurzel-`README.md` ohne `author` wird nach `startseite-vorher.md` verschoben und bekommt
  `author` (Ziel vorhanden → Abbruch mit Meldung); die Prüfung „nur Kopfzeilen ändern sich“ lässt die `tags`-Zeile zu.
- [ ] **Step 2:** Trockenlauf am frischen Klon: `uv run python docs/superpowers/scripts/2026-12-03-facts-wiki-umstellen.py
  <klon> --name tcgoellnitz` → Diff zeigt je Seite nur Kopfzeilen, `kitchen/mains/seitan.md` bekommt `tags:
  ["kitchen"]`, `README.md` → `startseite-vorher.md`; zweiter Lauf nach `--commit` leer.
- [ ] **Step 3:** Commit `chore(facts): one-off script sets tags from the first folder and keeps the old start page`.

### Task 13: Doku und SCHEMA.md

**Files:**
- Modify: `spine/wiki/templates/SCHEMA.md`, `docs/wiki.md`, `docs/wiki-pages.md`, `docs/wiki-files.md`,
  `docs/wiki-sharing.md`, `docs/app-settings.md`, `docs/architecture.md`, `README.md`

- [ ] **Step 1:** `grep -rn "pages/\|pauses\|Not written\|maintain_pages" docs README.md spine/wiki/templates` abarbeiten:
  freie Ordner mit Kürzel, `_meta/paths.toml`, Erkennen am Kopf, Verschieben und Kopien, Adoptieren (neue Seite
  daneben), Tags als Themen, Linkliste, „Geprüft“/✓/„Widersprüche“, Fortschreiben, Linkprüfung, `review.md`-Abschnitte,
  `ignore`, Maintainer jeder Wiki (auch Facts), App-Knopf. `SCHEMA.md` (Vorlage) sagt: Mensch-Seiten liegen überall
  außer `chats/` und `_…`; Spine schreibt nur Dateien mit `author: spine`/`spine:…`; wer eine Themenseite übernehmen
  will, trägt sich als `author` ein; Tags gruppieren.
- [ ] **Step 2:** Grep erneut → keine Treffer außer bewusst historischen in `docs/superpowers/`; Suite → PASS.
- [ ] **Step 3:** Commit `docs: page model, slice 2`.

## Teil B: Thalamus

### Task 14: `_meta/wiki.toml` mit Maintainer ist Pflicht

**Files:**
- Modify: `src/thalamus/sources/wiki/settings.py`, `src/thalamus/sources/wiki/check.py` (`WikiCheck._check`),
  `src/thalamus/sources/wiki/write.py` (Meldung der Ablehnung)
- Test: `tests/sources/wiki/test_settings.py`, `tests/sources/wiki/test_check.py`, `tests/sources/wiki/test_write.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class WikiSettings: maintainer: str; accepts: tuple[str, ...]; pages: bool; agents: bool`
    (Vorgaben wie Spine: `("chats",)`, `True`, `False`); `class SettingsError(ValueError)` (Meldung beginnt mit
    `_meta/wiki.toml:`).
  - `read_settings(root: Path) -> WikiSettings`: wirft `SettingsError` bei fehlender Datei („missing; every wiki needs
    one with a maintainer (spine wiki init writes it)“), Symlink, nicht UTF-8, ungültigem TOML, unbekanntem Schlüssel,
    fehlendem oder ungültigem `maintainer` (dieselben Regeln wie Spines `name_problem`: leer, Rand-Leerzeichen, `:`,
    `spine`, Steuerzeichen), `accepts` außerhalb `chats`/`facts`, `pages`/`agents` kein Bool.
  - `agents_allowed(root) -> bool`: `read_settings` gelingt und `agents` ist wahr.
  - `settings_issue(root: Path) -> Issue | None`: `Issue("SETTINGS", "error", "_meta/wiki.toml", 1, <Meldung>, "the
    wiki's maintainer sets it up in Spine (spine wiki init / spine wiki settings)")`. `WikiCheck._check` hängt es an die
    Befunde, auch in einer Wiki ohne `wiki-schema.toml` (dann `schema=False`, Befund trotzdem da); die Notiz
    `wiki_issues` zählt ihn als Fehler.
  - Ablehnung beim Schreiben nennt den Grund: „<wiki> does not allow agents to write (<grund>)“.

- [ ] **Step 1: Failing tests:** fehlende Datei, `maintainer = "a:b"`, `maintainer = "spine"`, `maintainer = " x"`,
  `pages = "ja"`, unbekannter Schlüssel → je `SettingsError` mit passender Meldung; gültige Datei → Werte;
  `agents_allowed` falsch bei `agents = true` ohne `maintainer`; `<wiki>_check` einer Wiki ohne `_meta/wiki.toml` listet
  `SETTINGS`, auch ohne `wiki-schema.toml`; Schreiben in eine Wiki ohne Maintainer → Ablehnung mit Grund, Repo
  unverändert.
- [ ] **Step 2:** `uv run pytest -q tests/sources/wiki` → FAIL.
- [ ] **Step 3:** Implementieren; Test-Wikis in Fixtures bekommen eine gültige `_meta/wiki.toml`.
- [ ] **Step 4:** Ganze Suite → PASS.
- [ ] **Step 5:** Commit `feat(wiki): every wiki needs _meta/wiki.toml with a maintainer`.

### Task 15: Spines feste Dateien gehören Spine

**Files:**
- Modify: `src/thalamus/sources/wiki/pages.py` (`load_pages`), `src/thalamus/sources/wiki/page.py` (`Page.author`)
- Test: `tests/sources/wiki/test_pages.py`, `tests/sources/wiki/test_capabilities.py`

**Interfaces:**
- Consumes: `read_settings` (Task 14).
- Produces: `SPINE_FILES = re.compile(r"README\.md|INDEX\.md|SCHEMA\.md|chats/[0-9]{4}/README\.md")`; `Page` bekommt
  `assumed_author: str | None = None`, `Page.author` gibt den Wert aus dem Kopf, sonst `assumed_author`. `load_pages`
  setzt `assumed_author = "spine"` für Seiten, deren Pfad `SPINE_FILES` erfüllt und die kein `author` haben, wenn
  `read_settings(root)` gelingt und `pages` wahr ist. Damit: Vertrauen `selected` (Grund „topic page by spine“),
  `list(author="spine")` enthält sie.

- [ ] **Step 1: Failing tests:** `INDEX.md` ohne Kopf in einer Wiki mit `pages = true` → Item-Trust `selected`,
  `list_pages(author="spine")` enthält `INDEX.md`; mit `pages = false` → Vertrauen der Wiki; `README.md` mit
  `author: tcgoellnitz` → Mensch; `kitchen/README.md` → nie Spines.
- [ ] **Step 2:** Tests → FAIL.
- [ ] **Step 3:** Implementieren.
- [ ] **Step 4:** Ganze Suite → PASS.
- [ ] **Step 5:** Commit `feat(wiki): spine's fixed files count as spine's in wikis with topic pages`.

### Task 16: Anweisungen und Doku Thalamus

**Files:**
- Modify: `src/thalamus/core/routing.py` (`PAGE_AUTHORS`), `src/thalamus/sources/wiki/README.md`,
  `config.example.toml`, `docs/` (wo `_meta/wiki.toml`, `agents`, Themenseiten beschrieben sind), `README.md`

- [ ] **Step 1:** `PAGE_AUTHORS` um einen kurzen Satz ergänzen: Themenseiten (`spine`) nennen unter
  „Widersprüche“/„Contradictions“, wo Quellen sich widersprechen; ✓ markiert wörtliche Zitate geprüfter Seiten; Rang
  Mensch > Chat > Agent. README: Maintainer Pflicht, Befund `SETTINGS`, Spines feste Dateien, Themenseiten in freien
  Ordnern. U9: Reihenfolge bleibt (eine Zeile im README, warum).
- [ ] **Step 2:** `uv run pytest -q` → PASS (Tests, die den Text von `PAGE_AUTHORS` vergleichen, nachziehen;
  `tests/core/test_routing.py`).
- [ ] **Step 3:** Commit `docs: page model, slice 2`.

## Teil C: Umstellung

### Task 17: Wikis umstellen (mit OK des Users)

Kein Code. Jede Stufe mit Sichtprüfung durch den User; nichts an der echten Facts-Wiki in dieser Scheibe.

- [ ] **Step 1:** Spine-Wikis (`spine_wiki_full`, `spine_wiki_partly`, Home): Klon und Forge-Repo löschen, mit
  `spine wiki init` neu anlegen (Home `--pages no`), Lauf mit `--replay`; danach liegen Themenseiten in Ordnern nach dem
  ersten Segment mit Kürzel, kein `pages/`, `_meta/paths.toml` vorhanden, `review.md` ohne Kopien.
- [ ] **Step 2:** Agenten-Wiki: fehlt `_meta/wiki.toml`, legt der User sie im Klon an (`maintainer = "tcgoellnitz"`,
  `accepts = []`, `pages = false`, `agents = true`, Format wie Spines `dump_settings`), Commit, Push; `agent_wiki_check`
  ohne `SETTINGS`; ein Testschreiben über `agent_wiki_write`.
- [ ] **Step 3:** `facts_test`: Einmal-Skript (Task 12) → Diff zeigen, nach Ja `--commit` und Push; `spine wiki init
  --sink <facts-sink>` (schreibt nichts, Datei liegt da); zweiter Sink `provider = "wiki"` mit eigenem Klon auf
  `facts_test` (`accepts = ["facts"]` aus der Datei), ein Lauf: null LLM-Aufrufe, Linklisten je Bereich, `README.md`
  und `INDEX.md` erzeugt, `startseite-vorher.md` unverändert; `facts_test_check` ohne neue Fehler.
- [ ] **Step 4:** Echte Facts-Wiki erst am Prüfpunkt vor dem Merge nach `develop` (wie vereinbart).
- [ ] **Step 5:** Dr.Thimble-Build aus beiden Branches und installieren, wie beim Fakten-Abgleich; neues Thalamus erst
  nach dem Neuaufbau der Spine-Wikis starten (Ruling aus Scheibe 1).
