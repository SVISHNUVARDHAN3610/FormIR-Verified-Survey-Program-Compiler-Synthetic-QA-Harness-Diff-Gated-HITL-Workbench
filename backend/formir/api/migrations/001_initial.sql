BEGIN IMMEDIATE;

CREATE TABLE runs (
  id TEXT PRIMARY KEY,
  trace_id TEXT NOT NULL UNIQUE,
  status TEXT NOT NULL CHECK (status IN ('queued','running','verified','quarantined','failed')),
  request TEXT NOT NULL,
  snapshot TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE run_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id TEXT NOT NULL REFERENCES runs(id),
  payload TEXT NOT NULL
);
CREATE INDEX run_events_by_run ON run_events(run_id, id);

CREATE TABLE proposals (
  id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL REFERENCES runs(id),
  status TEXT NOT NULL CHECK (status IN ('pending','approved','rejected')),
  revision INTEGER NOT NULL CHECK (revision >= 1),
  created_at TEXT NOT NULL
);
CREATE INDEX proposals_by_run ON proposals(run_id);

CREATE TABLE proposal_revisions (
  proposal_id TEXT NOT NULL REFERENCES proposals(id),
  revision INTEGER NOT NULL CHECK (revision >= 1),
  snapshot TEXT NOT NULL,
  blast_radius TEXT,
  PRIMARY KEY (proposal_id, revision)
);

CREATE TABLE artifacts (
  run_id TEXT NOT NULL REFERENCES runs(id),
  kind TEXT NOT NULL,
  revision INTEGER NOT NULL,
  payload TEXT NOT NULL,
  PRIMARY KEY (run_id, kind, revision)
);

CREATE TABLE decisions (
  proposal_id TEXT PRIMARY KEY REFERENCES proposals(id),
  revision INTEGER NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('approved','rejected')),
  reason TEXT,
  created_at TEXT NOT NULL
);

CREATE TABLE promotions (
  proposal_id TEXT PRIMARY KEY REFERENCES proposals(id),
  snapshot TEXT NOT NULL
);

PRAGMA user_version = 1;
COMMIT;
