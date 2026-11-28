# Basics-Rework: Ingestion-Contract (`RawEvent` + Lineage) + Sink-Cleanup — Design

> Status: **Brainstorm-Ergebnis (2026-06-06), bereit zum Review.** Läuft **vor** dem
> Read-Gateway (gesetzt & geparkt: `2026-06-05-read-only-memory-gateway.md`).
> **Dieser Rework braucht keine Schema-Änderung** — der Fix lebt im Ingest↔Normalizer-Contract.
> Die SSOT/DB (content-hash-`id`, `prev_id`-Hash-Kette, append-only, Immutability) hat über
> viele Sessions viele Probleme gelöst → **hohe Hürde** für Schema-Änderungen (gute Gründe
> nötig, kein Tabu) — hier nicht erforderlich. (`RawEvent` ist ein transienter **Input-DTO**,
> *nicht* die SSOT.)

## 1. Ziel & Motivation

Plurality (mehrere Normalizer, mehrere Sinks) ist **Kern-Feature C**, kein Add-on. Der
nächste Schritt sind weitere Normalizer — und die realistischen nächsten Formate passen
**nicht** auf den heutigen Contract:

- **ChatGPT/Claude-Exporte** = *mehrere Konversationen pro Datei* und *Bäume* (regenerierte
  Antworten = echte Fork-Punkte mit Eltern-Zeigern).
- **Volle Dokumente** (kein Chat) kommen später: ein einziger großer Eintrag bzw. eine
  „einseitige Konversation".

Heute **linearisiert `ingest`**: `prev_id = vorher emittiertes Event` über die *ganze*
Datei ([`ingest.py:46-52`](../../src/spine/ingest.py)). Das gilt nur für „eine Datei =
eine lineare Konversation" (Perplexity). Mehrere `document_id`s pro Datei würden die
Lineage über Konversationsgrenzen verketten und die content-hash-Idempotenz verfälschen
(`id` hasht `prev_id`).

**Fix:** Der **Normalizer** drückt die Struktur aus (Splitting in Konversationen + Eltern-
Zeiger), `ingest` *übersetzt* sie in `prev_id`, statt zu raten. Das Schema sieht exakt die
Fork-Struktur, die es seit Phase 2 ohnehin beherrscht (`prev_id` + `enumerate_branches`).

## 2. Kernidee — knoten-basierter Contract

Alle Eingabe-Formen sind **dieselbe Form: Knoten mit optionalem Eltern-Zeiger.**

| Eingabe | Im Knoten-Modell |
|---|---|
| Linearer Chat | Kette: Eltern = vorheriger Turn |
| Chat mit Forks | Baum: ein Eltern-Knoten, mehrere Kinder |
| Einseitige Konversation | Kette aus `role=None`/Ein-Rollen-Knoten |
| **Volles Dokument** | *ein* Wurzelknoten, `role=None`, ohne Eltern/Kinder |
| Mehrere Konversationen je Datei | mehrere Wurzeln, je eigene `document_id` |

Deshalb ist `role ∈ {user, assistant, None}` load-bearing (`None` = Note/Dokument). Wir
designen **einen** Contract; alle Fälle fallen heraus.

### Der Boundary-Typ: `RawEvent` (minimal erweitert)

`RawEvent` ist **bereits** „was ein Normalizer emittiert" (so sein Docstring). Statt einen
zweiten Typ daneben zu stellen (der zuvor erwogene `ParsedNode` war nur durch Symmetrie
motiviert — verworfen, KISS), erweitern wir `RawEvent` minimal um zwei Lineage-Felder:

```python
@dataclass(frozen=True)
class RawEvent:
    """Was ein Normalizer am Ingestion-Seam emittiert: Content-Felder + Lineage-*Absicht*.
    key/parent_key sind datei-lokale, temporäre Handles, mit denen der Normalizer Struktur
    ausdrückt (Ketten, Forks, Splits). ingest übersetzt parent_key in das content-hash
    prev_id des Eltern-Events und verwirft sie dann — sie werden NICHT persistiert.
    Identität (id, prev_id), ingested_at und der Offset kommen später (finalize / log)."""
    source: str
    document_id: str
    role: str | None
    content: str
    ts: str | None
    ts_source: str
    meta: dict = field(default_factory=dict)
    key: str = ""              # NEU: datei-lokale Knoten-ID
    parent_key: str | None = None   # NEU: key des Eltern-Knotens; None = Wurzel
```

`key`/`parent_key` sind **nur über `build_events`** (also vom Normalizer-Pfad) bedeutsam.
export/import und Test-Helfer konstruieren `RawEvent` ohne sie (Defaults) und gehen nicht
durch `build_events` — für sie sind die Felder schlicht ungenutzt.

## 3. Auflösung, Reihenfolge, Idempotenz

Neue **reine Funktion** `build_events(raws, ingested_at) -> list[Event]` (in `ingest.py`):
baut beim Durchlauf eine `key → id`-Map und übersetzt Eltern-Zeiger:

```
prev_id = id_by_key.get(raw.parent_key)        # None bei Wurzeln
ev      = finalize(raw, prev_id, ingested_at)   # finalize UNVERÄNDERT
id_by_key[raw.key] = ev.id
```

- **Kein `source`-Param nötig** — `RawEvent` trägt `source` selbst.
- **Reihenfolge-Regel:** Der Normalizer **emittiert Eltern vor Kindern** (topologisch);
  `build_events` bewahrt die Reihenfolge → „erstes gesehenes Kind = Trunk" bleibt
  wohldefiniert (konsistent mit `enumerate_branches`, das die Append-/Offset-Reihenfolge für
  die Trunk-vs-Fork-Entscheidung nutzt).
