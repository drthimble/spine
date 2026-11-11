# V2 M0 – Step 5 runbook (pipeline on the laptop, own test banks on the Mini's Hindsight)

Belongs to Task 7 of `2026-11-11-v2-m0-fundament.md`. Steps 1–4 passed against a copy of the real SSOT on 2026-11-11 (V1 export 15138 events → V2 import with 0 diffs; Hindsight/radar rendering byte-identical over 736 chats / 806 branches; delete + re-ingest + export/import round trip). This runbook covers the part only the user can run. Set `WT` to the V2 checkout (branch `v2/develop` once M0 is merged).

Run the V2 pipeline on the development laptop. It talks to the Mini's Hindsight, but only to throwaway
test banks of its own — never to the live banks, which V1 on the Mini keeps writing. That keeps the two
versions apart. I dry-ran the local parts (filter, import, preview, branch-id
helper, resume re-run, re-import → 0) on the scratch data. Only the HTTP calls are untested.

```bash
# 0. setup
export WT=/path/to/v2-checkout            # V2 code (v2/develop)
export MAIN=/Users/me/PycharmProjects/knowledge-pipeline
export W=$HOME/m0-step5; mkdir -p "$W"; chmod 700 "$W"
export HS=http://192.0.2.10:30007  # Hindsight on the Mini for V2 tests; only the test banks below are touched
export TOKEN=...                        # HINDSIGHT_API_TENANT_API_KEY
export TB=m0_delete_test RB=m0_retag_test
AUTH="Authorization: Bearer $TOKEN"
enc() { python3 -I -c 'import sys,urllib.parse; print(urllib.parse.quote(sys.argv[1], safe=""))' "$1"; }
DOC=claude-chat:2a21698805195c577c94d3598c245269   # 3 events, 2 branches (one id has '#'), ~8.5k chars
ids() { (cd "$WT" && PYTHONPATH=$PWD python3 -c 'import sys; from spine.log import EventLog; from spine.delete import branch_ids_to_delete; print("\n".join(branch_ids_to_delete(sys.argv[2], EventLog(sys.argv[1]))))' "$W/one.db" "$DOC"); }
curl -s -H "$AUTH" "$HS/v1/default/banks/$TB/documents"; echo   # must be empty / unknown bank

# 5a-1. a one-chat V2 SSOT (V1 export of a copy -> filter -> V2 import)
cp -p "$MAIN"/knowledge/spine-new.db* "$W/"            # WAL is 0 B
(cd "$MAIN" && PYTHONPATH=$PWD python3 -m spine export "$W/v1.jsonl" --db "$W/spine-new.db")
python3 -I -c 'import json,sys; d=sys.argv[1]; [sys.stdout.write(l) for l in open(sys.argv[2],encoding="utf-8") if json.loads(l).get("document_id")==d]' "$DOC" "$W/v1.jsonl" > "$W/one.jsonl"
cd "$WT"
PYTHONPATH=$PWD python3 -m spine import "$W/one.jsonl" --db "$W/one.db"    # imported events=3 deleted=0
cat > "$W/hs-test.toml" <<EOF
[[sink]]
name = "hindsight-test"
provider = "hindsight"
base_url = "$HS"
bank = "$TB"
api_key = "$TOKEN"
EOF

# 5a-2. sync into the test bank (no [tagger] -> pushes at once; claude-chat is synchronous)
PYTHONPATH=$PWD python3 -m spine sync --db "$W/one.db" --config "$W/hs-test.toml"
#   expect: new_events=3 conversations=1 items=2 deferred=0 excluded=0 failed=0, rc 0
curl -s -H "$AUTH" "$HS/v1/default/banks/$TB/documents" | python3 -m json.tool | grep -E '"id"|memory_unit_count|"total"'
#   expect total 2: <DOC> and <DOC>#aab0ab865de2e386, memory_unit_count > 0
for ID in $(ids); do printf '%s GET -> ' "$ID"; curl -s -o /dev/null -w '%{http_code}\n' -H "$AUTH" "$HS/v1/default/banks/$TB/documents/$(enc "$ID")"; done
#   expect 200 for both (proves Hindsight decodes %3A and %23 in the path)

# 5a-3. delete: preview, then for real
PYTHONPATH=$PWD python3 -m spine delete "$DOC" --db "$W/one.db" --config "$W/hs-test.toml"; echo rc=$?
#   rc=2; events: 3; branches: 2; sinks: hindsight-test
PYTHONPATH=$PWD python3 -m spine delete "$DOC" --yes --db "$W/one.db" --config "$W/hs-test.toml"; echo rc=$?
#   "<DOC>: events_purged=3 branches=2", "hindsight-test: deleted", rc=0

# 5a-4. GATE (a): every branch id is gone from the bank
for ID in $(ids); do printf '%s GET -> ' "$ID"; curl -s -o /dev/null -w '%{http_code}\n' -H "$AUTH" "$HS/v1/default/banks/$TB/documents/$(enc "$ID")"; done
#   expect 404 for both; and the documents list shows total 0
curl -s -H "$AUTH" "$HS/v1/default/banks/$TB/documents" | python3 -m json.tool | grep '"total"'

# 5a-5. Hindsight's status for an id it never had (Task 3 note: upstream OpenAPI lists only 200/422)
curl -s -o /dev/null -w '%{http_code}\n' -X DELETE -H "$AUTH" "$HS/v1/default/banks/$TB/documents/$(enc 'claude-chat:does-not-exist#0000000000000000')"
#   expect 404 or 2xx. HindsightSink treats only those as done. Anything else (422, 500) is a finding:
#   deleting a chat with a branch Hindsight never received would then fail. Report it before M0 closes.

# 5a-6. resume path: re-running hits only already-deleted ids
PYTHONPATH=$PWD python3 -m spine delete "$DOC" --yes --db "$W/one.db" --config "$W/hs-test.toml"; echo rc=$?
#   "<DOC>: events_purged=0 branches=2", "hindsight-test: deleted", rc=0

# 5a-7. it does not come back on the next read-in + sync
PYTHONPATH=$PWD python3 -m spine import "$W/one.jsonl" --db "$W/one.db"            # imported events=0 deleted=0
PYTHONPATH=$PWD python3 -m spine sync --db "$W/one.db" --config "$W/hs-test.toml"  # conversations=0 items=0 failed=0
curl -s -H "$AUTH" "$HS/v1/default/banks/$TB/documents" | python3 -m json.tool | grep '"total"'   # total 0

# 5b. does a tags-only change re-extract? (synthetic content, separate throwaway bank)
BODY='Synthetic M0 probe. The team moved the release to the second week of March because the payment provider needs one more integration test. Anna owns the migration plan; Ben reviews the rollback steps. The old reporting job is switched off after the release.'
post() { python3 -I -c 'import json,sys; print(json.dumps({"async": False, "items": [{"content": sys.argv[1], "document_id": "m0-retag-probe", "context": "M0 retag probe", "timestamp": "2026-11-11T10:00:00Z", "tags": sys.argv[2].split(",")}]}))' "$BODY" "$1" | curl -s -w '\nHTTP %{http_code} in %{time_total}s\n' -X POST -H "$AUTH" -H 'Content-Type: application/json' --data-binary @- "$HS/v1/default/banks/$RB/memories"; }
post alpha                                      # first retain: extraction runs; note the time
curl -s -H "$AUTH" "$HS/v1/default/banks/$RB/documents/m0-retag-probe" | python3 -m json.tool > "$W/retag-before.json"
curl -s -H "$AUTH" "$HS/v1/default/banks/$RB/documents" | python3 -m json.tool | grep -E 'memory_unit_count|_at"'
date -u +%FT%TZ                                 # t0, for the log
post beta,gamma                                 # same content + document_id, other tags
curl -s -H "$AUTH" "$HS/v1/default/banks/$RB/documents/m0-retag-probe" | python3 -m json.tool > "$W/retag-after.json"
curl -s -H "$AUTH" "$HS/v1/default/banks/$RB/documents" | python3 -m json.tool | grep -E 'memory_unit_count|_at"'
diff "$W/retag-before.json" "$W/retag-after.json"
container logs hindsight 2>&1 | tail -200       # on the Mini: extraction/LLM lines after t0?
```

