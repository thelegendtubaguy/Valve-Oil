## 1. File and history reads

- [x] 1.1 Kept reads with retain, gap, stale marking, reconnect, and in-flight replay; root lists, folders, and disk usage on them.
- [x] 1.2 Apply `notify_filelist_changed` to root lists and folders, and `notify_history_changed` to the recent jobs.
- [x] 1.3 Metadata kept per version, confirmed from listings after a reconnect, 404 kept until a change or 2 minutes, seeded from folder listings.
- [x] 1.4 History screen's totals, queue, and timelapse only while it's open, first page from the kept jobs.
- [x] 1.5 Tests: requests per Home and Files visit, per upload, change, new folder, reconnect, and History visit, and the pure notice handling.

## 2. Screens

- [x] 2.1 Rows ask for metadata when near the screen, 200 rows at a time, one layout by width.
- [x] 2.2 Search over every file, sorted, with no 300 cap. Tests.
- [x] 2.3 Versioned thumbnail and G-code URLs, smallest fitting thumbnail. Tests.
- [x] 2.4 Timelapse frame held while the tab is hidden. Zip stored during a print.

## 3. G-code preview

- [x] 3.1 Size prompt on the preview screen, one kept file on low-memory devices, throttled parse progress.
- [x] 3.2 Parser arrays sized from the file and trimmed.
- [x] 3.3 Layer builder for following a print, with tests against the whole-layer build.

## 4. Browser checks

- [x] 4.2 Against the fake Moonraker, add a USB folder of files with Home open: one `server.files.list` follows its notice, and the files appear in Home's recent files and in Files.
- [x] 4.3 During a print, move between Home, Files, and History for a minute: no `server.files.list` or `server.history.list` after the first.
