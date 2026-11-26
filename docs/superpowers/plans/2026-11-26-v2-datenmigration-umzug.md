# Daten von V1 nach V2: Umzug auf den Mini

Gehört zu `2026-11-26-v2-datenmigration.md` (Task 8), Spec
`docs/superpowers/specs/2026-11-26-v2-datenmigration-design.md`, Abschnitt „Umzug auf den Mini“.

Stand 2026-11-26. Die Migrations-Datenbank ist fertig und vom Nutzer abgenommen:

- `knowledge/v1-migration/work/` im Hauptcheckout: `spine.toml`, `spine.db`, `archive/`,
  `bericht.md`, `lauf.log`, `v1-luecken.jsonl`.
- **982 Chats, 27504 Events.** Perplexity 346, ChatGPT 40, Claude Chat 288, Claude Code 199,
  Hermes 109.
- Die Rohdaten-Ablage: `knowledge/rohdaten-ablage-2026-11-26.tar.xz` mit
  `rohdaten-ablage-2026-11-26.tar.xz.sha256` daneben.

V1 auf dem Mini bleibt, wie es ist. Nichts hier fasst V1, seine Datenbank, seine Eingangsordner
oder seine Hindsight-Bank `knowledge` an.

Platzhalter in spitzen Klammern füllst du selbst aus. Sie hängen am Mini, den diese Anleitung
nicht kennt:

| Platzhalter | Bedeutung |
|---|---|
| `<MINI>` | SSH-Ziel des Mini (Host oder Alias aus `~/.ssh/config`) |
| `<CLAUDE_CODE_ORDNER>` | der rsync-Ordner für Claude Code auf dem Mini, aufgebaut wie `~/.claude/projects` |
| `<HINDSIGHT_URL>` | die Hindsight-Adresse, wie der Mini sie erreicht |
| `<BANK>` | die **neue** Bank für V2, z. B. `knowledge_v2`; nie `knowledge` |
| `<WIKI_…>` | Name, Adressen und Branch des Forge-Wikis |

## 0. Voraussetzung: V2 auf dem Mini mit den Einleser-Fixes

Die V2 auf dem Mini muss aus `v2/develop` gebaut sein, **samt den Einleser-Fixes dieses Branches**
(`claude/spine-v2-data-migration-58ea15`, Commits bis `08e721d`). Sonst liest der Mini neue
Exporte mit den alten Einlesern. Laufende Chats bekämen dann andere IDs und würden sich gabeln.

Erst den Branch nach `v2/develop` mergen. Dann prüfen und das Paket bauen:

```bash
cd ~/PycharmProjects/knowledge-pipeline          # auf v2/develop, nach dem Merge
git merge-base --is-ancestor 08e721d HEAD && echo "Fixes drin"
cd ~/PycharmProjects/drthimble
python3 build_zip.py --spine ../knowledge-pipeline --thalamus ../knowledge-proxy
#   -> dist/DrThimble-<build>.zip
```

Installiert wird wie immer mit dem Installer: das Zip auf den Mini kopieren, entpacken, darin
`sh install.sh`. Wie der Installer arbeitet, steht im README von `drthimble`. Danach liegt
`spine` in uv's Tool-Ordner. Die App zeigt Release und Build.

Auf dem Mini prüfen, welches `spine` gemeint ist, falls V1 auch eins mitbringt:

```bash
which -a spine
uv tool dir --bin          # hier liegt das spine von V2
```

Alle Befehle unten auf dem Mini meinen das `spine` von V2. Steht vorne im `PATH` ein anderes,
den vollen Pfad nehmen: `"$(uv tool dir --bin)/spine"`.

Die Instanz ist der Ordner der App. Ohne `--config` ist das auf macOS:

```bash
INST="$HOME/Library/Application Support/spine"
```

Hat die App eine andere Instanz, steht der Pfad ihrer `spine.toml` in den Einstellungen unter
„Daten & Instanz“, Karte „Instanz“. Dann `INST` auf deren Ordner setzen. Die Instanz soll noch
nichts eingelesen haben.

