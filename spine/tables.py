"""Every table of the SSOT file, in one place, so every connection that writes creates all of them
at once (spine.log.connect): the event log and its delete list, the approvals, the run log, the
sink cursors and retry list, the enrichments and the state of each fetched chat. A store
finds its table there however the file came about; a read-only connection to a file from before
one of them gets an empty stand-in (spine.log.connect)."""
from __future__ import annotations

import re

# The delete list sits next to `events`: DELETE on `events` is only allowed for a chat that is
# listed here first, UPDATE stays forbidden. Listed chats are never appended again.
# The other tables are the mutable side state of the stores (spine.approvals, spine.runlog,
# spine.sink.cursor, spine.enrich.store): never part of the append-only events.
DDL = """CREATE TABLE IF NOT EXISTS events (
  offset         INTEGER PRIMARY KEY AUTOINCREMENT,
  id             TEXT    NOT NULL UNIQUE,
  source         TEXT    NOT NULL,
  document_id    TEXT    NOT NULL,
  prev_id        TEXT,
  role           TEXT,
  content        TEXT    NOT NULL,
  ts             TEXT    NOT NULL,
  ts_source      TEXT    NOT NULL CHECK(ts_source IN ('original','ingest')),
  ingested_at    TEXT    NOT NULL,
  meta           TEXT    NOT NULL DEFAULT '{}',
  schema_version INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_document ON events(document_id, offset);
CREATE TRIGGER IF NOT EXISTS events_no_update BEFORE UPDATE ON events
  BEGIN SELECT RAISE(ABORT, 'events is append-only'); END;
CREATE TABLE IF NOT EXISTS deleted_documents (
  document_id TEXT PRIMARY KEY,
  branch_ids  TEXT NOT NULL,   -- JSON array: branch document ids at deletion time
  deleted_at  TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS events_delete_only_listed BEFORE DELETE ON events
  WHEN NOT EXISTS (SELECT 1 FROM deleted_documents WHERE document_id = OLD.document_id)
  BEGIN SELECT RAISE(ABORT, 'events is append-only'); END;
CREATE TABLE IF NOT EXISTS fetched_chats (
  source  TEXT NOT NULL,          -- the source its events record: claude-chat
  chat_id TEXT NOT NULL,          -- the provider's id of the chat
  version TEXT NOT NULL,          -- its state there when it was fetched (Normalizer.versions)
  PRIMARY KEY (source, chat_id)
);
CREATE TABLE IF NOT EXISTS approvals (
  sink        TEXT NOT NULL,      -- sink name
  document_id TEXT NOT NULL,
  decision    TEXT NOT NULL CHECK(decision IN ('approved', 'rejected')),
  content_fp  TEXT NOT NULL,      -- content_fingerprint of the chat when decided
  decided_at  TEXT NOT NULL,
  PRIMARY KEY (sink, document_id)
);
CREATE TABLE IF NOT EXISTS runs (
  run_id      INTEGER PRIMARY KEY AUTOINCREMENT,
  command     TEXT NOT NULL,
  started_at  TEXT NOT NULL,
  finished_at TEXT,
  rc          INTEGER,
  details     TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS sink_cursors (
  provider  TEXT NOT NULL,
  namespace TEXT NOT NULL DEFAULT '',
  offset    INTEGER NOT NULL,
  PRIMARY KEY (provider, namespace)
);
CREATE TABLE IF NOT EXISTS sink_failures (
  provider    TEXT NOT NULL,
  namespace   TEXT NOT NULL DEFAULT '',
  document_id TEXT NOT NULL,
  PRIMARY KEY (provider, namespace, document_id)
);
CREATE TABLE IF NOT EXISTS enrichments (
  document_id    TEXT PRIMARY KEY,
  content_fp     TEXT NOT NULL,     -- content_fingerprint the result was made from
  enrich_version INTEGER NOT NULL,  -- the code version (ENRICH_VERSION) of the result
  chat_date      TEXT NOT NULL,     -- ts of the last turn of the enriched branch
  model          TEXT NOT NULL,
  enriched_at    TEXT NOT NULL,
  parts          INTEGER NOT NULL,  -- 1, or the number of parts of a split chat
  input_tokens   INTEGER,           -- summed over every call; NULL if the endpoint reports none
  output_tokens  INTEGER,
  seconds        REAL NOT NULL,     -- wall time of the calls for this chat
  result         TEXT NOT NULL      -- the validated result (v2-wiki-team-app-design §5.2) as JSON
);
CREATE TABLE IF NOT EXISTS fact_proposals (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  sink       TEXT NOT NULL,
  page       TEXT NOT NULL,     -- the wiki page the proposal edits
  old        TEXT NOT NULL,
  new        TEXT NOT NULL,
  reason     TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS fact_inbox (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  sink        TEXT NOT NULL,    -- the wiki sink
  norm_key    TEXT NOT NULL,    -- norm(topic + " " + key)
  norm_scope  TEXT NOT NULL,    -- norm(scope)
  topic       TEXT NOT NULL,
  kind        TEXT NOT NULL,
  key         TEXT NOT NULL,
  value       TEXT NOT NULL,
  scope       TEXT NOT NULL,
  status      TEXT NOT NULL,
  origin      TEXT NOT NULL,
  document_id TEXT NOT NULL,
  chat_date   TEXT NOT NULL,
  user        TEXT NOT NULL DEFAULT '',   -- evidence: who said it (the author of its facts file)
  title       TEXT NOT NULL DEFAULT '',   -- evidence: the chat's title
  chat_path   TEXT,             -- evidence: the chat's file in the wiki, NULL when it has none
  tags        TEXT NOT NULL DEFAULT '[]', -- the chat's tags, a JSON list
  proposal    INTEGER,          -- the fact_proposals row it belongs to, NULL while unassigned
  -- NULL while open; else why it is settled (kept, never routed again, until it ages out)
  settled     TEXT CHECK (settled IN ('confirmed', 'rejected', 'same', 'unrouted', 'failed')),
  settled_from TEXT,            -- its chat_date when it was settled: it ages from then
  UNIQUE (sink, norm_key, norm_scope)
);
CREATE TABLE IF NOT EXISTS fact_pages (
  sink        TEXT NOT NULL,    -- a wiki sink
  page        TEXT NOT NULL,    -- a page of its wiki at its last run (FactStore.note_pages)
  tags        TEXT NOT NULL DEFAULT '[]', -- the page's tags then, a sorted JSON list
  PRIMARY KEY (sink, page)
);
"""

# Each table's CREATE statement in DDL, by name: what a read-only connection creates as an empty
# TEMP table in place of one the file does not have.
TABLES = {match.group(1): match.group(0)
          for match in re.finditer(r"CREATE TABLE IF NOT EXISTS (\w+) \(.*?\n\);", DDL, re.DOTALL)}