- **Pro-Datei-Atomarität bleibt:** erst alle Events bauen + validieren, dann appenden.
- **Idempotenz unverändert:** Ein Re-Export emittiert das ganze Dokument neu; der
  unveränderte Präfix hasht zu identischen `id`s (dedup via `UNIQUE(id)`); neue Turns
  verketten an die identische Eltern-`id`. Phase-2-Verhalten — jetzt durch explizite
  `parent_key` getrieben statt durch Emissions-Reihenfolge.

## 4. Validierung (→ `NormalizationError`, pro Datei vor dem Append)

- `parent_key` zeigt auf einen **noch nicht gesehenen** key → Fehler (erzwingt
  Eltern-vor-Kind + fängt dangling/Zyklen ab).
- doppelter `key` innerhalb der Datei → Fehler.
- `child.document_id != parent.document_id` → Fehler (ein Fork lebt in *einer*
  Konversation; ein Wechsel der `document_id` = neue Wurzel mit `parent_key=None`).
- bestehende Regeln bleiben (leerer content, role/ts_source-Whitelist, ts ISO8601, …).

## 5. Konkrete Änderungen

**Normalizer/Ingest (der eigentliche Fix):**
- `schema.py`: `RawEvent` um `key`/`parent_key` erweitern (+ Docstring). **Sonst nichts** an
  `schema.py` — `Event`, `finalize`, `content_hash_id`, `validate_event` unverändert.
- `ingest.py`: `build_events(raws, ingested_at)` (Auflösung §3 + Validierung §4); `ingest_path`
  ruft sie statt zu linearisieren; detect-Fehlertext generisch
  `f"not a recognized {source} export"` ([`ingest.py:42`](../../src/spine/ingest.py)). **(N3)**
- `normalizer/perplexity.py`: `key`/`parent_key` setzen (linearer Chat ⇒ `parent_key` = key
  des Vorgängers). **Kein Import-/Typ-Wechsel** — `RawEvent` bleibt der emittierte Typ.
- `cli.py`: `--source choices` aus `NORMALIZERS` ableiten (wie `--provider` aus
  `SINK_BUILDERS`) statt hardcoded `["perplexity"]`. **(N2)**

**Sink-Seite (nur Cleanup, kein Code-Umbau — S):**
- `docs/STATE.md`: die Überklaim-Formulierung „Zweiter Sink … *kein Eingriff in Generisches
  (verifiziert)*" korrigieren — nur gegen `FakeSink` (selbst replace-on-`document_id`,
  Hindsight-geformt) gezeigt; ein anderes Memory-Modell (Honcho: Sessions/Messages) wird den
  render→ein-Blob→replace-Seam verschieben (s. `extending.md`).
- `render`-Seam-Generalisierung bleibt **vertagt bis zum echten 2. Provider** (Honcho), per
  `extending.md` — bewusstes YAGNI.

## 6. Re-Ingest statt Backwards-Compat (pre-v1)

**v1-Bau → keine Rückwärtskompatibilität als Constraint.** Ändern sich `id`s, ist das egal:
SSOT per `export`→`import`, Bänke per `sync --replay` neu aufbauen (billig; dafür ist
Event-Sourcing da). Kein „gleiche `id`s wie vorher"-Guard. *Nebenbei:* der lineare Perplexity-
Pfad erhält die `id`s ohnehin (Beifang, kein Designziel).

## 7. Tests

- `build_events` (synthetische `RawEvent`s): linear, **Fork/Baum**, **Split** (mehrere
  `document_id`s), **volles Dokument** (`role=None`), Validierungsfehler (dangling parent /
  doppelter key / doc-mismatch).
- `perplexity`: emittiert eine lineare Eltern-Kette (`parent_key` = Vorgänger-key; `key`s
  eindeutig).
- Idempotenz/Growth/Fork (Perplexity-Fixtures base/-2/-3): Re-Ingest idempotent, Growth nur
  Neues, Forks erhalten.
- `enumerate_branches`/`SinkRunner` unverändert grün (Sink-Seite unberührt).

## 8. Out of Scope

- SSOT/DB-Schema-Änderungen (`Event`, Tabelle, content-hash, `prev_id`-Kette).
- Sink-`render`-Generalisierung (→ mit Honcho).
- Bilder im Content (→ v2.0; vermutlich HTTPS-Links, on-demand). Markdown-Links überleben
  ohnehin als Text.
- Auto-Routing per `detect()` über mehrere Normalizer (heute: `--source` explizit; `detect`
  bleibt Validierungs-Gate). Optional, separat.

## 9. Entschieden (nach Code-Review)

- **Kein zweiter Typ:** `RawEvent` erweitern (es *ist* schon der Normalizer-Emit-Typ). Der
  erwogene `ParsedNode` daneben war nur durch Symmetrie motiviert → verworfen (KISS schlägt
  Symmetrie, wenn sie nur Typen vermehrt).
- **`finalize`-Signatur unverändert** (`finalize(raw, prev_id, ingested_at)`); `build_events`
  braucht keinen `source`-Param.
- **Geringer Blast-Radius:** `export.py`, alle `sink/`, und die 5 Test-Helfer, die
  `finalize(RawEvent(…))` zum Event-Minten nutzen, bleiben unangetastet (neue Felder haben
  Defaults). `schema.py` ändert nur den `RawEvent`-DTO.
