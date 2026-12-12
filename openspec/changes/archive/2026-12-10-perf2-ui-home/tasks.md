## 1. Camera

- [x] 1.1 `CameraView` streams only while the tab is shown and the camera is on screen, ends the stream on unmount, and stops looking for the stream's size once it fails.
- [x] 1.2 One shared camera list, loaded per connection and updated by `notify_webcams_changed`.

## 2. Home cost

- [x] 2.1 Light previews on one loop, only while seen, still during prints and for still effects.
- [x] 2.2 Filament path pulse on transform and opacity, shimmer `will-change`, progress in 0.1% steps.
- [x] 2.3 Narrow selectors for Home's root, Temperatures, heater rows, extrude summary, Health, pause at layer, exclude object, Tune's fans, PrintDialog, Control's limits, extruder, fans, and Box heater limits.
- [x] 2.4 Memoized temperature chart lines and sparklines, pointer moves once a frame.
- [x] 2.5 Folded console and recent files read nothing; Box dialogs built only while open; Filaments page renders one layout and reads the Box on demand; Box sketch pulse in its own filter group.

## 3. Input

- [x] 3.1 Stepper bursts in `Stepper` and `TargetStepper`, with tests.
- [x] 3.2 Slider keeps its draft during a drag or arrow keys, and sends arrow keys once they stop.
- [x] 3.3 Jogs start from the last jog's target while the report lags, with tests.

## 4. Browser checks

- [x] 4.1 Against the fake Moonraker, hide the tab on Home: the camera stream's image is gone within 3 seconds and nothing is asked of the camera while hidden; showing the tab opens the stream again.
- [x] 4.2 Against the fake Moonraker, Home's light previews draw nothing during a print, including an animated effect as the print's progress moves, and move again after it.
- [x] 4.3 Click a heater target's + three times quickly: the target moves three steps with one `SET_HEATER_TEMPERATURE` sent.
