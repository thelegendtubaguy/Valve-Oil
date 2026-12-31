-- Added to filaments.db beside the installer's tables and the log's (share/sqlite.rs), which holds each of the
-- operator's filaments under a UUID and each edit of Valve Oil's under `shipped:<ID>:<UUID>`, with its ID on this
-- printer in `local`.

-- Every pair of ID and name a filament has had on any printer, as tags written there hold. own is 1 for one it had on
-- this printer.
CREATE TABLE filament_name (item BLOB NOT NULL, id TEXT NOT NULL, name TEXT NOT NULL, own INTEGER NOT NULL,
                            PRIMARY KEY (item, id, name)) WITHOUT ROWID;

-- What Klipper reads a tag by.
CREATE VIEW tag_names AS SELECT n.id AS tag_id, n.name AS tag_name, s.local AS id, n.own AS own
    FROM filament_name n CROSS JOIN share_item s ON s.id = n.item WHERE s.local <> '';

-- An ID goes to another filament once its own is deleted, also by an earlier release, which knows none of these tables.
-- An empty local says that this item is the one that was deleted.
CREATE TRIGGER filament_deleted AFTER DELETE ON operator BEGIN
    UPDATE share_item SET local = '' WHERE local = OLD.id;
END;
