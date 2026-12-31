-- What paired printers share of the spools (shared.rs). Every table stays empty until spools are first shared, and the
-- release before reads none of them. Each has a short ID for a printer in place of its UUID.
CREATE TABLE IF NOT EXISTS printer (id INTEGER PRIMARY KEY, uuid BLOB NOT NULL UNIQUE, name TEXT);
-- One row once spools are shared: this printer, and how far the spools that were there before are numbered (stage 0
-- goes by tag, 1 by spool, and 2 is done).
CREATE TABLE IF NOT EXISTS sharing (me INTEGER NOT NULL, stage INTEGER NOT NULL, tag BLOB NOT NULL,
                                    spool INTEGER NOT NULL);
-- The log's numberings and the highest order seen, as in share_log (share/sqlite.rs).
CREATE TABLE IF NOT EXISTS run (run INTEGER PRIMARY KEY, log BLOB NOT NULL, began INTEGER NOT NULL,
                                ord INTEGER NOT NULL);
-- A shared spool's place in the log, its last change, this printer's own count and when it last used the spool, and
-- its tags, each after its length. gone is null while the spool is here, 0 once it is deleted, and else the spool it
-- became one with. A spool that was deleted before it came here has a number below 0.
CREATE TABLE IF NOT EXISTS shared (spool INTEGER PRIMARY KEY, seq INTEGER, ord INTEGER NOT NULL, by INTEGER NOT NULL,
                                   own INTEGER NOT NULL, last INTEGER NOT NULL, base INTEGER NOT NULL, tags BLOB,
                                   gone INTEGER);
CREATE UNIQUE INDEX IF NOT EXISTS shared_seq ON shared (seq);
-- The UUIDs a spool has, more than one once two became one, with the printer each was started on and its number there,
-- null when that is its number here.
CREATE TABLE IF NOT EXISTS part (uuid BLOB PRIMARY KEY, spool INTEGER NOT NULL, k INTEGER NOT NULL,
                                 origin INTEGER NOT NULL, number INTEGER) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS part_spool ON part (spool);
CREATE INDEX IF NOT EXISTS part_number ON part (number) WHERE number IS NOT NULL;
-- What the other printers used, for each UUID (k) of a spool.
CREATE TABLE IF NOT EXISTS counted (spool INTEGER, k INTEGER, printer INTEGER, used INTEGER NOT NULL,
                                    last INTEGER NOT NULL, PRIMARY KEY (spool, k, printer)) WITHOUT ROWID;
-- How often a tag was given to another spool on purpose, when it was.
CREATE TABLE IF NOT EXISTS turn (tag BLOB PRIMARY KEY, turn INTEGER NOT NULL) WITHOUT ROWID;
-- The shared ID of a filament this printer's library doesn't have.
CREATE TABLE IF NOT EXISTS elsewhere (filament INTEGER PRIMARY KEY, id TEXT NOT NULL);
