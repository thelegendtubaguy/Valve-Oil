## Context

QIDI's `box_heater_fan` runs each fan on the Box MCU as software PWM at 100 Hz and reads its `fan_speed` and `idle_speed` once a second. `box.cfg` can't set either, since `box_config` doesn't pass them on. `vo_box_circulation` already sets the same objects' `heater_temp` each second. Fan A is over the left two spools and fan B over the right two, and each cools its own side of the heating plate, whose NTC sensors are `heater_temp_a_box<N>` and `heater_temp_b_box<N>`.

## Goals / Non-Goals

**Goals:** an operator finds each fan's quietest speed by ear; a slow fan doesn't leave the heating plate to run hot.

**Non-Goals:** steadier Box heater control, which is what makes the plate swing while the Box holds its temperature; a change to the Box firmware or `box.cfg`.

## Decisions

- **`vo_box_circulation` sets the speeds.** It already runs a check a second on these fans, and QIDI's fan keeps deciding when they run. Nothing is added to the Box firmware.
- **Each fan follows its own side's sensor.** In the heating test the hotter side was the one with the slower fan, and it changed sides when the speeds were swapped.
- **A sensor with no reading means full speed**, so a failed sensor never leaves a fan slow over a hot plate.
- **Changes under 2% aren't sent** while the plate warms or cools, except to reach either end, so a sensor's noise doesn't send the Box a command every second.
- **Full speed wins** when its temperature is at or below the one the fans speed up from. The fan then goes from its saved speed straight to full.
- **The sound check needs no command.** A changed speed shortens what QIDI's fan has counted of its run-on, so it runs about 20 seconds more by its own rules. A saved speed read at Klipper's start isn't a change.
- **Box numbers in the names.** Each Box keeps its number wherever it is plugged in, so its speeds stay with it.

## Risks / Trade-offs

- A slow fan lengthens heating. The docs say so, and the heating plate limit holds the heater back above 110 °C.
- While the Box holds its temperature the plate can cross the ramp every several minutes, so the fans rise and fall. Moving the two temperatures changes how much.
