# Übergabe: ein Seitenmodell für alle Wikis (Stand 2026-12-03)

Zusammenfassung für die nächste Session: was gebaut ist, was entschieden ist, und was als Nächstes zu
brainstormen ist. Liegt gleich in `spine` und `thalamus` (Branch `feature/fakten-abgleich` in beiden).

## Wo wir stehen

**Gebaut und installiert** (Dr.Thimble-Build `DrThimble-26l02w05`, aus `feature/fakten-abgleich` beider Repos; `develop`
nur für Notfälle):

- **Fakten-Abgleich** (Facts-Sink, `provider = "facts"`): harte Fakten aus Chats in einen Eingangskorb der SSOT,
  Zuordnung zu Seiten der Facts-Wiki, je Seite exakte Änderungsvorschläge des LLM, Ja/Nein auf der App-Seite
  „Unbestätigte Fakten“. Spine schreibt nur, was ein Mensch gesehen und bestätigt hat (Commit direkt, kein PR).
  Spec: `docs/superpowers/specs/2026-12-01-fakten-abgleich-design.md` (gilt „wie gebaut“).
- App: kompakter Diff (±1 Zeile, „Mehr Kontext“ in der Kopfzeile mit Dateiname und Forge-Link), Fakten per ✗
  markieren und gemeinsam ablehnen (Ja dann ausgegraut), Rücksprung zur Datei, Lücken-Zeile „…“.
- Schutz: Zahlen-Schutz (jede Zahl des Fakts in einer geänderten Zeile), Leerzeichen am Zeilenende verziehen
  (`fit_old`), Teil-Verwerfen ungültiger Edits (`FACTS DROPPED`), kurze Begründung, symbolische Links nie gelesen.
- Korb: Grabsteine (`confirmed`, `rejected`, `same`, `unrouted`, `failed`) altern ab Entscheidung; `failed` ruht bis
  zu einem neuen Wert; eine neue Seite öffnet alle `unrouted` wieder (`fact_pages`).
- LLM-Modi: „Standard“ (`[enrich]`, Anreicherung und Themenseiten) und „Streng“ (`[enrich.strict]`, Fakten-Abgleich,
  Vorgabe `temperature 0.2`), fest zugeordnet, als Tabelle unter Verarbeitung › Erweitert.
- Mehrere Facts-Sinks nebeneinander (je eigener Korb, Tags-Filter) sind getestet.

**Testumgebung:** Der Facts-Sink läuft gegen die Kopie `tcgoellnitz/facts_test` (nicht die echte Facts-Wiki). Die
SSOT wurde für `failed`/`settled_from` einmal von Hand umgebaut; Sicherung `spine.db.vor-failed`, die Konfiguration
vor dem Facts-Sink `spine.toml.vor-facts` (beide im Instanzordner). Kein mehrwöchiger Testlauf: Wir bauen weiter.

**Ledger** mit allen Entscheidungen und offenen Kleinigkeiten: `.superpowers/sdd/2026-12-01-fakten-abgleich/progress.md`
(spine).

## Leitlinien des Users

- **KISS:** Komplexität dem Ziel angemessen und wartbar; Vereinfachungen von sich aus vorschlagen; lieber zwei, drei
  klare Sonderfälle als eine Option, die alles abdeckt.
- **Fakten sind heilig:** Nichts ändert die Facts-Wiki ohne Ja eines Menschen in der App; eine Bestätigung im Chat
  zählt nicht.
- Erst besprechen, dann bauen. Sauber einbauen, keine Kompatibilitätsschichten, keine Parallelstrukturen.
- Verbesserungen gehen in die Vorgaben für alle Nutzer, nicht in eine persönliche Konfiguration.
- Zwei Leser jeder Wiki: Agenten (über Thalamus) und Menschen (Forgejo/GitLab im Browser).

## Das Zielbild (entschieden: A, „wenn die Komplexität nicht explodiert“)

**Ein Seitenmodell für alle Wikis.** Jede Seite hat einen Besitzer:

- **KI:** Spine schreibt die Seite selbst aus den Chats (wie die Spine-Wikis heute).
- **Mensch:** Spine schlägt nur Änderungen vor, der Mensch bestätigt (wie die Facts-Wiki heute).
- **Gemischt (Mensch und KI), der Mensch hat Vorrang:** Idee des Users, noch kein klares Bild. Vermutlich die Antwort
  auf Prio 4.

Neue Facts-Seiten, Prio 4 und die Facts-Wiki sollen ein Mechanismus werden, mit anderem Template und anderem Prompt
je Seitentyp.

