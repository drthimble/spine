# Denkmodus des Sprachmodells automatisch abschalten (Entwurf)

Status: vom Nutzer zu bestätigen. Grundlage: Befund 32 in
`docs/superpowers/reviews/2026-11-15-v2-app-erster-start-befunde.md`.

## Anlass und Ziel

Beim ersten Start einer frischen Instanz bricht die Anreicherung mit diesem Hinweis ab: „Das
Sprachmodell hat Antworten abgeschnitten. In der spine.toml unter [enrich] max_output_tokens
erhöhen oder den Denkmodus über extra_body abschalten (von Hand, siehe Hilfe beim
Sprachmodell).“ Das Modell (ExampleLLM hinter LiteLLM) denkt zuerst und verbraucht dabei die
Ausgabegrenze. Ein Nutzer kann mit dem Hinweis wenig anfangen. Er weiß weder, was `extra_body`
ist, noch, wie sein Server das Denken abschaltet.

**Ziel:** Ein neuer Nutzer trägt Endpunkt, Modell und Schlüssel ein, und die Anreicherung läuft. Denkt
das Modell, findet die App selbst heraus, wie man das abschaltet, und trägt es in die `spine.toml`
ein. Wirkt kein Weg, erhöht sie die Ausgabegrenze und sagt das.

## Ziele

- „Prüfen“ beim Sprachmodell schickt eine winzige Testfrage und erkennt, ob das Modell erst denkt.
- Denkt es, probiert die Prüfung die bekannten Wege der Reihe nach, mit je einer Testfrage. Der
  erste Weg, der wirkt, landet in `[enrich] extra_body`.
- Wirkt keiner, wird `max_output_tokens` erhöht, und die App sagt das.
- Das Prüfen läuft einmal von selbst, wenn man ein Modell einrichtet oder ändert. Das heißt: nach
  dem Speichern der Karte „Sprachmodell“, wenn `[enrich]` neu ist oder sich `base_url` oder
  `model` geändert haben. Ändert sich nur die Sprache, läuft es nicht.
- Endet ein Lauf mit abgeschnittenen Antworten, zeigt der Hinweis auf „Prüfen“ beim Sprachmodell.
  Er nennt nicht mehr `extra_body`.
- Die Liste der Wege ist eine Datei, kein Code. Kommt ein neuer Server dazu, ändert man die Datei
  und nicht das Programm.

## Nicht-Ziele

- Keine Reparatur während eines Laufs. Ein Lauf, der abbricht, bleibt abgebrochen.
  Entscheidung des Nutzers: „Nur beim Prüfen.“
- Keine Änderung der Prompts, also kein `/no_think` im Text. Die Nachrichten der Anreicherung
  stehen unter `ENRICH_VERSION`.
- Keine Formularfelder für `max_output_tokens` oder `extra_body`. Das bleibt die offene Frage in
  der Befundliste.
- Keine Erkennung der Kontextlänge des Modells.

## Anti-Ziele

Diese Dinge machten das Ganze zum Fehlschlag, selbst wenn es technisch liefe:

- Eine Einstellung ändert sich, ohne dass der Nutzer es sieht. Jede Änderung, die die App
  einträgt, steht danach in der Karte und in der `spine.toml`.
- Ein Schlüssel landet in einer Ausgabe, einem Log, auf der Seite oder in der Datei der Wege.
- `max_output_tokens` wird gesenkt oder über einen festen Deckel hinaus erhöht. Ebenso darf
  `extra_body` Schlüssel verlieren, die der Nutzer von Hand gesetzt hat.
- Prüfen läuft in einer Schleife oder schickt unbegrenzt viele Anfragen.
- Es entsteht eine zweite, versteckte Quelle für Einstellungen neben der `spine.toml`. Darum
  wurde Weg B verworfen.

## Rahmen

- Der Kern `spine/` bleibt bei der Standardbibliothek. Er hat keinen TOML-Schreiber und
  schreibt die `spine.toml` nicht.
