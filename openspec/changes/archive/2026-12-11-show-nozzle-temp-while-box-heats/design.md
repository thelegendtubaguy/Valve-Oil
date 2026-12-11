## Context

QIDI's Box flows report their step in `multi_color_controller.task`. `BOX_HEAT` and `EXT_HEAT` heat the nozzle before a load, unload, or eject. Valve Oil UI's Operation and the VO screen's Box tab turn the step into text, adding the extruder's target while it heats, but neither shows the extruder's temperature. Both clients already follow `extruder.temperature` and `extruder.target`.

## Goals / Non-Goals

**Goals:**
- The nozzle's live temperature beside a running heat step, in both clients, within the space the step's text already has on every panel the VO screen draws on.

**Non-Goals:**
- A progress bar or time estimate for the heat step. Home's heater tiles already estimate time to target.
- Changing QIDI's ported step text in `ui/src/qidi/`, which stays in step with the Fluidd fork.

## Decisions

**The reading sits at the right of the step's line.** The VO screen's Box tab has no spare line under the step's text with a Box attached, so the reading takes the right end of the title row, a flame icon in the accent color and the reading in bold, as Control's Extruder shows the nozzle. Valve Oil UI puts the same at the right of Operation's row, before the Box icon.

**The text drops the target while the reading shows it.** `Heating nozzle to 240 °C for the external spool` beside `187 / 240 °C` didn't fit the External spool card's row at 800×480 and was cut short. Without the target it fits in English and Russian on every panel, and nothing is lost. Valve Oil UI drops it the same way, from the step text the fork's code gives, so both clients read alike. A failed heat step shows no reading and keeps the target in its text.

**Rounding.** Both clients round half up, as VO UI's `Math.round` does (`heaters::js_round` on the VO screen).

**Subscriptions.** Nothing is added. The VO screen's awake subscription already has the whole `extruder` object, and the Box tab never shows while it sleeps.
