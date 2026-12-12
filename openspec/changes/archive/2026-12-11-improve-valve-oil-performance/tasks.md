# Tasks

## 1. QIDI agent

- [x] 1.1 Keep one library snapshot in `Files` for list and stats, drop it on `notify_filelist_changed`, and make it again after a second. Cover concurrent list and stats, a 1,000-file library, notified and unnotified changes, symlinks, `.cache`, and a corrupt archive in the Rust and interface tests.
- [x] 1.2 Build the Klipper switch's answer before the restart thread starts.

## 2. Valve Oil UI

- [x] 2.1 Draw Home's light previews at most 15 times a second from the shared `requestAnimationFrame` loop.
- [x] 2.2 Read the newest bed-soak run for each target and the live run while Setup is shown, and the rest of the archive four at a time once Past runs opens. Test which runs are read, the batches, and the live run.

## 3. Homing and the VO screen

- [x] 3.1 Stop QIDI's Z second home after 10 disagreeing pairs in every installed `homing.py`, update the patch hashes, and test agreement, agreement after QIDI's re-zero, and the stop against each copy.
- [x] 3.2 Take the VO screen's last metadata answer to be the one that leaves nothing asked with every file asked, and test that a print redoes a 120-file time order at most every 25 answers and with the last.

## 4. Tests

- [x] 4.1 Give each interface test worker its own set of ports.
- [x] 4.2 Test that an action checks the printer afresh after a shared status answer.
- [x] 4.3 Test that the VO screen reads each writer of a `VO_SCREEN_CONTROL` FIFO in turn.

## 5. Checks

- [x] 5.1 Rebuild the committed `vo-services` binary and run `python3 scripts/check_changed.py`.