- Die App handelt nur über die CLI als Kindprozess. Die Testanfragen schickt also der Kern. Die
  `spine.toml` schreibt die App mit ihren bestehenden Mitteln (`spine_app/config_edit.py`,
  tomlkit), die Kommentare bleiben dabei erhalten.
- Kern-Texte sind englisch, die Oberfläche ist deutsch. Doku englisch, Specs deutsch.
- Pre-v1: Ausgaben dürfen sich ändern.

## Ansätze

- **A. Der Kern findet den Weg, die App schreibt ihn ein** (gewählt). `spine check --enrich`
  testet und probiert die Wege und gibt das Ergebnis als Zeile aus, schreibt aber nichts. Nach dem
  Prüf-Job trägt die App das Ergebnis in die `spine.toml` ein. Wer nur das Terminal nutzt, liest
  die Zeile und trägt sie selbst ein. Alles bleibt sichtbar in einer Datei.
- **B. Der Kern merkt sich den Weg in einer eigenen Datei der Instanz**, die die Konfiguration
  mit einliest. Die Automatik reichte dann auch bis ins Terminal. Verworfen: Das ergäbe eine
  zweite, versteckte Quelle für Einstellungen.
- **C. Die App schickt die Testanfragen selbst.** Verworfen: Das bricht „die App handelt über die
  CLI“ und verdoppelt den Client.

Entscheidungen des Nutzers (2026-11-16): Testanfrage statt Versuch im nächsten Lauf. Automatik nur
beim Prüfen, nicht nach einem Lauf. Prüfen läuft einmal von selbst beim Einrichten. Weg A.

## Entwurf

### Kern: die Testfrage

`spine check --enrich` fragt wie bisher `/models` ab. Ist der Endpunkt erreichbar und der Schlüssel
gültig, folgt eine Testfrage mit dem eingestellten Modell und dem `extra_body` der Konfiguration.
Die Frage ist winzig, etwa „Reply with the word OK only.“, mit kleiner Ausgabegrenze und
`temperature 0`. Eine Testfrage kostet ein paar hundert Tokens.

**Das Modell denkt** (eines der Merkmale genügt):
- Die Antwort wurde abgeschnitten (`finish_reason == "length"`), auch mit leerem `content`.
- Die Nachricht trägt nicht leeren Denktext, also `reasoning_content` oder `reasoning`.
- `usage.completion_tokens_details.reasoning_tokens` ist größer als 0.
- `content` beginnt mit einem `<think>`-Block, oder vor einem `</think>` ohne öffnendes Tag
  steht Text (die Chat-Vorlage setzt `<think>` in den Prompt, etwa Qwen3-*-Thinking-2507).

**Das Modell antwortet direkt:** fertig (`stop`) mit nicht leerem `content` und keinem dieser
Merkmale. Ob die Antwort wirklich „OK“ heißt, spielt keine Rolle.

Der Client liest dafür mehr von der Antwort als heute. Die Anreicherung selbst ändert sich nicht:
Sie liest weiter nur `content`.

### Kern: die Wege

Denkt das Modell, probiert die Prüfung die Wege einer Liste der Reihe nach. Jeder Weg ist ein
Stück `extra_body`. Es wird über das vorhandene `extra_body` gelegt: Seine Schlüssel gewinnen,
andere bleiben. Mit dem Ergebnis geht dieselbe Testfrage noch einmal raus. Der erste Weg, mit dem
das Modell direkt antwortet, ist das Ergebnis. Eine Ablehnung des Servers, etwa HTTP 400 wegen
eines unbekannten Parameters, gilt als „wirkt nicht“, und der nächste Weg folgt. Höchstens so viele
Anfragen wie Wege, dazu die erste.

**Die Liste ist eine Datei.** Eine Fassung liegt beim Kern, etwa
`spine/enrich/thinking_off.json`. Ein optionaler Schlüssel in `[enrich]` nennt eine eigene Datei
und wird verankert wie `prompt`. Den Namen des Schlüssels wählt der Bauende. Jeder Eintrag hat
einen kurzen Namen für die Ausgabe und das `extra_body`-Stück. Der Schlüssel heißt
`thinking_off`, die Datei ist JSON. Die ausgelieferte Fassung, gegen aktuelle Doku geprüft:

1. `chat_template_kwargs.enable_thinking`, `{"chat_template_kwargs": {"enable_thinking": false}}`:
   vLLM und SGLang mit Qwen3, GLM und ähnlichen, auch über LiteLLM. Wirkt beim Nutzer
   (ExampleLLM über LiteLLM).
2. `chat_template_kwargs.thinking`, `{"chat_template_kwargs": {"thinking": false}}`:
   Chat-Vorlagen im Stil von DeepSeek-V3.1 (vLLM, SGLang).
3. `reasoning_effort=none`, `{"reasoning_effort": "none"}`: OpenAI (ab gpt-5.1), vLLM, LiteLLM
   und Ollama.
4. `reasoning_effort=minimal`, `{"reasoning_effort": "minimal"}`: die gpt-5-Familie von OpenAI,
   die „none“ nicht kennt.

`{"think": false}` ist nicht in der Liste: Der Endpunkt `/v1` von Ollama, den der Client
anspricht, kennt kein `think`; `reasoning_effort: "none"` deckt Ollama dort ab.

**Wirkt kein Weg:** Die Empfehlung lautet `max_output_tokens = 16384`, aber nur, wenn der
eingestellte Wert kleiner ist. Das ist der Wert, der beim Nutzer gewirkt hat. Er lässt bei der
Vorgabe `max_input_tokens = 100000` in einem Kontext von 128k noch Platz. Mehr erhöht die App
nicht von selbst; die Hilfe nennt den Rest. Ist der Wert schon 16384 oder größer, gibt es keine
Empfehlung, nur die Feststellung „denkt; lässt sich nicht abschalten“.

### Kern: die Ausgabe

`spine check --enrich` bleibt eine Zeile pro Prüfung (`ok`, `warn` oder `fail` mit Text). Neu:

- „answers directly“: `ok`.
- „thinks first; turn it off with [enrich] extra_body = {…}“: `warn`, das Ergebnis als
  TOML-Inline-Tabelle, die man so in die Datei kopieren kann.
- „thinks first, no known way turns it off; set [enrich] max_output_tokens = 16384“: `warn`.
  Ohne Empfehlung lautet sie „thinks first and no known way turns it off“. Keine Zeile der
  Prüfung enthält „raise [enrich] max_output_tokens“, das Merkmal von `LENGTH_ERROR`.
- Die Testfrage selbst scheitert, etwa weil das Modell unbekannt ist oder eine Zeitüberschreitung
  auftritt: `fail` mit dem Grund, wie heute bei der GET-Anfrage.

Für die App gibt es zusätzlich eine maschinenlesbare Zeile mit festem Präfix und einem
JSON-Objekt, etwa `extra_body` oder `max_output_tokens`. Das Präfix ist eine gemeinsame Konstante
im Kern, so wie `RUN_WIKI_INIT` und `LENGTH_ERROR` heute, mit einem Kommentar, dass die App darauf
achtet. Die genaue Form wählt der Bauende. Die Zeile enthält nie den Schlüssel.

Eine Testfrage hat eine eigene Zeitgrenze. `PROBE_TIMEOUT` (10 s) ist für eine Antwort des Modells
zu knapp. Den Wert wählt der Bauende, etwa 60 s.

Nach der Bauprüfung festgelegt:
- Nur eine Ablehnung der Anfrage (HTTP 400 oder 422) zählt als „dieser Weg wirkt nicht“.
  Zeitüberschreitung, HTTP 429 oder 5xx beenden das Prüfen als `fail` mit dem Grund. Sie sagen
  nichts über den Weg.
- Das `extra_body`-Stück wird tief verschmolzen: `chat_template_kwargs` des Wegs ergänzt die
  vorhandenen `chat_template_kwargs`, statt sie zu ersetzen.
