# Phase 0 — Hindsight Spike Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Beweise end-to-end auf dem Mac Mini, dass ein self-hosted Hindsight als *geteilte, von außen beschreibbare* Bank dienen kann, an die Hermes read-only (bilingual de+en) gebunden ist — bevor irgendeine Pipeline gebaut wird.

**Architecture:** Wegwerf-Spike. `hindsight-api` läuft als eigenständiger Container (Apple Container) mit multilingualem Embedder/Reranker und LLM am lokalen llama-server. Ein externer `curl`-Seeder simuliert die Pipeline und schreibt Fakten in eine Bank. Hermes wird via `external_local`-Modus recall-only an dieselbe Bank gebunden. Drei Erfolgskriterien (extern beschreibbar / REST-Interface dokumentiert / Hermes recall-only ohne Eigen-Writes) entscheiden über den Übergang zu Phase 1.

**Tech Stack:** Apple Container (`container` CLI), `ghcr.io/vectorize-io/hindsight:latest`, REST/`curl`+`jq`, lokaler llama-server (OpenAI-kompatibel), Hermes Agent (NousResearch) mit Hindsight-Plugin, `BAAI/bge-m3` + `BAAI/bge-reranker-v2-m3`.

**Ausführungsmodell:** Entwicklung auf der Dev-Maschine (dieses Repo); **Ausführung manuell auf dem Mac Mini**. Repo-Artefakte (Skripte/Configs/Templates) werden committet; Runbook-Schritte werden auf dem Mini ausgeführt und Outputs in `spike/RESULTS.md` festgehalten. „Commit"-Schritte betreffen nur Repo-Artefakte.

**Referenz-Spec:** `docs/superpowers/specs/2026-06-03-knowledge-pipeline-design.md` (§5 Phase 0).

---

## Vorbedingungen (vom Nutzer zu bestätigen, bevor Task 2 startet)

- [ ] Apple Container ist installiert und lauffähig (`container --version` gibt eine Version aus).
- [ ] llama-server läuft, ist OpenAI-kompatibel (`/v1`) und seine **von einem Container aus erreichbare** Adresse ist bekannt (LAN-IP des Mini oder Host-Gateway, *nicht* `localhost` aus Container-Sicht). Notiere `LLAMA_BASE_URL` und das `LLAMA_MODEL` (vom Server ausgelieferter Modellname).
- [ ] Hermes Agent läuft als Container auf dem Mini und sein Config-Verzeichnis (`$HERMES_HOME`) ist bekannt.
- [ ] Genug Platz für die HF-Modelle (~4.5 GB: `bge-m3` ≈ 2.3 GB + `bge-reranker-v2-m3` ≈ 2.3 GB).

---

## File Structure

```
knowledge-pipeline/
  spike/
    README.md                     # Reihenfolge + Zweck der Spike-Schritte
    hindsight.env                 # Env-Vars für den Hindsight-Container (--env-file)
    facts.de-en.tsv               # 5 bilinguale Seed-Fakten (Quelle der Wahrheit für den Seed)
    seed.sh                       # curl-POSTs der Fakten an den retain-Endpoint (Pfad aus Discovery)
    recall.sh                     # curl recall-Queries (de + en, inkl. cross-lingual)
    bank-snapshot.sh              # Bank-Inhalt dumpen (für Vorher/Nachher-Vergleich, Kriterium 3)
    hermes-hindsight.config.json  # external_local recall-only Template
    RESULTS.md                    # Paste-back-Vorlage: 3 Kriterien + 4 offene Spike-Fragen + Decision Gate
  docs/superpowers/plans/2026-06-04-phase0-hindsight-spike.md
```

Jede Datei hat eine Verantwortung: `hindsight.env` = Container-Config, `facts.*` = Testdaten, `seed.sh`/`recall.sh`/`bank-snapshot.sh` = die drei Beweis-Operationen, `hermes-*.json` = Read-Pfad-Config, `RESULTS.md` = Beweis-Protokoll.

---

## Task 1: Spike-Artefakte anlegen (Dev-Maschine)

**Files:**
- Create: `spike/README.md`
- Create: `spike/hindsight.env`
- Create: `spike/facts.de-en.tsv`
- Create: `spike/RESULTS.md`

