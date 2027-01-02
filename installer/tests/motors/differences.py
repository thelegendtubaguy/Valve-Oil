"""Why Valve Oil's motor modules do something else than QIDI's. apart.json says what, for each scenario here, and
test_motor_modules.py fails on any other difference."""
from __future__ import annotations

import re

EVERYWHERE = {
    # Of QIDI's bus, and nothing reads it. And whether a driver's firmware is Valve Oil's, which QIDI's can't tell
    "status": ("hd_version", "valve_oil_firmware"),
    # What a current is set to, in QIDI's Chinese and in Valve Oil's words, and QIDI's account of its options. The
    # scenarios note what the mainboard was told. Which stall detector X and Y home with, which Valve Oil's says
    "lines": re.compile(r"(// )?([^\x00-\x7f]|[XYZ] motor: [\d.]+ A$|CUC init |cuc [xy]: homes with )"),
}

# The Max 4's bus
SHUTS_DOWN = (
    "A reply of no bytes or one raises in QIDI's bus module, and Klipper shuts down with \"Unhandled exception during "
    "run\", in a print as well. Valve Oil's drops the reply and goes on.")
DAMAGED = (
    "QIDI's hands a damaged reply to whoever listens and asks the next question at once. Valve Oil's drops it, and waits "
    "0.1 s more for a whole one.")
SOONER = (
    "A driver that says nothing gets its next request after 0.5 s instead of 0.6 s. Everything after it comes sooner too, "
    "and a stop then falls up to four steps elsewhere.")
STARTS = "QIDI's Klipper doesn't start without the section or the option, and Valve Oil's bus needs neither."

# The Smart 5's motors
LIMITS = "The same limits, with an error that gives both ends of them. The mainboard gets nothing either way."
BOARD = (
    "QIDI's hands the mainboard a number it can't use, and the mainboard shuts down. Valve Oil's Klipper doesn't start, and "
    "the error names the option.")
UNUSED = (
    "QIDI's Klipper doesn't start with the option out of a range of its own. Nothing uses the option, so Valve Oil's reads "
    "it and goes on.")
THRESHOLD = (
    "Nothing uses CUC_SET_THRESH, which changes the threshold until the next restart, and Valve Oil's doesn't have it. `ec` "
    "in printer.cfg sets it.")
ACCOUNT = (
    "QIDI's takes the touch for good when the mainboard's account of it can't be true. Valve Oil's fails the home.")
AT_ONCE = (
    "QIDI's pushes the toolhead away once more before homing.py ends the home. Valve Oil's ends it after the second touch "
    "in a row that ended as it began.")