Die App einmal starten (Kurzbefehl Dr.Thimble oder `spine-app`) und wieder beenden. Erst dann gibt
es `"$INST/spine.toml"`. Ohne die Datei bricht `spine restore` in Schritt 2 mit rc 2 ab.

## 1. Eigene Eingangsordner für V2

V2 löscht ein Upload, sobald seine Chats in der Datenbank stehen. Teilt V2 einen Ordner mit V1,
nimmt es V1 die Dateien weg. Darum bekommt V2 eigene Ordner, in der Instanz:

```bash
mkdir -p "$INST"/knowledge/{perplexity,chatgpt,claude-chat,hermes}
```

Claude Code ist die Ausnahme. Dieser Einleser liest nur und löscht nie. V2 liest darum direkt den
rsync-Ordner `<CLAUDE_CODE_ORDNER>`, den auch V1 liest. Diesen Ordner nie löschen oder ausdünnen.

Solange V1 parallel läuft, kommt jeder neue Export in beide Eingänge: eine **Kopie** je Instanz,
nicht verschieben.

## 2. Datenbank: Backup hier, Restore dort

Hier, auf dem Entwicklungsrechner:

```bash
cd ~/PycharmProjects/knowledge-pipeline
uv run --python 3.14 spine backup knowledge/v2-migration-db-2026-11-26.zip --only db \
  --config knowledge/v1-migration/work/spine.toml
#   backup: …/v2-migration-db-2026-11-26.zip chats=982 events=27504 approvals=0 bytes=…
ssh <MINI> 'mkdir -p ~/v2-umzug'
rsync -a --progress knowledge/v2-migration-db-2026-11-26.zip <MINI>:v2-umzug/
```

Das Backup trägt sich als Lauf in `work/spine.db` ein. Sonst ändert es nichts. `~/v2-umzug/` auf
dem Mini ist der Ablageordner für den ganzen Umzug, ohne Leerzeichen im Pfad.

Dort, auf dem Mini. Erst die App beenden, dann Vorschau, dann wirklich:

```bash
spine-app --quit --config "$INST/spine.toml"
spine restore ~/v2-umzug/v2-migration-db-2026-11-26.zip --only db --config "$INST/spine.toml"
#   Vorschau, rc 2: backup: chats=982 events=27504 …
spine restore ~/v2-umzug/v2-migration-db-2026-11-26.zip --only db --yes --config "$INST/spine.toml"
#   restored db from …
spine stats --config "$INST/spine.toml"
#   count=27504 … sources={'chatgpt': 297, 'claude-chat': 6013, 'claude-code': 14873,
#                          'hermes': 3962, 'perplexity': 2359}
```

Hatte die Instanz schon eine Datenbank, liegt sie danach als `spine.db.before-restore` daneben.
Die Vorschau warnt vorher, wenn darin Chats stehen.

So geprüft am 2026-11-26 auf einer Kopie: Backup und Restore in eine frische Instanz, danach
`count=27504`.

## 3. Archiv und Ablage hinüber

Das Archiv-Verzeichnis gehört nicht zum Backup. Es wird getrennt kopiert, ebenso die Ablage.
Erst nach `~/v2-umzug/`, dann an seinen Platz in der Instanz:

```bash
# hier
cd ~/PycharmProjects/knowledge-pipeline/knowledge
rsync -a --progress rohdaten-ablage-2026-11-26.tar.xz rohdaten-ablage-2026-11-26.tar.xz.sha256 \
  <MINI>:v2-umzug/
rsync -a --progress --exclude .DS_Store v1-migration/work/archive/ <MINI>:v2-umzug/archive/
```

`rsync` lässt die Dateinamen, wie sie sind (Umlaute bleiben NFD). Kein `--delete`.

Auf dem Mini prüfen und an den Platz legen:

