# Driver exchanges inside `klippy:connect`, through `cl_interface.so`

Exchanges work inside `klippy:connect`, whatever the section order. **[run]** means seen in a run, **[code]** means read. Paths are under `klipper/klippy/` unless they start with `installer/`.

## What ran

The runs used the unmodified `klippy.py`, reactor, `mcu.py`, `serialhdl.py` and the shipped arm64 `c_helper.so`, with the real `cl_interface.so` and `upgrade_motor.so` from the Max 4 mirror. Only the far end of the serial ports is fake. `fakemcu.py` is two MCUs on ptys that speak Klipper's wire protocol, and one of them has the closed-loop bus and two modelled drivers. `closed_loop.py` stands in for the planned module and follows design.md's setup sequence. `driver.py` polls the API socket as Moonraker would.

The fake is not evidence about the real mainboard or drivers. Its reply delays (7 ms, 70 ms) are the measured ones from qidi-platform.md. The config is a cut-down stock one with no TMC, Box, lis2dw or macros, so other stock modules' connect handlers were not exercised.

## 1. Handler order

- **[run]** Both MCUs' `MCUConfigHelper._connect` run first, then `closed_loop`, in stock order (`order_a`) and with the `closed_loop` sections first and `cl_interface` and both MCUs last (`order_b`). `cl_send_cmd` was ready and both MCUs were configured in both.
- **[code]** The reason is that `klippy.py:125` adds the MCUs before it loads any other section, and `mcu.py:1073` registers their connect handler there. `cl_interface` has no connect handler. It looks its commands up in a config callback, which `mcu.py:1076` runs inside the MCU's own handler.
- The module must get the interface with `printer.load_object(config, "cl_interface")`, as the test module did. That is what makes the reversed order load.

## 2. What runs during the wait

- **[run]** Replies arrive, `cl:x` events are sent, and `cl_interface`'s 0.5 s timer runs. Events come on the main thread, in a reactor callback, not on the serial thread.
- **[run]** The API stays responsive (worst `info` reply about 50 ms) and reports `startup`. `gcode/script` with an ordinary command fails with "Printer is not ready". `objects/query` works and calls the module's `get_status`, so its status must be complete from `__init__`. `RESTART` and the emergency stop act at once.
- **[run]** Heater readings arrive. A 3 s extra wait (`wait3`) and all other cases sent no output command with a clock already past.
- **[code]** There is no MCU communication timeout before ready. `check_timeout` (`mcu.py:965`) is reached from `motion_queuing.stats`, and the stats timer starts at ready (`extras/statistics.py`).
- **[run]** With the mainboard lost mid-wait (`mute_mid`), setup gave up after 3.6 s, and Klipper then stayed in `startup` for the rest of the run. **[code]** The next handler is a stepper position query, which waits for an ack with no timeout (`serialhdl.py:290`). That is Klipper's behaviour for any handler, not something this change adds.

## 3. send_command

`send_command(addr, msg, expects_response=True, timeout=0.5)` returns `None` at once. All **[run]**.

- **`timeout` is ignored.** 2.0, 0.1 and `None` all released the bus after 0.5 s.
- **`expects_response=False`** sends and moves straight on to the next request.
- **No reply** drops the request after 0.5 s, silently. A caller can only learn it from its own deadline.
- **Matching is by address only.** Any frame from that driver ends the wait, including one with another function code, a bad checksum, or only 2 or 3 bytes. A frame from the other driver or an unknown address doesn't. The caller must check function, length and checksum.
- **A late reply** is still sent as an event. If the same driver has a newer request out, it ends that request's wait early.
- **Stuck sends add up.** One request holds others 0.5 s, and three dead ones held a fourth for 1.5 s. A caller's deadline must allow for `len(send_queue) + awaiting_response`. I found no way to hold the queue for good.
- **`RESET_MOTOR_POSITION_ERROR`** doesn't hold the bus. The two broadcasts `clear_upgrade` sends hold it 0.5 s each.
- **`send_command` still sends while a driver is marked upgrading**, so callers must check `is_any_upgrading()`.

**A 0- or 1-byte `cl_idx_rx` crashes Klipper.** `cl_interface` raises IndexError in a reactor callback, and Klipper shuts down with "Unhandled exception during run". A second one ends the process. An exception from any `cl:x` handler shuts Klipper down the same way. 2- and 3-byte frames make QIDI's `closed_loop.so` raise too, which the new module fixes by checking the length. Whether the real mainboard ever sends such a frame is unknown.

## 4. Exceptions and shutdown

| In the handler | Result [run] |
| --- | --- |
| Any exception escapes, command_error included | State `error`, "Internal error during connect". Klipper doesn't start |
| `invoke_shutdown` | Works. State `shutdown`, later connect handlers and ready are skipped |
| MCU shutdown or emergency stop mid-wait | Shutdown runs during the pause. The wait should end on `klippy:shutdown` |
| `RESTART` mid-wait | The new session starts normally if GreenletExit gets out |
| A bare `except:` around the wait, then `RESTART` | It swallows GreenletExit, runs on with the port closed and raises errors in the log |

Catch `Exception`, never `BaseException`. `finalize()` ends the paused handler with GreenletExit (`reactor.py:589`). A `finally` may reset fields but must not send. The `try` in the handler can't catch the short-frame crash above, which happens in another callback.

## 5. RESTART and FIRMWARE_RESTART