**Warum Prio 4 weiter gebraucht wird (Worte des Users, sinngemäß):** Spine-Wikis nehmen alle Erfahrungen aus allen
Chats auf. Was aber, wenn in Chats völliger Irrsinn stand oder etwas überholt ist? Oder mehrere Nutzer schreiben an
einer Wiki, und einer baut Müll, nimmt seine Chats aber nicht heraus und korrigiert sie nicht? Facts-Wikis sind
dagegen eher klein und auf begrenzte Themen ausgerichtet; nicht jede vorgeschlagene Seite wird übernommen.

**Unterschiede, die das Modell tragen muss:**

- Facts-Seiten werden selten neu angelegt, meist ergänzt.
- Facts-Seiten entstehen nicht nur aus Chats: Rezepte kommen meist aus der Familie, aus eigenen Versuchen, aus Büchern
  oder von Webseiten; eine KI mag mal eins recherchieren. Chats sind eine Quelle unter vielen.
- Facts-Themenseiten bekommen einen eigenen Prompt (nur dauerhafte Fakten, Form der Facts-Wiki).
- Tags gehören in den Kopf der Seite (Front Matter), nicht in Ordnernamen: Ordner als Tags würden Format und Tags
  zugleich festschreiben.
- Eine Spine-Themenseite darf beim Entwurf einer Facts-Seite Hintergrund sein, kopiert wird nichts.

## Bausteine, die es schon gibt (Schnittpunkte)

- **Auslöser:** Die Spine-Wikis befördern ein Thema zur Seite ab `promote_chats = 3` Chats über `promote_days = 14`
  Tage (`spine/wiki/topics.py`, `Rules`, `build_model`). Harte Fakten tragen dieselben Themenpfade
  (`homelab/backup-mac`), der Auslöser lässt sich teilen.
- **Seitentypen:** Die Facts-Wiki hat `wiki-schema.toml` mit Typen `fact`, `recipe`, `plant` (Ordner, Pflichtabschnitte,
  Pflichtschlüssel, eigenes Alter) und `_template.md`/`SCHEMA.md`; `tags` im Front Matter ist dort schon erlaubt.
  Prio 6 (Seitentypen und Vorlagen) ist in der Facts-Wiki halb gebaut.
- **Format (Prio 1):** OKF-nah (`type`, `status`, `sources`, `generated`, `verified`, `tags`). `sources` trägt auch
  „Familie, Buch, Webseite“; ein Chat ist dann eine weitere Quelle.
- **Mensch-Seite + Vorschläge:** Der Fakten-Abgleich ist schon „Mensch besitzt, KI schlägt vor“: Korb, exakte Edits,
  Ja/Nein, Grabsteine.
- **Korrekturen (Prio 3):** Notizen über Thalamus als weitere Eingabe neben Chats. Thalamus hat schon
  `facts_wiki_propose` (per Pull Request); offen, ob das in denselben Korb und dieselbe Ja/Nein-Seite gehört.

## Offene Punkte

**Zum Brainstormen (die nächste Session):**

1. Wie sieht „gemischt, Mensch hat Vorrang“ konkret aus? Was sieht ein Leser (Mensch im Browser, Agent über Thalamus),
   wo bearbeitet ein Mensch, was passiert, wenn Chats dem Menschen widersprechen?
2. Wie wird eine Seite vom KI- zum Mensch- oder gemischten Besitz (Übernehmen per Kopie, ein Feld im Kopf, eigene Datei)?
3. Wie schützt das Modell gegen Irrsinn, Überholtes und einen Mitschreiber, der Müll baut?
4. Neue Seiten: gemeinsamer Auslöser nach Chat-Anzahl, Tags im Kopf als Filter, je Seitentyp Template und Prompt; in
   der Facts-Wiki als Vorschlag, in der Spine-Wiki direkt.
5. Welche Teile zuerst, so dass jeder Schritt für sich nützt und die Komplexität nicht explodiert?

**Kleinere offene Punkte:**

- Filter A aus dem Entwurf: Arten, die nie in den Korb gehen (Commits, Branches, Testzahlen); in der Kopie sind 354 von
  374 Fakten ohne Seite, meist Entwicklungs-Kleinkram.
- Facts-Sinks in den App-Einstellungen anlegen: bewusst aufgeschoben.
- Pull Requests ganz aus Spine entfernen (Vereinfachung, offen).
- Prüfpunkt vor dem Merge nach `develop`: Diff ansehen, auf die echte Facts-Wiki umstellen.

## Dokumente

- Notizen und Zielbild der Wiki-Upgrades (Prio 1–6): `docs/superpowers/specs/2026-12-01-wikis-zusammenfuehren-notizen.md`
- Spec Fakten-Abgleich (wie gebaut): `docs/superpowers/specs/2026-12-01-fakten-abgleich-design.md`
- Entwurf „Fakten ohne Seite“ mit Stand nach dem Gespräch: `docs/superpowers/specs/2026-12-03-fakten-ohne-seite-entwurf.md`
- Plan der ersten Scheibe: `docs/superpowers/plans/2026-12-01-fakten-abgleich.md`
