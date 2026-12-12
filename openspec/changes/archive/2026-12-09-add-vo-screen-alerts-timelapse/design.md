## Context

VO UI's Settings → Printer draws each saved setting from `ui/src/state/vo-settings.ts`, and its Settings → Timelapse (`ui/src/components/settings/Timelapse.tsx`) reads and posts moonraker-timelapse's settings. The VO screen's Settings → Printer has Motors off when idle only, and the VO screen already reads `machine.timelapse.get_settings` for the case light's sleep.

## Decisions

- **Timelapse is a page off Settings → Printer, not a sixth Settings tab.** The top bar has no room for another tab beside the clock. The page's top bar holds back, its name, and Capture, Parking, and Render, as the Time zone page holds back and its name.
- **Lists for the tune, camera, and park position.** They are `<select>`s in VO UI, with seven and eight choices, so they open `ui::picker` as the mesh picker does. Mode has two choices and is drawn as buttons in the row.
- **Numbers are − and + steppers, VO UI's `Stepper` without typing.** The steps, limits, and rounding are VO UI's. The keypad takes whole numbers only, and several settings have decimals.
- **Scroll by rows.** Parking has up to 12 rows and Render 9, and seven fit. A drag moves the rows a row at a time, as the Time zone page's places, with a thin bar to show there is more.
- **Shown at once, then as moonraker-timelapse answers.** A change sets the shown value, posts it, and takes the settings `post_settings` returns. A refused post reads the settings again. A locked setting isn't sent.
- **`notify_timelapse_event` reaches the app.** Only `newsetting` changes anything. Its frame events come once a layer during a timelapse print.