```bash
cd ~/v2-umzug
shasum -a 256 -c rohdaten-ablage-2026-11-26.tar.xz.sha256
#   rohdaten-ablage-2026-11-26.tar.xz: OK
#   sha256 bd7f9a576549b95d54143b30b9e67658907184c0cd1ff37d06a5c12d0767b4c5
find archive -type f ! -name .DS_Store | wc -l
#   8300
mv archive "$INST/archive"
mv rohdaten-ablage-2026-11-26.tar.xz rohdaten-ablage-2026-11-26.tar.xz.sha256 "$INST/"
```

`"$INST/archive"` darf vorher nicht da sein. Sonst landet das Archiv als `archive/archive` darin.

Die Ablage (342 MB, entpackt 2,9 GB) hält alle Originale, wie sie geliefert wurden, auch was das
Archiv nicht hat: die V1-Datenbank (`v1/spine.db`), die alten Claude-Chat-Exporte
(`claude-chat_old_format/`), den ChatGPT-Export samt `chat.html` und Bild (`.dat`), den
Claude-Code-Ordner samt Subagenten, Perplexity, Hermes-Legacy (`hermes_old_format/`), die
Claude-Chat-Exporte und die offiziellen Hermes-Teilexporte (`hermes/`). Alles liegt unter
`rohdaten-ablage-2026-11-26/`. Hineinschauen ohne Entpacken: `tar -tJf
rohdaten-ablage-2026-11-26.tar.xz | less`. Danach kann `~/v2-umzug/` weg.

## 4. `spine.toml` auf dem Mini

Am einfachsten über die Einstellungen der App: „Eingang“, „Verarbeitung“, „Ziele“. Dort trägt man
auch die Schlüssel ein; die App legt sie unter `secrets/` ab. Von Hand sieht das Ergebnis so aus.
Jeder Schlüsselname steht in `spine.toml.example`. Die Dateinamen unten sind die, die die App
schreibt.

```toml
db = "spine.db"
author = "<AUTOR>"

# Eingang: die Ordner aus Schritt 1. Gleiche Namen wie in der Migration.
[[sources]]
name   = "perplexity"
path   = "knowledge/perplexity"
format = "perplexity"

[[sources]]
name   = "chatgpt"
path   = "knowledge/chatgpt"
format = "chatgpt"

[[sources]]
name   = "claude-chat"
path   = "knowledge/claude-chat"
format = "claude-chat"

[[sources]]
name   = "hermes"
path   = "knowledge/hermes"
format = "hermes"

[[sources]]
name   = "claude-code"
path   = "<CLAUDE_CODE_ORDNER>"
format = "claude-code"

# Das kopierte Archiv aus Schritt 3.
[archive]
path = "archive"

# Sprachmodell: wie auf dem Entwicklungsrechner. Schlüssel als Datei, nicht als Variable,
# damit auch der nächtliche Lauf (Schritt 5) ihn findet.
[enrich]
base_url     = "<LLM_URL>"
model        = "<MODELL>"
language     = "de"
tags         = "tags.txt"
api_key_file = "secrets/llm-api-key"
# extra_body = { chat_template_kwargs = { enable_thinking = false } }   # spine check --enrich sagt, ob nötig

# Hindsight: NEUE Bank. Nie die V1-Bank "knowledge".
[hindsight.mini]
url        = "<HINDSIGHT_URL>"
token_file = "secrets/hindsight-mini-key"

[sinks.main]
provider      = "hindsight"
hindsight     = "mini"
bank          = "<BANK>"
async_sources = ["claude-code"]

# Das Heim-Wiki, lokal in der Instanz.
[sinks.home]
provider       = "wiki"
repo           = "wikis/home"
home           = true
maintain_pages = false

# Das eigene Wiki auf der Forge.
[wikis.<WIKI_NAME>]
web_url    = "<WIKI_WEB_URL>"
repo_url   = "<WIKI_REPO_URL>"
forge      = "forgejo"
branch     = "<WIKI_BRANCH>"
token_file = "secrets/wiki-<WIKI_NAME>-token"

[sinks.<WIKI_NAME>]
provider       = "wiki"
wiki           = "<WIKI_NAME>"
repo           = "wikis/<WIKI_NAME>"
maintain_pages = true

[app]
enrich_batch = 25
```

