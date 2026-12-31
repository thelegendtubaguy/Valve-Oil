-- What each QIDI Box flow did, one row a flow and kept for good, and the whole records of the newest (flows.rs).
CREATE TABLE IF NOT EXISTS words (
    id INTEGER PRIMARY KEY,
    word TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS flow (
    seq INTEGER PRIMARY KEY,
    -- The record's own ID, 16 hex digits as a number.
    id INTEGER NOT NULL UNIQUE,
    -- Seconds since 1970 by the printer's clock, which can be wrong until it has been set.
    start INTEGER NOT NULL,
    seconds REAL NOT NULL,
    kind TEXT NOT NULL,
    slot INTEGER,
    from_slot INTEGER,
    result TEXT NOT NULL,
    -- The filament that was loaded, or else the one that was unloaded.
    filament INTEGER REFERENCES words (id),
    color INTEGER REFERENCES words (id),
    print INTEGER REFERENCES words (id),
    -- From the hub to the toolhead sensor, and from there to clearing it, in mm.
    push REAL,
    pull REAL,
    -- How long the load itself took, without heating, in seconds.
    load REAL,
    code INTEGER REFERENCES words (id),
    message INTEGER REFERENCES words (id),
    step INTEGER REFERENCES words (id)
);
CREATE INDEX IF NOT EXISTS flow_slot ON flow (slot, seq);
CREATE TABLE IF NOT EXISTS trace (
    seq INTEGER PRIMARY KEY REFERENCES flow (seq),
    trouble INTEGER NOT NULL,
    -- The record's JSON, compressed with deflate.
    record BLOB NOT NULL
);