- [ ] **Step 1: `spike/README.md` schreiben**

```markdown
# Phase 0 — Hindsight Spike (Runbook)

Ausführung **auf dem Mac Mini**. Reihenfolge:

1. `hindsight.env` ausfüllen (LLAMA_BASE_URL, LLAMA_MODEL) und Container starten (Plan Task 2).
2. REST-Interface entdecken, `seed.sh`/`recall.sh` finalisieren (Task 3).
3. Fakten seeden + Recall verifizieren (Task 4).
4. Hermes recall-only binden (Task 5).
5. Hermes-Recall + Kein-Eigen-Write verifizieren (Task 6).
6. Ergebnisse in `RESULTS.md` eintragen, Decision Gate (Task 7).

Alle Outputs in `RESULTS.md` festhalten.
```

- [ ] **Step 2: `spike/hindsight.env` schreiben**

```sh
# Hindsight standalone — Spike-Config. Vor dem Start ausfüllen (FILL).
# Nutzung mit Apple Container: entweder via --env-file spike/hindsight.env
# oder die Zeilen einzeln als -e KEY=VALUE an deinen bestehenden run-Befehl anhängen.

# ---- FILL ----
HINDSIGHT_API_LLM_BASE_URL=http://FILL-LAN-IP:8080/v1
HINDSIGHT_API_LLM_MODEL=FILL-MODEL-NAME
# --------------

HINDSIGHT_API_HOST=0.0.0.0
HINDSIGHT_API_PORT=8888
HINDSIGHT_API_LLM_PROVIDER=openai
HINDSIGHT_API_LLM_API_KEY=dummy-local

# Multilingual (de+en) — MUSS vor dem ersten Ingest stehen (bge-m3 = 1024 Dim).
HINDSIGHT_API_EMBEDDINGS_PROVIDER=local
HINDSIGHT_API_EMBEDDINGS_LOCAL_MODEL=BAAI/bge-m3
HINDSIGHT_API_RERANKER_PROVIDER=local
HINDSIGHT_API_RERANKER_LOCAL_MODEL=BAAI/bge-reranker-v2-m3
```

- [ ] **Step 3: `spike/facts.de-en.tsv` schreiben** (5 Fakten; Spalten: `id`, `lang`, `content`. Enthält cross-linguale Paare, damit Recall in der *anderen* Sprache `bge-m3` echt testet.)

```tsv
f1	de	Das Knowledge-Pipeline-Projekt nutzt SQLite als Single Source of Truth, nicht JSONL.
f2	en	The Mac Mini home lab runs containers with Apple Container instead of Docker.
f3	de	Der Hindsight-Spike bindet Hermes im external_local-Modus read-only an die Bank.
f4	en	The multilingual embedding model for the pipeline is BAAI/bge-m3 with 1024 dimensions.
f5	de	Perplexity-Chat-Exporte enthalten keine Zeitstempel, daher ts_source ingest.
```

- [ ] **Step 4: `spike/RESULTS.md` schreiben** (Paste-back-Vorlage)

```markdown
# Phase 0 Spike — Ergebnisse

## Umgebung
- container --version:
- LLAMA_BASE_URL / LLAMA_MODEL:
- Hindsight Image-Digest:

## Kriterium 1 — Bank von außen beschreibbar
- seed.sh Exit-Codes / HTTP-Status:
- recall nach Seed (Treffer ja/nein):
- [ ] ERFÜLLT

## Kriterium 2 — retain/recall REST-Interface dokumentiert
- retain Methode+Pfad:
- retain Payload (Felder):
- recall Methode+Pfad+Payload:
- [ ] ERFÜLLT

## Kriterium 3 — Hermes recall-only (bilingual) + keine Eigen-Writes
- Recall de (z. B. "Welche Datenbank nutzt das Projekt?") -> Treffer f1?:
- Recall en (z. B. "Which container runtime is used?") -> Treffer f2?:
- Cross-lingual: en-Query auf de-Fakt / de-Query auf en-Fakt -> Treffer?:
- Bank-Count vor Hermes-Gespräch:
- Bank-Count nach Hermes-Gespräch (+ Inhalt-Diff):
- Mirror-Schreibpfad beobachtet (ja/nein, was):
- [ ] ERFÜLLT

## Offene Spike-Fragen (aus Spec §8)
- exakter retain-REST-Pfad/-Payload: 
- exakter llama-server base_url Env-Var (bestätigt: HINDSIGHT_API_LLM_BASE_URL?):
- Hermes external_local config-Keys (host/url/port?):
- Lässt sich Hermes-Schreiben *vollständig* sperren?:

## Decision Gate
- [ ] 1–3 grün -> Phase 1 (Spine)
- [ ] Kriterium 3 zeigt Pollution -> Fencing-Entscheidung vor Phase 1
- [ ] Kriterium 1 rot -> Fallback (Shared Postgres) testen
```

