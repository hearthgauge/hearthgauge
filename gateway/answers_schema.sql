-- Player answers (docs/api.md). Applied by gateway/answers.py to answers.db, a file of its own; the schema version is PRAGMA user_version.
-- Append only: a replaced answer keeps its row (state 'replaced', replaced_by = the new id); a deleted answer is erased with the rows it replaced.
-- Only a day is kept (no time of day). tag is a keyed hash of the network prefix, set to NULL after 90 days. delete_hash is the SHA-256 of the delete code.
CREATE TABLE IF NOT EXISTS answers (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  id TEXT NOT NULL UNIQUE,
  kind TEXT NOT NULL CHECK (kind IN ('answer','report')),
  day TEXT NOT NULL,
  question TEXT,
  version INTEGER,
  value_json TEXT,
  how TEXT NOT NULL,
  context_json TEXT,
  figure TEXT,
  stat TEXT,
  expected TEXT,
  build_json TEXT,
  note TEXT,
  nick TEXT,
  tag TEXT,
  data_version TEXT NOT NULL,
  state TEXT NOT NULL CHECK (state IN ('live','replaced')),
  replaced_by TEXT,
  delete_hash TEXT NOT NULL,
  CHECK ((kind='answer' AND question IS NOT NULL AND value_json IS NOT NULL) OR (kind='report' AND figure IS NOT NULL AND expected IS NOT NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS answers_one_live ON answers(question, tag) WHERE kind='answer' AND state='live' AND tag IS NOT NULL;
CREATE INDEX IF NOT EXISTS answers_day ON answers(day);
CREATE INDEX IF NOT EXISTS answers_nick ON answers(nick) WHERE nick IS NOT NULL;
CREATE INDEX IF NOT EXISTS answers_replaced_by ON answers(replaced_by) WHERE replaced_by IS NOT NULL;

CREATE TABLE IF NOT EXISTS counters (day TEXT NOT NULL, key TEXT NOT NULL, n INTEGER NOT NULL, PRIMARY KEY(day, key));
