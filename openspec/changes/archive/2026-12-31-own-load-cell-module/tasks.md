# Tasks

## 1. Evidence

- [x] 1.1 Run QIDI's three modules on the emulated toolhead firmware, for every printer's stock config, and record each scenario in `installer/tests/load_cell/recording.json` with the modules' hashes. Verify with a test that runs them against it.
- [x] 1.2 Write `research/qidi-modules.md` from the runs, with each fact marked run or inferred.

## 2. The module

- [x] 2.1 Add the operations, reply checks, retries, trigger check and threshold to `vo_klippy.so`. Verify each command's bytes, each query lost six times, late, broken and foreign replies, a trigger outside the touch, a touch longer than the board's clock takes to come around, and every bad pointer.
- [x] 2.2 Replace `probe_air.py`. Verify every scenario against the recording on every printer, with each difference listed with its reason, and that Klipper doesn't start without the library.

## 3. Around it

- [x] 3.1 Move the Box's load check, the load-cell check, the pressure advance measurement and `vo_klipper_health` to the module's own methods. Verify with their tests and the flows that load, home, probe, mesh and start a print.
- [x] 3.2 Take the three modules out of every firmware's list. Verify that a printer whose `~/klipper` has them still installs, and that the tree has none.
- [x] 3.3 Update the observations, `klipper/README.md`, the library's README, the firmware release skill, the docs and the changelog.
- [x] 3.4 Run `python3 scripts/check_changed.py` and fix what it reports.
