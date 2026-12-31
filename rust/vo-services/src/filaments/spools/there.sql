-- What is in the slots of paired printers (there.rs), one row for each slot with a spool. Its ID is below 0, made from
-- the printer's and the slot, so it never meets a spool's number. A spool every printer has goes by one of its UUIDs,
-- and any other by its filament alone. last is when it was put there.
CREATE TABLE IF NOT EXISTS there (id INTEGER PRIMARY KEY, spool BLOB, filament INTEGER, last INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS there_spool ON there (spool) WHERE spool IS NOT NULL;
CREATE INDEX IF NOT EXISTS there_last ON there (last) WHERE filament IS NOT NULL;
CREATE INDEX IF NOT EXISTS there_filament ON there (filament, last) WHERE filament IS NOT NULL;
