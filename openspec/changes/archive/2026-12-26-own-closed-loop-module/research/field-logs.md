# Field logs: the Max 4's closed-loop X/Y drivers

Collected 2026-12-24 from `klippy.log` files and support bundles on this repo's issues. Times are the printer's local time as logged. No printer was touched.

## Sample

- 26 Max 4 printers, told apart by a hash of the mainboard's ID, or by reporter where the log had none. Issues 265, 313, 348, 368, 380, 390, 397, 400, 410, 412, 426, 445, 450, 463, 464, 467, 469 (two printers), 479, 481, 489, 522, 544, 547, 553, 565, 576, 594, 613, 653, 669, 680, 681, 686, 692, 693, 718, 739, 791, 799, 903, 921. Dates 2026-11-11 to 2026-12-24.
- 841 h of log after removing overlaps between bundles of the same day. Continuous coverage per printer is 2 to 90 h.
- 277 Klipper starts. 203 of them, on 22 printers, reached the drivers ("Stepper x connected"). The other 74 stopped earlier, on a missing serial port or an MCU that was shut down, and sent the drivers nothing.
- The 203 by kind:

| Kind | How it is told apart | Starts |
| --- | --- | --- |
| Boot | new Klipper process within 90 s of the Linux boot | 44 (34 with a mainboard brown-out/power-on reset flag, so a power cycle) |
| Klipper service restart | new process, Linux already up | 87 |
| `FIRMWARE_RESTART` | MCU reset command, then "Restarting printer" | 67 |
| `RESTART` | "Restarting printer" with no MCU reset | 5 |

- Mainboard firmware on those starts: `02.01.01.12-valve-oil.1` on 170, QIDI's `02.01.01.12` on 33. Every version line read says driver `03.01.10.15`, hardware `9.1`.
- Log times have 1 s resolution, and a `$0x` line doesn't say which driver replied.
- Not used: #437 (its logs are in an encrypted archive), one #544 attachment (404), #478 (its log has TMC2240 X/Y and no `[closed_loop]`, so it isn't a Max 4).

## 1. What happens at a start

### Reboot acknowledgements (`$0x41`)

| Kind | None | One | Two |
| --- | --- | --- | --- |
| Boot (44) | 8 | 23 | 13 |
| Service restart (87) | 66 | 11 | 10 |
| `FIRMWARE_RESTART` (67) | 23 | 33 | 11 |
| `RESTART` (5) | 1 | 1 | 3 |
| All (203) | 98 | 68 | 37 |

- Only 37 of 203 starts (18 %) show both drivers acknowledging. 14 of 22 printers show it at least once, and the same printer varies from start to start.
- With QIDI's mainboard firmware no start showed two (0 of 33: 22 none, 11 one). With Valve Oil's it was 37 of 170. That firmware forwards unknown-length replies only after 50 ms of silence, so a missing line may be a lost reply rather than a driver that didn't reboot.
- With one acknowledgement the log can't say whether it was X or Y.
- The acknowledgements come in the same second as "Stepper x connected" (140 of 142, and two came 1 s later). The drivers therefore answer inside Klipper's connect step, after a power cycle too: 28 of 34 power-cycle starts had at least one.

### First status and version, and the settings

