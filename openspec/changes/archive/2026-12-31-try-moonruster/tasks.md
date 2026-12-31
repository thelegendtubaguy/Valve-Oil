# Tasks

- [x] 1.1 Add the launcher and its note. Verify each fallback, and that asked-for restarts never count, with unit tests.
- [x] 1.2 Add `moonruster.sh on`, `off`, and `status`, and call it from install, update, and uninstall. Verify with unit tests that off changes nothing, and that a Moonraker starts after a power cut before any change.
- [x] 1.3 Build Moonruster from its pinned commit into the bundle, with its license notices. Verify with the bundle's smoke test and `scripts/rust_licenses.py --program moonruster --check`.
- [x] 1.4 Add `scripts/check_moonruster.py`, which runs both servers under systemd on one database. Verify that it passes, and run it in CI.
- [x] 1.5 Name the server in the support bundle, and warn once QIDI's took over. Verify with unit and interface tests.
- [x] 1.6 Add `docs/moonruster.md` and a CHANGELOG.md line. Verify with `python3 scripts/check_docs.py`.
