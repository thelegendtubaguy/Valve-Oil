## Context

Moonraker sends `notify_filelist_changed` for each file or folder created, changed, moved, or deleted under a root, with the item's path, modified time, and size, and `notify_history_changed` with the whole job for `added` and `finished`. Its file handler is Tornado's static file handler, which lets the browser keep a response for as long as it likes when the request has a `v` query argument. `server.files.list` walks the whole root and `server.files.metadata` reads a file's metadata from Moonraker's database, which issue #489 showed can starve Moonraker on a large library.

## Goals / Non-Goals

**Goals:** ask Moonraker only for what changed, keep every screen's behavior, and keep the browser's memory bounded over days.

**Non-Goals:** storing file lists or metadata across page loads (the browser's HTTP cache keeps thumbnails and G-code files), changing Moonraker, and Fluidd's file handling.

## Decisions

- **One kept read per resource.** The root lists, the recent 500 jobs, the G-code folder's disk usage, and opened folders (up to 40) are kept reads. A read is retained by the screens showing it, refreshed only while retained and connected, at most once per gap (1 s, 30 s for disk usage), and marked stale on disconnect. A reconnect reads every retained one once.
- **Apply notices, read for the rest.** File creates, changes, moves, and deletes are applied to the kept root list. Files in the G-code folder without a G-code extension, such as the pictures under `.thumbs`, and anything under `.git` are skipped, as Moonraker's list skips them. A folder created, moved, or deleted, or a root update, marks the list stale. A notice that arrives while a read is in flight is applied to its answer as well. A folder listing is read again only for a change in that folder or a direct subfolder.
- **Metadata by version.** Kept metadata belongs to a connection. After a reconnect, an entry whose modified time matches the new root list is confirmed without asking. A changed file's entry is dropped by its notice. A 404 is kept until the next change in the G-code folder or for 2 minutes, since Moonraker may read a USB drive's files later. Other failures aren't kept. Extended folder listings seed it. Entries beyond 3000 go oldest first.
- **History from notices.** `added` and `finished` upsert the job and `deleted` drops it. Any other action, and a discarded power-loss resume, reads the recent jobs again.
- **Rows ask when seen.** One shared IntersectionObserver with a 200 px margin tells each row when it comes near the screen, and the row asks for metadata only then. Lists render 200 rows at a time, adding more when the last comes near the screen. Only the table or the phone list is rendered, by width.
- **Versioned URLs.** Thumbnails and the preview's G-code download add `?v=<modified>`. Thumbnail sizes are picked as the smallest that covers the shown size at the screen's pixel ratio (up to 3), within 400 px or the shown size.
- **Preview memory.** The parser starts its move arrays sized from the file size (one move per 20 bytes) and trims them when done, rather than doubling from a small start. The prompt threshold comes from `navigator.deviceMemory`, or 2 GB on a touch device that doesn't report it: 200 MB at 8 GB or more, 100 MB at 4 GB, 50 MB below.
- **Following a print.** A layer builder keeps the current layer's path text between updates and returns each group's new piece, and the canvas extends each group's Path2D with it. Moving back, or a new layer, file, or option, builds again from the layer's start. The text equals the whole-layer build's.

## Risks / Trade-offs

- A change Moonraker makes without a notice, such as a file copied straight into `gcodes` over SSH, shows only after the next reconnect or a notice that marks the list stale. Moonraker's own file watcher sends notices for those in most cases, and a page reload always reads again.
- Disk usage updates up to 30 s after a change.
- Kept history covers the last 500 jobs. History's later pages read from Moonraker as before.