- Wer die Datei von Hand schreibt, legt die Schlüssel-Dateien selbst an, je eine Zeile, nur für
  sich lesbar. Den Schlüssel jeweils einfügen und Enter drücken; er erscheint nicht am Bildschirm
  und nicht im Shell-Verlauf:

  ```bash
  cd "$INST" && mkdir -p secrets && chmod 700 secrets && umask 077
  for f in llm-api-key hindsight-mini-key wiki-<WIKI_NAME>-token; do
    printf '%s: ' "$f"; read -rs t; echo; printf '%s\n' "$t" > "secrets/$f"
  done; unset t
  chmod 600 secrets/*
  ```

  Über die App-Formulare entstehen genau diese Dateien von selbst.
- `tags.txt` kommt vom Entwicklungsrechner mit, in die Instanz.
- Schreibt V1 schon in ein Wiki, bekommt V2 ein eigenes Repo oder einen eigenen `branch`. Wie bei
  der Bank: V1 und V2 schreiben nie in dasselbe.
- Einen Radar-Sink erst dann, wenn V1 das Radar nicht mehr füttert. Sonst bekommt es alles
  doppelt.
- Die Bank muss es noch nicht geben. Die erste Lieferung legt sie an.

Dann die Wikis anlegen und alles prüfen:

```bash
spine wiki init --sink home --config "$INST/spine.toml"
spine wiki init --sink <WIKI_NAME> --config "$INST/spine.toml"
spine check --config "$INST/spine.toml"
#   erwartet u. a.: ok db: 982 chats; je Quelle ok; [enrich] reachable;
#   warn sink 'main': bank <BANK> does not exist yet (the first delivery creates it)
```

Die App legt das Heim-Wiki auch selbst an, sobald sie mit `[enrich]` startet.

## 5. Anreicherung und Sync in Portionen

Rund **1000 Chats** (982) sind noch nicht angereichert. Jeder Chat ist ein Aufruf ans
Sprachmodell. Hindsight und die Wikis bekommen einen Chat erst, wenn er angereichert ist. Der Sync
läuft darum von selbst in denselben Portionen mit. Die Läufe gehören in Nächte und Wochenenden.

Erst eine kleine Portion von Hand, dann Wiki, Bank und Chats in der App ansehen:

```bash
spine run --enrich --limit 10 --config "$INST/spine.toml"
```

`spine run` liest alle Quellen ein, reichert höchstens `--limit` Chats an (die neuesten zuerst)
und synct dann alle Ziele. Der Rest wartet auf den nächsten Lauf.

Danach eine von zwei Arten, nach Wahl:

**a) Die App.** „Jetzt aktualisieren“ in der Übersicht ist ein solcher Lauf. Ein Klick nimmt so
viele Chats, wie „Chats je Aktualisierung“ sagt (Einstellungen, „Verarbeitung“, Karte
„Sprachmodell“; in der Datei `[app] enrich_batch`). Für eine Nacht zum Beispiel 100 einstellen
und abends einmal klicken.

**b) launchd, jede Nacht.** Ein kleines Skript, werktags 100 Chats, am Wochenende 300:

```bash
mkdir -p ~/bin
cat > ~/bin/spine-nachtlauf.sh <<'EOF'
#!/bin/zsh
SPINE="$HOME/.local/bin/spine"      # der Ordner aus `uv tool dir --bin`
export PATH="${SPINE:h}:/usr/bin:/bin:/usr/sbin:/sbin"
INST="$HOME/Library/Application Support/spine"
case $(date +%u) in 6|7) N=300 ;; *) N=100 ;; esac
exec "$SPINE" run --enrich --limit "$N" --config "$INST/spine.toml"
EOF
chmod +x ~/bin/spine-nachtlauf.sh

cat > ~/Library/LaunchAgents/local.spine.nachtlauf.plist <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>local.spine.nachtlauf</string>
  <key>ProgramArguments</key><array><string>$HOME/bin/spine-nachtlauf.sh</string></array>
  <key>StartCalendarInterval</key><dict><key>Hour</key><integer>1</integer><key>Minute</key><integer>30</integer></dict>
  <key>StandardOutPath</key><string>$HOME/Library/Logs/spine-nachtlauf.log</string>
  <key>StandardErrorPath</key><string>$HOME/Library/Logs/spine-nachtlauf.log</string>
</dict></plist>
EOF
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/local.spine.nachtlauf.plist
launchctl kickstart gui/$(id -u)/local.spine.nachtlauf     # einmal sofort, zum Testen
tail -f ~/Library/Logs/spine-nachtlauf.log
```

