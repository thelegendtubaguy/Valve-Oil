-- Valve Oil's spool library, spools.db. Weights are whole milligrams and times are seconds since 1970.
-- A filament's library is its ID in the filament library, or null when it isn't in it. Its colors are 3 bytes each,
-- and gradient is 1 when they blend along the filament.
CREATE TABLE filament (id INTEGER PRIMARY KEY, library TEXT, vendor TEXT, name TEXT, material TEXT, colors BLOB,
                       gradient INTEGER NOT NULL DEFAULT 0);
-- last is 0 until the spool is used, so pages continue from it without a case for null.
CREATE TABLE spool (id INTEGER PRIMARY KEY AUTOINCREMENT, filament INTEGER NOT NULL, start INTEGER,
                    used INTEGER NOT NULL DEFAULT 0, first INTEGER, last INTEGER);
-- A deleted spool's tag stays until the tag's next read. It counts as unknown, as numbers are never reused.
CREATE TABLE tag (uid BLOB PRIMARY KEY, spool INTEGER NOT NULL) WITHOUT ROWID;
-- Each slot's untagged spool with no weight, which the slot's next new spool replaces.
CREATE TABLE loose (slot INTEGER PRIMARY KEY, spool INTEGER NOT NULL);
CREATE INDEX filament_text ON filament (vendor, name, material, colors, library);
CREATE INDEX spool_recent ON spool (last);
CREATE INDEX spool_filament ON spool (filament, last);
