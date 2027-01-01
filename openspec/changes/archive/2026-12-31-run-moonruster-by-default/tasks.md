# Tasks

- [x] 1.1 Run Moonruster at the end of each install, keep `off`, and go back to QIDI's Moonraker when it can't run. Verify each case, and a power cut before any change, with unit tests.
- [x] 1.2 Start QIDI's Moonraker when an install changed it, also where Moonruster runs. Verify with a unit test.
- [x] 1.3 Stop counting starts the power ended after an answer. Verify with a unit test.
- [x] 1.4 Run the switch in the safety check's crash runs and take its call sites out of `unreached.yaml`. Verify with `scripts/check_safety.py --only crash`.
- [x] 1.5 Let `scripts/check_moonruster.py` turn it on as an install does. Verify that it passes.
- [x] 1.6 Update the docs, the support bundle, and CHANGELOG.md. Verify with `python3 scripts/check_docs.py`.