- Die maschinenlesbare Zeile bleibt eine Zeile, auch wenn ein Fehlertext des Servers
  Zeilenumbrüche enthält. Sie nennt das geprüfte Modell, damit die App vergleichen kann.

### App: nach dem Prüfen

- **Nach dem Job:** Endet der Prüf-Job des Sprachmodells mit der maschinenlesbaren Zeile, trägt
  die App das Ergebnis in die `[enrich]` der `spine.toml` ein. Ein `extra_body`-Stück wird mit dem
  vorhandenen `extra_body` verschmolzen: Seine Schlüssel gewinnen, die anderen bleiben.
  `max_output_tokens` wird nur erhöht. Ist schon alles so eingetragen, schreibt sie nichts.
- **Wann geschrieben wird:** Ob die App beim Ende des Jobs schreibt (etwa im Runner) oder beim
  nächsten Seitenaufruf, entscheidet der Bauende. Es soll genau einmal geschrieben werden, und ein
  GET darf nichts schreiben.
  *Entscheidung des Entwurfs nach der Bauprüfung:* Geschrieben wird im Runner, bevor der Job als
  beendet gilt. Vorher vergleicht die App, ob das geprüfte Modell noch das eingetragene ist; hat
  es sich inzwischen geändert, schreibt sie nichts.
- **Was die Karte zeigt** (Entscheidung des Entwurfs; die Seite hat kein Gedächtnis für
  Prüfergebnisse, und eine zweite Quelle soll es nicht geben):
  - *Einmal, nach dem Prüfen:* Unter der Ausgabe des Prüf-Jobs steht ein deutscher Hinweis, wie
    heute die Hinweise aus `RUN_HINTS`. Etwa: „Denkmodus abgeschaltet
    (chat_template_kwargs.enable_thinking) und in der spine.toml eingetragen.“ Oder: „Das Modell
    denkt und lässt sich nicht abschalten; max_output_tokens auf 16384 erhöht.“ Oder: „Das Modell
    antwortet direkt.“ Er verschwindet mit dem nächsten Job, wie jede Ausgabe dort.
  - *Dauerhaft:* Die eingeklappte Zeile Stand der Karte liest die `spine.toml`. Trägt `extra_body`
    einen Weg der Liste, steht dort „Denkmodus aus“. Dafür liest die App die Liste der Wege über
    den Kern. „Antwortet direkt“ steht nicht dauerhaft da, dafür gibt es keine Quelle.
  - Kein Anzeigefeld für `extra_body` oder `max_output_tokens`: Das bleibt die offene Frage aus
    Befund 8.

### App: einmal von selbst beim Einrichten

Ist `[enrich]` neu, oder haben sich `base_url` oder `model` geändert, startet die App nach dem
Speichern der Karte „Sprachmodell“ den Prüf-Job von selbst. Andere Formulare und eine Änderung nur
der Sprache lösen ihn nicht aus. Läuft schon ein Job, startet sie keinen und sagt das in der
Bestätigung: „Gespeichert. Das Prüfen läuft nicht von selbst, weil gerade ein Lauf läuft; drück
später auf Prüfen.“

### App: Wechsel des Modells

*Entscheidung des Entwurfs nach der Bauprüfung.* Das Problem: Ein Weg, der für das alte Modell
eingetragen wurde, kann beim neuen Server stören. Ein Server im OpenAI-Stil antwortet etwa mit
HTTP 400 auf ein unbekanntes `chat_template_kwargs`. Dann scheiterte schon die erste Testfrage.

Die Lösung: Ändern sich `base_url` oder `model`, nimmt die App beim Speichern aus `extra_body`
jeden Schlüssel, den ein Weg der Liste setzt, mit genau dem Wert dieses Wegs. Das sind die
Denkmodus-Einstellungen für das alte Modell. Andere Schlüssel bleiben, `max_output_tokens` bleibt.
Das Prüfen danach findet den Weg für das neue Modell. Ein Schlüssel, der von Hand gesetzt wurde
und genau einem Weg gleicht, zählt dabei als einer der Wege, denn er dient demselben Zweck. Der Kern
bekommt keinen eigenen Rückzug „ohne diese Schlüssel noch einmal“. Wer nur das Terminal nutzt und
das Modell von Hand wechselt, nimmt die Zeile selbst heraus. Die Doku sagt das.

