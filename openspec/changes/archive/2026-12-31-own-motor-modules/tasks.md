# Tasks

## 1. Evidence

- [x] 1.1 Run QIDI's three modules against simulated boards and record what they send, when, and what they do with every kind of answer. Verify that two runs are the same.
- [x] 1.2 Write `research/qidi-modules.md` from the runs, with each fact marked run or inferred.

## 2. Max 4

- [x] 2.1 Refuse `UPGRADE_MOTOR`, and take the update checks out of the homing guard, the step-loss monitor and phase correction. Verify that the drivers get nothing.
- [x] 2.2 Add the bus to `vo_klippy.so` and replace `cl_interface.so`. Verify each bad reply, each request that could harm a driver, and every scenario against QIDI's module.
- [x] 2.3 Move `closed_loop.py`'s logic to `vo_klippy.so`. Verify it with its tests and with random sessions against the version before.

## 3. Smart 5

- [x] 3.1 Add the limits and the checks of a touch to `vo_klippy.so` and replace `cuc.so`. Verify every option, every home and every failure against QIDI's module.

## 4. Around it

- [x] 4.1 Take the three modules out of every firmware's list. Verify that a printer whose `~/klipper` has them still installs.
- [x] 4.2 Run the comparison in CI, and update the observations, the READMEs, the firmware release skill, the docs and the changelog.
- [x] 4.3 Run `python3 scripts/check_changed.py` and fix what it reports.