How to read 5b. Hindsight **re-extracted** if the second POST takes about as long as the first
(seconds, not milliseconds), LLM or extraction lines appear in the log after t0, and the memory
units were rebuilt (new unit ids in `nodes_by_fact_type`, `updated_at` moved, possibly a different
`memory_unit_count`). It did **not re-extract** if the second POST returns in milliseconds with no
LLM lines and the units are unchanged. Also note whether the units now carry `beta,gamma` (tags
updated in place) or still `alpha`.

Cleanup:

```bash
curl -s -X DELETE -H "$AUTH" "$HS/v1/default/banks/$TB"; curl -s -X DELETE -H "$AUTH" "$HS/v1/default/banks/$RB"
rm -rf "$W"                                     # holds an SSOT copy and the token
```

Where to record:
- 5a: HTTP codes per branch id before and after the delete, the unknown-id DELETE code, and the
  resume rc. These go with the M0 gate note.
- 5b: re-extracted yes/no, with the evidence (POST times, unit count and timestamps, log lines).
  This goes into spec §5.4 (`docs/superpowers/specs/2026-11-10-v2-wiki-team-app-design.md`, the
  bullet "Ob Hindsight bei einer reinen Tag-Änderung neu extrahiert, ist ungeklärt …", around
  line 243). Then Step 6:
  `git add docs/superpowers/specs/2026-11-10-v2-wiki-team-app-design.md && git commit -m "docs(spec): M0-Tore gegen echte Daten nachgewiesen"`.