### Bewusst eingeschaltetes Denken

*Entscheidung des Entwurfs nach der Bauprüfung.* Ein Opt-out gibt es nicht. „Prüfen“ schaltet
das Denken ab, wenn es kann, denn das ist der Zweck. Wer das Denken für die Anreicherung bewusst
will, etwa `chat_template_kwargs = { enable_thinking = true }` und ein hohes
`max_output_tokens`, drückt nicht auf Prüfen. Er stellt es nach einem Wechsel des Modells wieder
ein. Das Prüfen von selbst läuft nur beim Einrichten oder Wechseln des Modells. Die Doku sagt das.

### App: Hinweis nach einem abgeschnittenen Lauf

Der Hinweis in `RUN_HINTS` zum Abschneiden lautet dann etwa: „Das Sprachmodell hat Antworten
abgeschnitten, vermutlich denkt es erst. Beim Sprachmodell auf „Prüfen“ drücken: Das schaltet den
Denkmodus ab oder erhöht die Ausgabegrenze.“ Die App erkennt den Fehler weiter am Text von
`LENGTH_ERROR`. Dessen englischer Text darf auf `spine check --enrich` verweisen.

## Randfälle

- **Von Hand gesetztes `extra_body`, das schon wirkt:** Die erste Testfrage antwortet direkt,
  es wird nichts geändert.
- **Von Hand gesetztes `extra_body`, das nicht wirkt:** Die Wege werden darübergelegt, die
  übrigen Schlüssel bleiben.
- **Prüfen ohne `[enrich]` oder mit fehlender Bereichsliste:** Es läuft wie heute, mit `skip`
  oder `fail` vor jeder Testfrage.
- **Nicht erreichbarer Endpunkt oder abgelehnter Schlüssel:** `fail` bei der GET-Anfrage, wie
  heute. Dann geht keine Testfrage raus.
- **Ein Weg wirkt zwar, aber die Anreicherung schneidet trotzdem ab** (sehr lange Chats): Der
  Hinweis nach dem Lauf zeigt wieder auf Prüfen. Prüfen meldet „antwortet direkt“, und die Hilfe
  nennt `max_output_tokens`. Keine weitere Automatik.
- **Gleichzeitig von Hand geänderte `spine.toml`:** Die App schreibt wie bei jedem Formular über
  ihre bestehende Prüfung (Kern lädt die geschriebene Datei). Was sie dabei verwirft, sagt sie.

## Doku

- `docs/enrichment.md`, Abschnitt „Thinking models“: Die Testfrage von `spine check --enrich`,
  die Liste der Wege, der Schlüssel für eine eigene Liste und die Empfehlung zu
  `max_output_tokens`. Der Weg von Hand bleibt beschrieben.
- `docs/app.md`: Prüfen beim Sprachmodell (Testfrage, Eintrag, einmal von selbst nach dem
  Speichern) und der neue Hinweis nach einem Lauf.
- Befundliste: Befund 32 auf **[behoben]**, sobald umgesetzt.

## Was dem Bauenden bleibt

- Der Name des Schlüssels für eine eigene Liste der Wege und das Format der Datei (JSON oder TOML).
- Die genaue Testfrage, ihre Ausgabegrenze (ausreichend für „OK“ ohne Denken, knapp genug, dass
  ein denkendes Modell abschneidet) und ihre Zeitgrenze.
- Die Form der maschinenlesbaren Zeile und wo die App nach dem Job schreibt.
- Die genauen deutschen Texte der Karte, im Ton der bestehenden.
- Die Prüfung der ersten Fassung der Wege gegen aktuelle Doku der Server. Ein Weg, der sich nicht
  belegen lässt, kommt nicht in die Liste.