- **[run]** With requests in flight and queued, `RESTART` let them finish, because it dwells 0.5 s and sleeps 1 s before the new session. The new session's first request came about 2.7 s after the last old one. Nothing stale reached it at 70 ms reply times.
- **[run]** A reply made 4.2 s late did reach the new session and was ignored as unasked for. A stale reply with the same function code can't be told from the right one.
- **[run]** `FIRMWARE_RESTART` resets the mainboard, and a late reply was gone.
- **[run]** A mainboard left in upgrade mode answers nothing, so both drivers count as dead. `cl.send_set_upgrade_mode(0)` cleared it in the fake. **[code]** qidi-platform.md says `RESTART` doesn't leave that mode or 115200 baud and `FIRMWARE_RESTART` does.
- A `RESTART` sent through the API waits for the G-code mutex, so it can't cut a command short. An emergency stop or a service restart can.
- The status read already first in the sequence is the right opening request, since it changes nothing and can be retried. No separate drain is needed.

## 6. Holding SET_HOMING_STATE VALUE=1

- **[run]** Safe for motion. After `M400` the toolhead is in `NeedPrime`. A 0.6 s hold let print time fall 0.33 s behind, and the next `G4` or move started from now again. The first step of the next move was due 450 ms ahead, and no step was late.
- **[run]** Other G-code and an API `RESTART` wait for the mutex. An emergency stop doesn't. A dead driver failed the command after 1.8 s with its message.
- **[code]** `idle_timeout` doesn't fire while the mutex is held (`extras/idle_timeout.py:70`).

**It defeats the homing guard's arm check. [run]** With the real `homing_guard.py`, setup inside the held command made the guard report "armed" before Y's `0x55 1` and X's `0x56 1` had been sent (`guard_hold`, `guard_hold70`, `guard_hold_ver`). Setup's step 2 sends `0x55 2` and `0x56 2`, and their acknowledgements look the same as the arm's. The guard clears its record before running the script and takes any `0x55`/`0x56` acknowledgement after that (`installer/klipper/extras/homing_guard.py:516-535`). It also skips its `0xF2` check, because the version wasn't known when arming began. The toolhead could then move with the arm unconfirmed, which is what the guard exists to stop.

Running setup for both drivers before `guard.arm` fixed it (`guard_fix`). The guard then reported "armed" only after all three real acknowledgements.

## 7. How long ready is delayed

**[run]** Time inside the two handlers, with a 0.1 s margin on each 0.5 s timeout.

| Case | X | Y | Both |
| --- | --- | --- | --- |
| All replies 7 ms | 0.09 s | 0.09 s | 0.18 s |
| 70 ms, status and version 7 ms (QIDI's firmware) | 0.60 s | 0.61 s | 1.2 s |
| Every reply 70 ms | 0.73 s | 0.72 s | 1.45 s |
| X dead, Y fast | 1.80 s | 0.08 s | 1.9 s |
| X slow, Y dead | 0.60 s | 1.81 s | 2.4 s |
| Both dead | 1.81 s | 1.81 s | 3.6 s |
| Dump never matches, 3 tries, 70 ms | 1.5 s | 1.5 s | 3.0 s |
| **Every third request answered** | 12.2 s | 12.2 s | **24.3 s** |
| The same with a 2 s limit per driver | 2.0 s | 2.0 s | 4.0 s |

"Three unanswered in a row" is not a bound, because a reply resets the count. If the dump also never matched, the same driver could take about 27 s. A 2 s limit per driver leaves room for the slowest working case (1.5 s) and caps the delay at 4 s.

## The helper

This ran in the later cases from both connect and G-code.

```python
REPLY = .5      # cl_interface's reply timeout, whatever send_command is given
MARGIN = .1
class Exchange:
    def __init__(self, printer, cl, name, addr):
        self.printer, self.cl, self.addr = printer, cl, addr
        self.reactor = printer.get_reactor()
        self.lock = self.reactor.mutex()
        self.want = self.waiter = None
        printer.register_event_handler("cl:" + name, self._rx)
        printer.register_event_handler("klippy:shutdown", self._wake)
    def _rx(self, data):                # must never raise
        want = self.want
        if want is None or len(data) < 5 or data[0] != 0xfb \
                or data[1] != self.addr or data[2] != want[0] \
                or (want[1] and len(data) != want[1]) \
                or sum(data[:-1]) & 0xff != data[-1]:
            return
        self._wake(bytes(data))
    def _wake(self, reply=None):
        if self.want is not None:
            self.want = None
            self.waiter.complete(reply)
    def ask(self, body, length=5, deadline=None):   # the reply, or None
        frame = [0xfa, self.addr] + list(body)
        frame.append(sum(frame) & 0xff)
        with self.lock:
            now = self.reactor.monotonic()
            if self.printer.is_shutdown() or self.cl.is_any_upgrading() \
                    or (deadline is not None and now >= deadline):
                return None
            ahead = len(self.cl.send_queue) + bool(self.cl.awaiting_response)
            until = now + REPLY * (ahead + 1) + MARGIN
            if deadline is not None:
                until = min(until, deadline)
            self.waiter = self.reactor.completion()
            self.want = (body[0] or body[1], length)
            try:
                self.cl.send_command(self.addr, bytes(frame))
                return self.waiter.wait(until)
            finally:                    # also on GreenletExit, so don't send here
                self.want = None
```

The lock covers one request, not a whole setup. The poll and a held command can both start setup, so setup needs its own lock too.

## Still unknown

- Real reply times and lost replies in the first second after the MCU is configured, on a real mainboard, above all after a cold power-up.
- Whether the mainboard ever sends a `cl_idx_rx` shorter than 2 bytes, for instance from line noise as a driver reboots.
- Whether leaving upgrade mode at connect is safe with a driver in its loader.
- How long the other stock modules' connect handlers add. They run after the MCUs and don't change these results.