- Das Skript nimmt die Standard-Instanz. Liegt die Instanz woanders (Schritt 0), die Zeile
  `INST=` anpassen.
- Zeigt `uv tool dir --bin` einen anderen Ordner, die Zeile `SPINE=` anpassen. `git` muss in
  `/usr/bin` liegen (Xcode-Werkzeuge), die Wikis brauchen es.
- Ein LaunchAgent läuft nur, solange der Nutzer auf dem Mini angemeldet ist.
- Die App sperrt ihre Knöpfe nicht gegen einen Lauf im Terminal. Während der Nachtlauf läuft,
  nicht „Jetzt aktualisieren“ klicken.
- Die ersten Läufe beobachten: Dauer, Kosten, Fehler. Dann die Zahlen anpassen.
- Wie weit es ist, zeigt die Übersicht der App. Sind alle Chats angereichert, darf der Job
  bleiben. Dann ist er der normale nächtliche Lauf.
- Stoppen: `launchctl bootout gui/$(id -u)/local.spine.nachtlauf`.

## 6. Neue Daten seit dem Stand der Datenbank

Was seit dem 2026-11-26 dazukommt, kommt über die normalen Quellen. Einlesen ist idempotent: ein
Chat, der schon drin ist, kommt nicht doppelt, ein gewachsener wächst weiter.

- **Claude Code:** liest den rsync-Ordner bei jedem Lauf. Neue und gewachsene Sessions kommen von
  selbst. Den Ordner nie löschen.
- **Claude Chat, ChatGPT, Perplexity:** neue Exporte als Kopie in den passenden Ordner unter
  `"$INST/knowledge/"`. Überschneidungen mit dem Stand sind harmlos.
- **Hermes:** nur offizielle Exporte, als Kopie nach `"$INST/knowledge/hermes/"`. Die Datenbank
  reicht bis zum 2026-11-23.

**Die Hermes-Lücke 2026-10-27 bis 2026-11-09 wird nie gefüllt.** Darin liefen destruktive
Experimente, die nicht ins Gedächtnis sollen. Darum kein Gesamt-Export von Hermes und keine
Legacy-Datei aus dieser Zeit. In der Datenbank endet Hermes-Legacy am 2026-10-27 um 21:52:34 UTC,
der offizielle Teil beginnt am 2026-11-09 um 09:38:16 UTC. Vor dem Ablegen jedes Hermes-Exports
prüfen, dass keine Session in diese Zeit fällt:

```bash
python3 -I -c '
import json, sys, datetime as dt
utc = dt.timezone.utc
lo = dt.datetime(2026, 10, 27, 21, 52, 35, tzinfo=utc).timestamp()
hi = dt.datetime(2026, 11, 9, 9, 38, 16, tzinfo=utc).timestamp()
zahl = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)
bad = hand = 0
for n, line in enumerate(open(sys.argv[1], encoding="utf-8"), 1):
    if not line.strip():
        continue
    s = json.loads(line)
    start, end = s.get("started_at"), s.get("ended_at")
    if not zahl(start):
        hand += 1
        print("Zeile", n, "ohne started_at: von Hand prüfen")
        continue
    if not zahl(end):
        if start <= lo:
            hand += 1
            print("Zeile", n, "ohne ended_at, Start vor der Lücke: von Hand prüfen")
            continue
        end = start
    if start < hi and end > lo:
        bad += 1
print("Sessions in der Lücke:", bad)
print("Von Hand prüfen:", hand)' <HERMES_EXPORT>.jsonl
#   beide Zahlen müssen 0 sein, sonst die Datei nicht ablegen
```
