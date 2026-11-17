# Chat-Titel: Claude Code bekommt seinen, die Freigabe zeigt ihn

**Datum:** 2026-11-17
**Status:** Freigegeben am 2026-11-17 (Nutzer: „Gut, dann freigegeben, leg los“)
**Branch:** von `v2/develop`

## 1. Worum es geht und warum

Bei der Freigabe soll der Nutzer seine alten Chats wiederfinden können. Dafür vergleicht er den
Titel, unter dem er den Chat in claude.ai oder Claude Code kennt. Heute klappt das aus zwei
Gründen nicht:

- **Claude-Code-Chats haben keinen Titel.** `spine/normalizer/claude_code.py` legt keinen `title`
  in `meta` ab. `document_title` (`spine/log.py`) nimmt deshalb die ersten 60 Zeichen der ersten
  Nachricht. Dabei haben 123 von 125 Session-Dateien einen `custom-title`-Eintrag
  (`{"type": "custom-title", "customTitle": …, "sessionId": …}`).
- **Die Freigabe-Liste zeigt den eigenen Titel nicht.** `approval_view.list_chats` ersetzt ihn
  durch den Titel des Enrichments (`_shown_title`). Den gibt es bei offenen Chats praktisch immer.

## 2. Ziele, Nicht-Ziele, Anti-Ziele

**Ziele**
- Ein Claude-Code-Chat trägt den Titel aus seiner Session-Datei.
- Die Freigabe (App-Liste, App-Detailseite, `spine approvals`) zeigt den eigenen Titel des Chats
  und, wenn es eins gibt, den Titel des Enrichments.
- „Suchen“ bzw. `--match` findet einen Chat über jeden der beiden Titel oder über seine Kennung.

**Nicht-Ziele**
- Umbenennungen nachziehen. Ein Titel bleibt auf dem Stand des ersten Einlesens. So hat es der
  Nutzer entschieden. Gemessen: In claude.ai wurde seit September kein Chat umbenannt, in Claude
  Code 2 von 123, beide früh im Chat.
- Die `summary` aus dem claude.ai-Export übernehmen: Die Zusammenfassung macht das Enrichment.
- `agent-name`-Einträge: Der Wert ist in allen 110 Dateien, die ihn haben, gleich dem letzten
  `custom-title`.

**Anti-Ziele**
- Eine neue Tabelle oder ein neues Feld in der SSOT. Das Schema von `events` bleibt unberührt.
- Eine Umbenennung, die einen zweiten Chat oder eine neue Freigabe auslöst.

## 3. Ansätze

Es gibt nur einen sinnvollen Weg. Erwogen und verworfen:

- **Titel aus dem neuesten Event lesen**, damit Umbenennungen ankommen, sobald ein Chat
  weitergeht. Das wäre billig, weil claude-chat, chatgpt und hermes den Titel schon in jedes Event
  schreiben. Aber der Nutzer will eingefrorene Titel (§2).
- **Eigene Titel-Tabelle**, damit auch Umbenennungen ohne neue Nachricht ankommen: neuer Zustand,
  der beim Export und Import sowie beim Löschen mitgeführt werden müsste. Das lohnt sich nicht bei
  so seltenen Umbenennungen.
- **Claude-Code-Titel nur ins erste Event.** Das spart fast nichts und weicht von den anderen
  Quellen ab.

## 4. Entwurf

**Claude-Code-Normalizer** (`spine/normalizer/claude_code.py`)
- `parse` nimmt aus allen Einträgen den `customTitle` des **letzten** `custom-title`-Eintrags der
  Datei, sofern er ein nicht leerer String ist. Er kommt als `"title"` in `_base_meta` und damit
  in jedes Event.
- Ohne einen solchen Eintrag gibt es keinen `title`-Schlüssel (oder `None`). `document_title`
  fällt dann wie bisher auf den Anfang der ersten Nachricht zurück.
- Die Event-IDs ändern sich nicht, weil `meta` nicht in die ID eingeht.
- Folge: Auch der `context` der Transcript-Sinks und der Kopf des Enrichments tragen jetzt den
  Titel. So ist es bei den anderen Quellen auch.
- In 121 von 123 Dateien steht der erste `custom-title` vor der ersten Antwort. Beim ersten
  Einlesen ist der Titel also fast immer schon da.

**Freigabe** (`spine/approval_view.py`, `spine/cli.py`, `spine_app`)
- `ApprovalChat` behält in `title` den eigenen Titel des Chats (`DocumentInfo.title`). Neu ist
  `summary_title: str | None`: der Titel des gespeicherten Enrichments, aktuell oder nicht, auf
  eine Zeile gebracht. Ohne Enrichment ist er `None`.
- `match` trifft, wenn der eigene Titel, der Enrichment-Titel oder die `document_id` den Text
  enthält, ohne Rücksicht auf Groß- und Kleinschreibung.
- **App-Liste** (`approvals.html`): In der Titel-Spalte steht der eigene Titel und darunter klein
  der Enrichment-Titel, wenn es einen gibt und er sich vom eigenen unterscheidet.
- **App-Detailseite** (`approval.html`): Die Überschrift zeigt den eigenen Titel, der
  Enrichment-Titel steht darunter.
- **`spine approvals`**: Die Zeile endet mit `<title>`, gefolgt von `  (<summary_title>)`, wenn es
  einen gibt.

**Doku**: `docs/sinks.md` (approvals), `docs/app.md` (Freigaben) und die Claude-Code-Quelle in
`docs/sources.md` bzw. `docs/architecture.md`, wo sie den Titel beschreiben.

**Daten**: Die heutige App-DB wird vor dem produktiven Einsatz gelöscht. Es braucht keine
Migration und keinen Neuaufbau.

## 5. Tests

- Normalizer: Datei mit mehreren `custom-title`-Einträgen ergibt den letzten als `title` in jedem
  Event. Datei ohne solchen Eintrag ergibt keinen Titel, `document_title` fällt auf den
  Nachrichtenanfang zurück. Ein leerer oder Nicht-String-`customTitle` wird ignoriert.
- Freigabe: Chat mit Enrichment hat `title` (eigener) und `summary_title` (Enrichment). Ohne
  Enrichment ist `summary_title` `None`. `match` trifft über beide Titel.
- CLI- und App-Ausgabe zeigen beide Titel. Mutationsprobe: Ein Test, der nur den Enrichment-Titel
  sucht, muss scheitern, wenn die Liste ihn nicht mehr zeigt.
- Prüfung gegen echte Daten: die Session-Dateien unter `~/.claude/projects` durch den Normalizer
  schicken und nur zählen, wie viele Chats einen Titel bekommen (erwartet: 123 von 125). Titel
  werden dabei nicht ausgegeben.

## 6. Dem Umsetzer überlassen

- Genaue Darstellung (CSS-Klasse, Abstand) der zweiten Titelzeile in der App.
- Ob `summary_title` ausgeblendet wird, wenn er gleich dem eigenen Titel ist: in der App ja, in der
  CLI egal.