- [ ] **Step 5: Commit**

```bash
cd ~/PycharmProjects/knowledge-pipeline
git add spike/README.md spike/hindsight.env spike/facts.de-en.tsv spike/RESULTS.md
git commit -m "spike: scaffolding (env, facts, results template, readme)"
```

---

## Task 2: Hindsight-Container starten und Health verifizieren (Mini)

**Files:**
- Use: `spike/hindsight.env`

- [ ] **Step 1: `hindsight.env` ausfüllen**

Trage in `spike/hindsight.env` `HINDSIGHT_API_LLM_BASE_URL` (von *innen* erreichbare llama-server-Adresse) und `HINDSIGHT_API_LLM_MODEL` ein.

- [ ] **Step 2: Container starten** (an den vorhandenen Basis-`run`-Befehl angelehnt; die zwei `--volume` und die Env-Vars sind die Spike-Ergänzungen)

Run (Apple Container — Flags ggf. an deinen funktionierenden Basis-Befehl angleichen):
```bash
container run -d --name hindsight \
  -p 8888:8888 -p 9999:9999 \
  --env-file spike/hindsight.env \
  --volume "$HOME/.hindsight-pg:/home/hindsight/.pg0" \
  --volume "$HOME/.hindsight-hf:/home/hindsight/.cache/huggingface" \
  ghcr.io/vectorize-io/hindsight:latest
```
Expected: gibt eine Container-ID aus, kein Fehler.

- [ ] **Step 3: Modell-Download abwarten** (erster Start lädt ~4.5 GB von HuggingFace)

Run: `container logs -f hindsight`
Expected: Log zeigt Download von `BAAI/bge-m3` und `BAAI/bge-reranker-v2-m3`, danach „application startup complete" / Server lauscht auf `:8888`. (Bei HF-Problemen: `-e HF_ENDPOINT=https://huggingface.co` ergänzen.)

- [ ] **Step 4: API-Health prüfen**

Run: `curl -s http://localhost:8888/openapi.json | jq '.info'`
Expected: JSON mit Hindsight-API-Titel/Version (Server antwortet auf `:8888`).

- [ ] **Step 5: LLM-Erreichbarkeit aus dem Container prüfen** (retain braucht den llama-server)

Run: `container exec hindsight sh -lc 'curl -s $HINDSIGHT_API_LLM_BASE_URL/models'`
Expected: JSON-Liste der vom llama-server ausgelieferten Modelle (bestätigt Erreichbarkeit + OpenAI-Kompat). Falls leer/Fehler: Adresse in `hindsight.env` ist aus Container-Sicht falsch → LAN-IP/Gateway korrigieren, Container neu starten.

