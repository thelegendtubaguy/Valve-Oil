# Tasks

## 1. Movement label containment

- [x] 1.1 Replace the fixed movement-column width with intrinsic sizing at its existing CSS owner; verify complete button labels and non-overlapping controls in all three locales at phone and touchscreen widths, including both no-homing toggle states.
- [x] 1.2 Verify the built UI against fake Moonraker, unchanged confirmation and print/pause behavior, UI typecheck/tests/build, identifier checks and strict OpenSpec validation.

## 2. Stable controls across printer states

- [x] 2.1 Reserve the width of every conditional action label without exposing hidden labels to assistive technology or adding focus targets.
- [x] 2.2 Widen the existing Home print-action requirement rather than adding a second label rule; retain its print scenarios and describe only observable behavior.
- [x] 2.3 Verify the built UI in English, Spanish and Russian at phone, touchscreen and desktop widths through homing, motors-off and both no-homing states; check label containment and stable wheel geometry.
- [x] 2.4 Run changed-path checks and strict OpenSpec validation and review the implementation diff independently.