REASONS = {
    "The reset waits until the queued moves are done, and then until the drivers have it, since a driver drops its "
    "motor's current for a moment as it takes one.": ("bus_position_error_reset", "bus_commands"),
    DAMAGED: ("bus_answer_with_wrong_checksum", "bus_answer_with_flipped_status", "bus_answer_cut_short",
              "bus_answer_too_long", "bus_answer_with_another_start"),
    SHUTS_DOWN: ("bus_answer_of_one_byte", "bus_answer_of_no_bytes", "bus_noise_at_rest", "bus_short_answer_in_a_touch"),
    "Valve Oil's logs a damaged reply.": ("bus_answer_with_noise_first",),
    "QIDI's takes any reply of the asked driver for its answer. Valve Oil's waits for the one that names the function.":
        ("bus_answer_of_another_function",),
    "The log has the silence before the other driver's reply instead of after it.":
        ("bus_answer_from_the_other_driver", "bus_answer_from_a_stranger", "bus_answer_never"),
    SOONER: ("bus_answer_late", "bus_x_silent_from_the_start", "bus_both_silent_from_the_start", "bus_cut_while_moving",
             "bus_silent_in_a_touch"),
    "QIDI's bus sends one more request after Klipper has shut down.":
        (*(f"bus_fault_{code}" for code in range(2, 10)), "bus_fault_in_a_touch"),
    "A request falls due at the very moment of the stop or the reset. Valve Oil's goes out 0.2 ms before it, and QIDI's "
    "after it. So what follows comes 0.2 ms later, up to two steps elsewhere.":
        ("bus_firmware_restart",),
    "An error in another module's handler for a reply shuts Klipper down with QIDI's. Valve Oil's logs it and goes on.":
        ("bus_listener_that_fails",),
    STARTS: ("bus_config_no_addr", "bus_config_no_mcu", "bus_config_no_section"),
    "The error names the section and the option.": ("bus_config_two_drivers_at_one_address",),
    "QIDI's refuses UPGRADE_MOTOR_V13 for these drivers in klippy.log alone. Valve Oil's console says so too.":
        ("bus_upgrade_commands",),
    "The driver gets the same bytes, 30 ms later from the loader's start on. Valve Oil's turns the motors off first, and "
    "gives the driver its settings as soon as it's back, or forgets its version when it isn't.":
        ("update_x", "update_y", "update_loader_that_doesnt_ask", "update_silent_loader", "update_loader_that_stops",
         "update_lost_answers", "update_refused_packets", "update_driver_that_stays_away"),
    "QIDI's sends a driver any file. Valve Oil's sends only one of an image's size.": ("update_refused",),
    "While a driver is written, QIDI's drops a command for either without a word, and Valve Oil's says why.":
        ("update_interrupted",),

    "No stock config homes Z by its stall, which the mainboard never sees, so the home fails with both after every retry. "
    "As a touch ends, the same commands go out within 1 ms in another order.": ("stall_home_z",),
    "As a touch that ends at once does, the same commands go out within 1 ms in another order, and it takes 0.02 ms more.":
        ("stall_at_once_around_a_failed_home",),
    "A home that fails leaves the motors on their homing current with QIDI's until one works. Valve Oil's gives them the "
    "run current as they turn off.": ("stall_never_comes", "stall_config_mt_0", "stall_config_mt_3"),
    "Valve Oil's has SET_CUC_CURRENT and CUC_READ, in English. Nothing uses the others.":
        ("stall_commands", "stall_commands_in_a_touch"),
    "Valve Oil's has no CUC_LOG, which lists QIDI's objects in the log, or shuts Klipper down where no probe has a chip.":
        ("stall_log", "stall_log_without_a_probe"),
    "QIDI's takes 0 A and currents the mainboard refuses from printer.cfg, and the axis then has little or no force. Valve "
    "Oil's refuses them.": ("stall_current_of_0", "stall_current_of_0.05"),
    LIMITS: (*(f"stall_current_of_{value}" for value in ("under_0", "2.1", "3", "20", "1000", "without_end")),
             "stall_config_ec_0", "stall_config_ec_-1", "stall_config_microestep_0", "stall_config_microestep_256",
             *(f"stall_config_current_{value}" for value in ("0", "-1", "0.05", "2.1", "3", "20", "1000")),
             *(f"stall_config_{gain}_-1" for gain in ("m_kp", "m_ki", "m_kd", "s_kp", "s_ki", "s_kd"))),
    THRESHOLD: tuple(f"stall_threshold_of_{value}" for value in ("0", "under_0", "70", "1000000")),
    AT_ONCE: ("stall_comes_at_once",),
    "The home fails with both. With QIDI's the trigger synchronisation then never ends, and the next home fails as well. "
    "Valve Oil's ends it.": ("stall_home_state_lost",),
    ACCOUNT: ("stall_home_state_still_homing", "stall_home_state_with_a_trigger_clock_in_the_future"),
    "The home fails with both, and Valve Oil's error says why.": ("stall_home_state_with_no_trigger_clock",),
    "After a restart in a home, QIDI's leaves X and Y on their homing current until the next home. "
    "Valve Oil's gives them the run current as Klipper starts.": ("stall_restart_in_a_touch",),
    UNUSED: (*(f"stall_config_theshold_{value}" for value in ("0", "-1", "10000")),
             *(f"stall_config_homing_delay_us_{value}" for value in ("0", "-1", "5000000"))),
    BOARD: ("stall_config_mt_4", "stall_config_mt_-1", "stall_config_microestep_8"),
    "The mainboard hardly sees a stall over 25, or none at all, so Valve Oil's sends it 25 and says so in the log.":
        ("stall_config_ec_500",),
    "QIDI's sends a threshold too large for the command, cut to its low 32 bits. Valve Oil's Klipper doesn't start over "
    "1000.": ("stall_config_ec_5000000",),
    "The mainboard takes 64, and QIDI's Klipper doesn't.": ("stall_config_microestep_64",),
}
WHY = {name: reason for reason, names in REASONS.items() for name in names}