- [ ] **Step 6: Health-Outputs in `RESULTS.md` (Abschnitt „Umgebung") eintragen.**

---

## Task 3: retain/recall REST-Interface entdecken und Skripte finalisieren (Mini)

Dies erfüllt **Kriterium 2** und liefert das Write-Interface für den späteren `HindsightSink`.

**Files:**
- Create: `spike/seed.sh`
- Create: `spike/recall.sh`
- Create: `spike/bank-snapshot.sh`

- [ ] **Step 1: Endpunkte auflisten**

Run: `curl -s http://localhost:8888/openapi.json | jq '.paths | keys'`
Expected: Liste der Pfade. Notiere die Pfade für **retain**, **recall** und (falls vorhanden) **Auflisten/Bank-Inhalt** (z. B. `.../retain`, `.../recall`, `.../memories`). Trage sie in `RESULTS.md` (Kriterium 2) ein.

- [ ] **Step 2: retain-Payload-Schema inspizieren**

Run (Pfad aus Step 1 einsetzen):
```bash
curl -s http://localhost:8888/openapi.json | jq '.paths["<RETAIN_PATH>"].post.requestBody.content."application/json".schema'
```
Expected: Felder wie `bank_id`, `content`, optional `context`, `timestamp`. Notiere die Pflichtfelder.

- [ ] **Step 3: `spike/seed.sh` schreiben** (Pfad/Felder aus Step 1–2 in die `RETAIN_PATH`/Payload einsetzen)

```bash
#!/usr/bin/env bash
set -euo pipefail
BASE="${HINDSIGHT_BASE:-http://localhost:8888}"
BANK="${BANK:-knowledge}"
RETAIN_PATH="${RETAIN_PATH:-/FILL/retain}"   # aus Task 3 Step 1

# Liest facts.de-en.tsv (id<TAB>lang<TAB>content) und retained jeden Fakt einzeln.
tail -n +1 "$(dirname "$0")/facts.de-en.tsv" | while IFS=$'\t' read -r id lang content; do
  [ -z "${content:-}" ] && continue
  echo "retain $id ($lang): $content"
  curl -sS -X POST "$BASE$RETAIN_PATH" \
    -H 'Content-Type: application/json' \
    -d "$(jq -nc --arg b "$BANK" --arg c "$content" '{bank_id:$b, content:$c}')" \
    -w '  -> HTTP %{http_code}\n'
done
```

- [ ] **Step 4: `spike/recall.sh` schreiben** (Pfad/Felder aus Step 1)

```bash
#!/usr/bin/env bash
set -euo pipefail
BASE="${HINDSIGHT_BASE:-http://localhost:8888}"
BANK="${BANK:-knowledge}"
RECALL_PATH="${RECALL_PATH:-/FILL/recall}"   # aus Task 3 Step 1
QUERY="${1:?usage: recall.sh \"<query>\"}"
curl -sS -X POST "$BASE$RECALL_PATH" \
  -H 'Content-Type: application/json' \
  -d "$(jq -nc --arg b "$BANK" --arg q "$QUERY" '{bank_id:$b, query:$q}')" | jq '.'
```

- [ ] **Step 5: `spike/bank-snapshot.sh` schreiben** (für Kriterium 3 Vorher/Nachher; nutzt den Auflisten-Endpoint falls vorhanden, sonst eine breite recall-Query als Proxy)

```bash
#!/usr/bin/env bash
set -euo pipefail
BASE="${HINDSIGHT_BASE:-http://localhost:8888}"
BANK="${BANK:-knowledge}"
LIST_PATH="${LIST_PATH:-}"   # aus Task 3 Step 1, falls ein Listing-Endpoint existiert
if [ -n "$LIST_PATH" ]; then
  curl -sS "$BASE$LIST_PATH?bank_id=$BANK" | jq '[.[]? ] | length as $n | {count:$n, items:.}'
else
  echo "Kein Listing-Endpoint — Proxy: recall mit breiter Query"
  "$(dirname "$0")/recall.sh" "summary of everything stored" | jq '{recall_hits: (.. | arrays | length) }'
fi
```

- [ ] **Step 6: ausführbar machen + committen**

```bash
chmod +x spike/seed.sh spike/recall.sh spike/bank-snapshot.sh
cd ~/PycharmProjects/knowledge-pipeline
git add spike/seed.sh spike/recall.sh spike/bank-snapshot.sh
git commit -m "spike: seed/recall/snapshot scripts (REST paths from openapi discovery)"
```

---

## Task 4: Fakten von außen seeden und Recall verifizieren (Mini) — Kriterium 1

- [ ] **Step 1: `RETAIN_PATH` exportieren und seeden**

Run (entdeckten Pfad einsetzen):
```bash
export RETAIN_PATH="<RETAIN_PATH aus Task 3>"
./spike/seed.sh
```
Expected: für jeden der 5 Fakten `-> HTTP 200` (oder 201). Kein 4xx/5xx.

- [ ] **Step 2: Recall auf Deutsch**

Run:
```bash
export RECALL_PATH="<RECALL_PATH aus Task 3>"
./spike/recall.sh "Welche Datenbank nutzt das Knowledge-Pipeline-Projekt?"
```
Expected: Treffer, der den Inhalt von `f1` (SQLite) widerspiegelt.

- [ ] **Step 3: Recall auf Englisch**

Run: `./spike/recall.sh "Which container runtime does the home lab use?"`
Expected: Treffer, der `f2` (Apple Container) widerspiegelt.

- [ ] **Step 4: Cross-linguale Recall** (testet `bge-m3` wirklich: englische Query auf deutschen Fakt)

Run: `./spike/recall.sh "Which embedding model does the pipeline use?"`
Expected: Treffer `f4`. Und umgekehrt: `./spike/recall.sh "Welche Container-Laufzeit nutzt das Lab?"` → `f2`.

- [ ] **Step 5: Ergebnisse eintragen.** `RESULTS.md` Kriterium 1 + Kriterium 2 abhaken, wenn Treffer plausibel.

---

## Task 5: Hermes recall-only an dieselbe Bank binden (Mini)

**Files:**
- Create: `spike/hermes-hindsight.config.json`
- Modify (auf dem Mini): `$HERMES_HOME/hindsight/config.json`

- [ ] **Step 1: external_local-Config-Keys entdecken** (genaue Schlüssel sind herstellerseitig; bestätigen)

Run (eine der Quellen):
```bash
container exec hermes sh -lc 'hermes memory setup --help' 2>/dev/null || true
container exec hermes sh -lc 'cat $HERMES_HOME/hindsight/config.json' 2>/dev/null || true
```
Expected: Aufschluss über die Keys für `mode: external_local` (Adresse/Host/Port der externen Instanz). Notiere die exakten Keys in `RESULTS.md` (offene Frage „external_local config-Keys").

- [ ] **Step 2: `spike/hermes-hindsight.config.json` schreiben** (Template; Host/Port-Key-Namen aus Step 1 anpassen)

```json
{
  "mode": "external_local",
  "host": "127.0.0.1",
  "port": 8888,
  "bank_id": "knowledge",
  "auto_retain": false,
  "auto_recall": true,
  "memory_mode": "context"
}
```
Hinweis: Der Adress-Key kann `host`/`url`/`endpoint` heißen (Step 1). Wenn Hermes in *einem anderen* Container läuft, ist `127.0.0.1` aus Hermes-Sicht falsch → die vom Hermes-Container erreichbare Adresse des Hindsight-Containers eintragen (LAN-IP des Mini bzw. Container-Netz).

- [ ] **Step 3: Config auf dem Mini einsetzen + Provider aktivieren**

Run:
```bash
container exec hermes sh -lc 'mkdir -p $HERMES_HOME/hindsight && cat > $HERMES_HOME/hindsight/config.json' < spike/hermes-hindsight.config.json
container exec hermes sh -lc 'hermes config set memory.provider hindsight'
```
Expected: kein Fehler; Provider auf `hindsight` gesetzt.

- [ ] **Step 4: Hermes-seitige Anbindung prüfen** (sieht Hermes die *extern* geschriebenen Fakten?)

Run (Hermes-CLI-Recall, exaktes Kommando ggf. aus `hermes --help` bestätigen):
```bash
container exec hermes sh -lc 'hermes memory recall "Welche Datenbank nutzt das Projekt?"'
```
Expected: Hermes gibt einen Treffer zurück, der `f1` widerspiegelt → Shared Bank read-only funktioniert.

- [ ] **Step 5: Config + Beobachtung committen / eintragen**

```bash
cd ~/PycharmProjects/knowledge-pipeline
git add spike/hermes-hindsight.config.json
git commit -m "spike: hermes external_local recall-only config template"
```

---

## Task 6: Hermes-Recall (bilingual) + Kein-Eigen-Write verifizieren (Mini) — Kriterium 3

- [ ] **Step 1: Bank-Snapshot VOR dem Hermes-Gespräch**

Run:
```bash
export LIST_PATH="<LIST_PATH aus Task 3, falls vorhanden>"
./spike/bank-snapshot.sh | tee /tmp/bank_before.json
```
Expected: ein Count/Inhalt der 5 geseedeten Fakten. Wert in `RESULTS.md` (Kriterium 3, „vor") notieren.

- [ ] **Step 2: Eine echte Hermes-Unterhaltung führen** (mehrere Turns, bewusst mit *neuen* Fakten, die NICHT geseedet wurden)

Run: in einer Hermes-Session etwas Neues erzählen, z. B. „Mein neues Projekt heißt Orion und nutzt Rust." — dann die Session beenden. (Falls `retain_async`: kurz warten.)
Expected: Hermes antwortet normal; mit `auto_retain:false` sollte dieser neue Fakt *nicht* in die Bank wandern.

- [ ] **Step 3: Bank-Snapshot NACH dem Hermes-Gespräch**

Run: `./spike/bank-snapshot.sh | tee /tmp/bank_after.json; diff <(jq -S . /tmp/bank_before.json) <(jq -S . /tmp/bank_after.json) || true`
Expected (Soll): **kein** neuer Eintrag (kein „Orion/Rust"). Falls doch → der **Mirror-/Built-in-Memory-Schreibpfad** schreibt in die Bank → in `RESULTS.md` dokumentieren (das ist Stolperstein B; betrifft Fencing in Phase 1).

- [ ] **Step 4: Bilinguale Recall über Hermes bestätigen**

Run:
```bash
container exec hermes sh -lc 'hermes memory recall "Which container runtime is used?"'
container exec hermes sh -lc 'hermes memory recall "Welches Embedding-Modell nutzt die Pipeline?"'
```
Expected: Treffer `f2` bzw. `f4` (Hermes recallt extern geschriebene Fakten in beiden Sprachen).

- [ ] **Step 5: Kriterium 3 in `RESULTS.md` abschließen** (Recall ja/nein, Eigen-Write ja/nein, Mirror-Beobachtung).

---

## Task 7: Ergebnisse konsolidieren und Decision Gate (Mini → Repo)

**Files:**
- Modify: `spike/RESULTS.md`

- [ ] **Step 1: Alle vier offenen Spike-Fragen in `RESULTS.md` beantworten** (REST-Pfad/Payload; `HINDSIGHT_API_LLM_BASE_URL` bestätigt?; external_local-Keys; Schreiben vollständig sperrbar?).

- [ ] **Step 2: Decision Gate ankreuzen.**
- 1–3 grün → **Phase 1 (Spine)** freigegeben; das dokumentierte retain-Interface fließt in den `HindsightSink` ein.
- Kriterium 3 zeigt Pollution → vor Phase 1 eine **Fencing-Entscheidung** treffen (eigene Bank für Hermes-Mirror / Mirroring aus / Mirror als legitime Quelle durch die Pipeline).
- Kriterium 1 rot → **Fallback Shared Postgres** testen (`HINDSIGHT_API_DATABASE_URL` für beide, gleiche `bank_id`), bevor das Hindsight-„single-writer"-Ziel als teuer eingestuft wird.

- [ ] **Step 3: RESULTS committen**

```bash
cd ~/PycharmProjects/knowledge-pipeline
git add spike/RESULTS.md
git commit -m "spike: results + decision gate for phase 0"
```

- [ ] **Step 4 (optional): Container aufräumen**, wenn der Spike abgeschlossen ist und du den Speicher willst.

```bash
container stop hindsight && container rm hindsight
```

---

## Erfolgskriterien (Zusammenfassung)

1. **Kriterium 1:** `seed.sh` schreibt 5 Fakten von außen (HTTP 2xx) und `recall.sh` findet sie. → Bank ist extern beschreibbar.
2. **Kriterium 2:** retain- und recall-REST-Pfad + Payload sind in `RESULTS.md` dokumentiert. → Write-Interface für `HindsightSink` bekannt.
3. **Kriterium 3:** Hermes recallt die extern geschriebenen Fakten (de+en, inkl. cross-lingual) und der Bank-Snapshot zeigt **keine** Eigen-Writes durch Hermes (oder der Mirror-Pfad ist dokumentiert). → Shared-Bank-+-recall-only-Schleife bewiesen.

Sind alle drei grün, ist die load-bearing Annahme des gesamten Projekts validiert und Phase 1 (Spine) startet mit bekanntem Sink-Interface.
