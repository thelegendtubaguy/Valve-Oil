## 1. No unattended resume of a paused print

- [x] 1.1 In `vo-qidi-agent`'s resume, remember whether the print was printing or paused when the error came; restart Klipper's firmware as before; resume only a printing print; for a paused one mark the newest job `interrupted` when it is `klippy_shutdown` or `klippy_disconnect`, and log which. Tests for both, and for the retry after `Failed automated reset of MCU`.

## 2. Resume from where the toolhead is

- [x] 2.1 Record `toolhead.position` as `vo_toolhead_position` in `print_state` with each record while printing and on each change while paused. Tests.
- [x] 2.2 In `vo_box_flow_recovery`'s wrap of QIDI's resume, set `SET_KINEMATIC_POSITION` from `vo_toolhead_position` and lift to at least its Z before `G28 X Y`; leave QIDI's script for a missing or out-of-range position. Flow tests for a resume after a pause and after a stop while printing, on every printer.

## 3. Resume offer on the VO screen

- [x] 3.1 Offer the power-loss resume on the VO screen with VO UI's rules (newest job interrupted, recorded layer above 1, Klipper ready, nothing printing or paused), Resume sending `printer.print.power_off_print` and Discard marking the job cancelled, and **Load filament first** while the toolhead switch sees none. Tests.
- [x] 3.2 Refuse QIDI's resume in Klipper while the toolhead switch sees no filament, and show **Load filament first** in VO UI's offer. Tests.