| Measured | Result |
| --- | --- |
| First `$0x37` after "connected" | 6 to 8 s on 196 of 198, 5 s on one, 68 s on one (a system clock step, #680) |
| First `$0x40` without phase correction's own read | 6 to 8 s |
| First `$0x40` with phase correction's read | 2 to 3 s, 24 starts |
| First settings acknowledgement after the ready marker | 5 to 7 s, 6 s on 99 of 106 starts that log a marker |
| All ten settings acknowledgements | within the same second or the next, on 198 of 198 |

- **All ten acknowledgements (two each of `$0x51`, `$0x93`, `$0x88`, `$0x83`, `$0x84`) arrived on 198 of 203 starts. No start had a partial set.**
- The other five had none, and each ended before or as they were due: #921 12-23 22:32:39 (an automatic update restarted Klipper), #576 12-07 21:29:05, #680 12-11 21:16:18 (never reached ready), #380 11-22 23:19:00, #489 12-03 22:38:26.
- QIDI's "skip init cfg (version not ready yet)" appeared on one start, #489 12-03 22:38:26. Klipper was restarted 3 s later, before the retry.
- There is no difference between cold and warm starts in any of these times.
- QIDI's `INIT_GLOBALS` macro, 5 s after ready, sends `SET_MOTOR_TEMP_PROTECT VALUE=12` to both drivers (`$0x4b`) and enables and disables both motors, about 1 s before the settings go out. All 25 printers with a config dump have it.

## 2. Motion or homing before the settings

- **No X/Y move and no homing arm frame (`$0x55`, `$0x56`) came before the settings, in 203 starts.** 91 of the 198 starts with settings had a home before the log or the start ended.
- **One start came within about a second.** #680, 2026-12-11, a `FIRMWARE_RESTART` where both drivers acknowledged `0x41`: "ready:homing" and both `EXIT_ENFORCE_MODE` replies (`$0x82`) at 21:08:58, the settings at 21:08:59, the arm frames at 21:09:00, motion at 21:09:01. The homing macro was already running when the settings were written. Only its own delays put the arm after them.
- The next closest first homes were 4 s (#739 12-15 14:06:54), 6 s (#903 12-22 20:25:15) and 7 s (#791 12-17 09:54:44) after the settings. 4 of 91 were within 10 s, 16 within 30 s, and the median was 109 s.

So the gap is real but no log shows it being hit.

## 3. Run current read before the settings

Phase correction logged `0x47` before QIDI's write on 25 starts of 5 printers. All 5 configs say 1500 mA for both motors.

| Issue | Starts | X | Y | `$0x41` lines on those starts |
| --- | --- | --- | --- | --- |
| 921 | 2 (12-23 13:37, 14:51) | 1500 | **700** | two, both times |
| 921 | 7 | 1500 | 1500 | none |
| 791 | 3 (12-17 09:43, 09:44, 09:53) | **1200** | 1500 | two, two, one |
| 799 | 1 (12-18 08:50) | 1500 | **1200** | none |
| 903 | 3 | 1500 | 1500 | none |
| 739 | 9 | 1500 | 1500 | one on 7, none on 2 |

- **6 of 25 starts, on 3 of 5 printers, had a driver on the wrong run current until QIDI's write.** #921 isn't alone, and 700 isn't the only wrong value.
- In #921, 700 came exactly on the two starts with two `0x41` acknowledgements. In #791 1200 also came with two, and once with one. #799 had none, so a wrong value doesn't need an acknowledged reboot in the log.
- **An acknowledged 1500 doesn't survive a reboot on these drivers.** In #791, X acknowledged the settings at 09:43:51 and again at 09:51:25, and after each of the two power cycles that followed it read 1200 again. In #921, Y read 1500 on later starts without a reboot and 700 again after the next one. That fits a write that takes effect in RAM but isn't what the driver loads at boot, which differs from the design's note that a changed value is written to flash.
- 1200 isn't in any of these three printers' logged configs. Where it comes from is unknown.
- Phase correction switched off on Y on #799's one start, because it read 1200 before QIDI's write, and on seven #921 starts, because the calibration had been saved with the early 700.
- No log holds a `0x47` read after the settings, so none proves the write took. #921's later 1500 readings are indirect evidence that it did.
- Microsteps read 32 on every start.

## 4. Faults and silence

- Status values across 584,179 status lines were only 0 and 1. There was **no driver fault**, no "reports error state", no encoder shutdown, no "not connect" and no `vo_closed_loop_watch` line. The watch only exists in later releases.
- Status went unanswered in 36 episodes. 33 of them hit both drivers together and followed the mainboard, not a driver:
  - 31 after a Klipper shutdown (heater, Box, toolhead or MCU errors). A mainboard that is shut down doesn't pass requests on. QIDI's module goes on polling and prints "No response from stepper x, please check the connection or status" at the fourth miss, 33 times per driver on 6 printers. That message is misleading every time in this sample.
  - 1 after the mainboard's USB connection dropped mid-print (#669 12-01 15:45), and 1 after the mainboard stopped taking commands for 41 s (#380 12-01 20:46).
- After 30 of those 33, the drivers answered at the next start that connected. 21 were a `FIRMWARE_RESTART`, 2 a service restart, 7 followed a power cycle or Linux reboot, and 3 logs end first. No case shows a restart failing to bring the drivers back.
- **Three were a single driver missing a single poll, and it answered the next one, 4 to 5 s after the timeout was logged:**
  - #791 12-17 08:17:19, X, mid-print. The print went on.
  - #397 11-23 17:18:49, Y, during a print start's bed mesh. The mainboard logged an RS485 overrun and checksum error in the second that poll went out.
  - #576 12-07 21:16:12, X, during calibration. The version reply came and the status reply didn't.
- **No driver missed two polls in a row while the mainboard was running**, in 841 h.
- During homing, 6 of 112,441 position-error reads went unanswered, in 5 of 1040 touches.

## 5. Failed homes

- All 1040 X/Y touches the guard watched had their three arm acknowledgements first. 791 also have an "armed" line, from releases that log it. Acknowledgements took 22 ms at best, 50 ms in the middle and 1594 ms at worst.
- **"Not armed" was logged on 2 homes, and both were Klipper shutting down in the middle**, not a driver: #680 12-11 21:07:56, 83 s after the start, and #553 12-07 21:06:05. No home failed on arming with the mainboard running.
- One touch was stopped because a driver went silent. #693 12-13 13:10:27, 67 s after a `FIRMWARE_RESTART`, X missed two questions after 116 mm, answered status within the second, and the next touch passed.
- Four touches were stopped because the other motor fell behind (#553 12-07 21:12:20, 146 s after the start; #469 12-02 10:31:29, 42 s; #426 11-26 00:01:57 and 00:01:59). #426 then failed with "No trigger on y after full movement" at 00:02:30.
- **Klipper stopped mid-home before 10 starts** (#680 nine times, #412 11-25 22:20:39). The last frames were an arm with no recover, so the drivers were left on homing current with the detector armed. Six of those starts reached the drivers. Three logged no `$0x41`, one of them after a power cycle, which clears the state anyway. QIDI's module sends nothing to clear that state. This supports step 2 of the design's setup.

## 6. Operator use of commands and settings

- **None of `DEBUG_CL`, `ENTER_DEBUG_MODE`, `EXIT_DEBUG_MODE`, `TEST_READ_DATA`, `COMP_CODER` or `CLEAR_CODER` appears** in any config dump (25 printers), klippy log, other bundle file, or issue or PR text. `SET_OPERATING_CURRENT` and `SET_RESET_MOTOR` don't appear in configs or logs either.
- Klipper's config dump leaves out comments, and `klippy.log` doesn't record console commands, so one-off console use wouldn't show.
- Closed-loop commands the configs do use, all from stock or Valve Oil files, and which must stay: `SET_MOTOR_TEMP_PROTECT` (`$0x4b`, every start), `EXIT_ENFORCE_MODE` (`$0x82`, every X/Y home), `SET_HOMING_STATE`, `SET_HOMING_MODE`.
- `[closed_loop]` values are stock on 24 of 25 printers. #390 runs both motors at `run_current: 1200`.

## 7. Status values and log volume

| Klipper state | Running (0) | Idle (1) |
| --- | --- | --- |
| Printing | 93,369 (87 %) | 14,141 |
| Print start | 1,036 (9 %) | 10,001 |
| Ready | 156 (0.1 %) | 153,645 |

- The poll writes six lines every 10 s (version, status and "Stepper status" for each driver), about 2,100 an hour whether printing or idle. A third are version replies and a third repeat the status in words.
- In releases that logged them, `$0x39` lines added a median of 3,600 an hour per file, 15,600 at most.
- Together the driver lines were a median 43 % of a log's lines, 84 % at most, and 0.17 MB an hour, 0.51 MB at most (per file, 100 files, some overlapping).

## What this can't show

- These printers belong to people who opened issues, so failures are over-represented and quiet printers are missing. One printer supplies 66 of the 203 starts.
- Every log is from Valve Oil installs or updates. None is a printer that has only run QIDI's software.
- Which driver sent a given `$0x` line, anything under a second, and frames that got no reply.
- The run current or homing settings in effect on printers without phase correction, 21 of 26, and the homing current on any.
- A home attempted before the settings that failed without a log line.
- Many bundles hold only the last 16 MB of a log, so earlier starts are missing.
- Drivers on firmware other than `03.01.10.15`.

## A home before the settings, on the project's Max 4

2026-12-24, Valve Oil 26.12.23.2. This start isn't in the counts above.

| Time | `klippy.log` |
| --- | --- |
| 04:22:55 | Klipper is ready and a print's start begins homing |
| 04:22:57 | `$0x55` from both drivers, then "Y armed, replies in 664 ms" with no detector line, since the version came in the same second |
| 04:22:57 | Phase correction reads X at 1500 and Y at 700 |
| 04:23:01 | Y's touch ends after 194 mm, the drivers leave homing state, and then QIDI's five settings go out |

- The 700 is the homing current, not a lost setting. X was asked before the homing state reached it. Neither driver acknowledged a `0x41` at this start, and all 12 starts read on this printer the day before gave 1500 for both.
- Phase correction in that release switched itself off on Y over it. The version on `dev` reads the settings only after QIDI's write and with the G-code lock, which a home holds.
- The six wrong readings above aren't this. No homing frame came before the settings on any of those starts.
