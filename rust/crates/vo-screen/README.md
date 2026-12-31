# VO screen

The VO screen is Valve Oil's touchscreen app for the Max 4, Plus 5, and Smart 5, and for the Q2 (480x272, scaled). It is
this library crate, run as `vo-services screen` (`vo_screen::run`), so it ships in the program Valve Oil's services run from. The plan, the
approved mockups, and the performance budget are in `openspec/changes/add-vo-screen/`. Every screen is built from its
approved mockup (React source in the mockup page, drawn with VO UI's `ui/src/styles.css`), and does what VO UI
does, with VO UI's commands, except where a difference makes sense on a touchscreen at the printer (`AGENTS.md`). The look and layout rules in [`ui/README.md`](../../../ui/README.md#look-and-layout) apply
here too.

## Build and check

It builds and checks with the rest of `rust/` (`rust/README.md`). In `rust/`, `cargo test -p vo-screen` runs its
tests, and `python3 scripts/build_vo_services.py` builds the printers' program. The
crate keeps its own `rustfmt.toml`. It talks to Moonraker through `vo_moonraker` (`src/data/moonraker.rs` adapts it to
the app's events) and names printer paths and devices through `vo_common`, so the interface tests can stand files in
for the framebuffer, touchscreen, and backlight.

## Drawing a screen without a printer

```sh
cargo run --release -p vo-services -- screen render crates/vo-screen/tests/fixtures/printing.json /tmp/printing.png
```

`render` draws a state saved as JSON (see `src/fixture.rs` for what it holds) to a PNG at the panel's 800x480, to
compare with the screen's mockup. `--panel 480x272` draws it on a 480x272 panel instead. Screens are 800 CSS px wide
on every panel and as tall as the panel's screen: 480 on 800x480, and 453 on 480x272, which the renderer draws at 0.6
to fill the panel (`gfx::geom::Scale`). Other sizes are refused. A screen lays out in `frame::content()` and covers
`frame::screen()`, which follow the panel's height, so it fits both without a layout of its own for either. `--repeat N` times a frame where nothing changed,
`--whole N` a frame drawn whole, `--profile N` each kind of drawing step, `--bands N` each kind as the renderer draws
it, a band at a time (both at 800x480 whatever the panel), and `--updates N` frames as a print's status changes them.
Keep comparison output out of the repository.

Every fixture in `tests/fixtures/` is also a test: `tests/redraw.rs` checks that each screen, drawn only where it
changed as its status changes and after every other screen, gives the same pixels as drawing it whole, on both panel
sizes. Add a fixture for each new screen or state.

## How a screen is written

A screen is a function from the state (`src/data/state.rs`) to a frame. It lays out `Rect`s in CSS pixels, the
mockups' units, inside `screens::frame::CONTENT`, and records VO UI's components from `src/ui/widgets.rs` into a `Ui`:
`card`, `button` (plain, primary, danger, chosen), `estop`, `pill`, `section_label`, `rail_item`, `bar`, `spool`,
`spark`, `confirm`, `back_title`, `stepper`, and text placed in CSS line boxes (`text`, `text_fit`, `text_right`,
`text_center`, `text_runs`, `para`). Untouched text gets Tailwind's line height of 1.5 (`widgets::lh`);
`leading-tight` and `leading-none` are 1.25 and 1. Colors come from `ui.theme`, VO UI's dark theme with the printer's
accent. Larger components have their own files in `src/ui/`: `keypad`, `keyboard`, `picker`, `segments` (tabs in the
top bar), `slider`, `toast`, and `toggle`.

A screen that keeps something of its own while it shows, such as Control's step size, an open keypad, or a target
waiting for taps to stop, keeps it in `View` (Control's is `screens::control::ControlView`) and gets its own
`Action` variant that wraps the screen's actions.

Controls send an `Action` (`src/screens/mod.rs`); the app carries it out in `src/app.rs` with the Moonraker call or
Klipper command VO UI sends, kept in `src/data/commands.rs` with a test against VO UI's. A screen never draws pixels
itself: the renderer compares each frame's steps with the last and redraws only what changed, so a screen rebuilds
its whole frame whenever the state changes.

The frame (rail and top bar) is drawn after the screen. Use `screens::scroll` for touch scrolling without a
scrollbar. For a vertical pane, record `ui.hit_count()` before drawing the rows, then call `scroll::clip` before
adding fixed controls. It masks overflow and clips the rows' touch targets to the same viewport. Lists that show
whole rows use `scroll::Rows` for both layout and dragging. The app delivers only the latest `Gesture::Drag` at
most every 16 ms, so measure each drag from the press. Pickers and other overlays are drawn after the frame.
`ui::toggle` is VO UI's switch and `ui::picker` a list of choices over the screen, for what a `<select>` does in VO UI.
Objects a screen reads must be subscribed: add them to `SUBSCRIBE` in `src/data/printer.rs`, or to `SUBSCRIBE_FIELDS`
with only the fields read. Each subscribed field
that changes costs the printer a message, and the screen a frame, though Klipper sends its status once a second and each
update makes one frame, with the charts' sample (`src/app/pace.rs`), while a touch's comes at once. An object only one page needs, such as the
toolhead's position on Objects, goes in `Printer::extra` while that page shows and comes out after. While the screen
sleeps, `Printer::asleep` keeps only what wakes it, what standby acts on, and what its screensaver shows (`ASLEEP`).
A fixture, and a test that uses `Printer::merge` or `set_settings`, drops what isn't in these lists or in `SETTINGS`, the
configuration sections kept, so a missing field fails its test.
`App::subscription_tick` sends a subscription that adds objects at once, and one that drops some after a second and
twice, since QIDI's Moonraker builds Klipper's subscription with this connection's previous one still in it.

Text Valve Oil writes comes in English, French, Hungarian, Russian, Simplified Chinese, and Japanese ("Translations"
below), so "Box" stays "Box". Each character is drawn in Montserrat when it has the glyph and otherwise in a Noto Sans
SC subset (`scripts/fonts/NotoSansSC-VF.ttf`), as a browser falls back between fonts. The subset holds the common
Chinese characters (`THIRD_PARTY_NOTICES.md` says how it is made). An M PLUS 1 subset (`scripts/fonts/MPLUS1-VF.ttf`)
gives Japanese its kana and kanji: it comes before Noto while the screen is in Japanese and after it otherwise. A test
fails when the VO screen's source or messages use a character no font has, so the subset is made again with it. Measure
and fit text in the language it is drawn in, and add a `-ru`, `-hu`, `-zh`, or `-ja` fixture (`"language": "ru"`) for a
screen whose labels might not fit in that language. Every fixture's layout test runs in every language.

Prints' tabs are Files, Folders, Queue, History, Share, and USB, in that order (`screens::files::title`). Queue shows on a
printer that keeps one, Share while a share is set up and the printer is free, and USB while a drive is in. They have to
fit beside Sort and the grid/list switch in every language, also while Stop shows, so they stand closer, then get smaller,
and last one button takes the switch's place.

Memory has the least room of the budget. A screen drops what it holds when the operator leaves it, and two seconds
after a screen is left, `panel::memory::trim_program` drops the program's pages the new screen doesn't run, which the
other services' code and the start-up warm-up would otherwise keep counted. Files drops its pictures and a big
folder's listing. History reads 25 prints at a time as it scrolls, keeps about 300 B of each, and drops them all with the
tab. Files keeps what saves Moonraker work on the next visit and costs little to hold, which is the print
history (kept current by Moonraker's history notices), each file's slicer time for sorting by time (kept until
`notify_filelist_changed` names the file or its modified time changes), the metadata of the files on the screen, a
listing of up to 300 files and folders, and the queued files' metadata, with the few pictures Home shows of them. Prints
queued on paired printers (`src/data/other_queues.rs`) are held only while Home, the Queue tab, or their print options show
them, with only the pictures on the screen.

## Translations

The screen says most things in VO UI's words and takes them from VO UI's own messages
(`ui/src/i18n/locales/<language>/`), so a fix there changes both. What only the screen says is in
`locales/<language>.json`, in the same form: nested keys, `{{values}}` inside whole sentences, and the terms in
`ui/src/i18n/GLOSSARY.md`. Translations and fixes to them are welcome as pull requests.

- Messages under `screen` in `locales/<language>.json` are the screen's own, the same keys in every language.
- The rest have a VO UI message's key and give one language the screen's words in place of VO UI's, such as a shorter
  one. Take such a line out to say what VO UI says.
- `locales/vo-ui.json` lists the VO UI messages the source has in English.

In the source, `ui.tr("Cool down")` or `language.text("Cool down")` finds a message by its English. A message with
values goes by its key, as `say!(language, "files.share.copying", name = file)` does, and so does one whose English
another message has too. `language.plural` picks the form for a count. For new text, look for it in VO UI's messages
first. Name its key in `say!`, or list the key in `locales/vo-ui.json`. If VO UI doesn't say it, add it to every
`locales/<language>.json`.

`build.rs` packs all of it into the program, so nothing is read or kept while the screen runs. The build fails on a
message a language doesn't have, on two messages with the same English, and on a line that says what VO UI says
already. `src/data/i18n.rs`'s tests fail on a message nothing shows, on text without a message, and on `{{values}}`
that differ between languages.

## Measuring on a printer

`bench/measure.sh` measures CPU, memory, time to the first frame, and tap-to-panel time for scripted taps on Home,
Home with a print's status stream (`bench/print_relay.py`, which passes Moonraker through and replaces Klipper's
status with a print's once a second, as Klipper sends it, so nothing moves or heats), Files, Box, Settings, and
standby. It stops the touchscreen app that runs, the installed VO screen or QIDI's, while it runs and starts it after.
Copy `vo-services` from the folder `python3 scripts/build_vo_services.py` prints and both files to a folder in `/tmp` on the printer (not `/dev/shm`,
which can't run programs) and run `sh measure.sh <folder> [seconds] [screens]`. `TAPS` sets how many times it taps
each way (10) and `GAP` the seconds between taps (1.5). `SAVER` runs it with that screensaver in place of the saved
one, through the relay with Klipper's own status, so standby can be measured with each. With `VO_SCREEN_LOG` set, as the bench sets it, each tap's frame
also gets a `tap-stages` line in the log: the time from the touch to the loop taking it up, handling it, waiting for
the frame, building it, finding what changed, rasterizing, and copying to the panel, with the page faults and context
switches the main thread took meanwhile.
