-- Gateway store (03-api.md 5.6). Applied by gateway/store.py; the schema version is PRAGMA user_version.
CREATE TABLE IF NOT EXISTS cache (
  key TEXT PRIMARY KEY,
  kind TEXT NOT NULL CHECK (kind IN ('report','comparison')),
  release_id TEXT NOT NULL,
  payload TEXT NOT NULL,
  created INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS cache_created ON cache(created);

CREATE TABLE IF NOT EXISTS handles (
  id TEXT PRIMARY KEY,
  key TEXT NOT NULL REFERENCES cache(key) ON DELETE CASCADE,
  created INTEGER NOT NULL,
  share_id TEXT
);
CREATE INDEX IF NOT EXISTS handles_created ON handles(created);

CREATE TABLE IF NOT EXISTS results (
  share_id TEXT PRIMARY KEY,
  release_id TEXT NOT NULL,
  report_json TEXT NOT NULL,
  engine_version TEXT NOT NULL,
  data_version TEXT NOT NULL,
  schema_version TEXT NOT NULL,
  created INTEGER NOT NULL,
  last_view INTEGER NOT NULL,
  delete_token_hash TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS results_last_view ON results(last_view);

-- Short links (docs/api.md "Short links", schema version 2): the packed build of a long link, as received. Their tombstones share the table below (ids of 10 characters).
CREATE TABLE IF NOT EXISTS links (
  link_id TEXT PRIMARY KEY,
  w TEXT NOT NULL,
  created INTEGER NOT NULL,
  last_view INTEGER NOT NULL,
  delete_token_hash TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS links_last_view ON links(last_view);

CREATE TABLE IF NOT EXISTS tombstones (share_id TEXT PRIMARY KEY, removed INTEGER NOT NULL, reason TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS counters (day TEXT NOT NULL, key TEXT NOT NULL, n INTEGER NOT NULL, PRIMARY KEY(day, key));
