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
