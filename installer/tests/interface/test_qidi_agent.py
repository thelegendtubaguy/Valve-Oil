"""vo-qidi-agent does what QIDI's touchscreen app did besides drawing the screen (openspec/specs/qidi-app-duties): it is
the Moonraker agent QIDI's components call, under the app's name and QIDI's firmware version, it writes the print state
a power-loss resume reads as the app wrote it, it restarts Klipper after the errors the app resumed from and offers the
resume, and it saves box_count. These run the agent as systemd does against a fake Moonraker socket; the error list,
files, LAN discovery, and the camera keeper it also runs have their own modules."""
from __future__ import annotations

import json
import threading
import time

from installer.tests.interface.agent_printer import BY_ID, MANIFEST, SOC_FILES, SUBSCRIBED, AgentCase, manifest
from installer.tests.interface.harness import WAIT, RpcFailure, for_each_implementation

IDENTITY = {"client_name": "QD_MAX4", "version": "01.01.07.02", "type": "agent", "url": "local"}


def compact(value) -> bytes:
    return json.dumps(value, separators=(",", ":")).encode()


class Agent(AgentCase):
    time_scale = 0.05

    def test_it_connects_as_qidis_app_and_answers_its_methods(self) -> None:
        self.start()
        # QIDI's components find the agent by the app's own identity.
        self.assertEqual(self.moonraker.called("server.connection.identify"), [IDENTITY])
        [subscribed] = self.moonraker.called("printer.objects.subscribe")
        self.assertEqual(subscribed, {"objects": SUBSCRIBED})

        for method in ("qidiclient.files.list", "qidiclient.files.stats", "qidiclient.config.offical_filament_list"):
            with self.subTest(method=method):
                self.assertEqual(self.result(method), self.result("api." + method))
        self.assertEqual(self.result("get_all_error_list"), {"event": "GetAll", "results": []})

        # The error list has no api. alias, as in the app; an unknown method gets JSON-RPC's error, in its bytes.
        for method in ("api.get_all_error_list", "qidiclient.unknown"):
            answer, raw = self.request(method)
            self.assertEqual(raw, compact({"jsonrpc": "2.0", "id": answer["id"],
                                           "error": {"code": -32601, "message": f"Method not found: {method}"}}))

    def test_each_printer_is_named_as_qidis_app_names_it(self) -> None:
        for name in SOC_FILES:
            with self.subTest(name=name):
                self.printer.write(MANIFEST, manifest(name, version="01.01.02.02"))
                service = self.start()
                self.assertEqual(self.moonraker.called("server.connection.identify")[-1],
                                 {**IDENTITY, "client_name": name, "version": "01.01.02.02"})
                service.stop()

    def test_without_a_printer_name_in_qidis_manifest_it_exits_without_connecting(self) -> None:
        self.printer.write(MANIFEST, json.dumps({"SOC": {"file": "unnamed", "version": "1"}}))
        service = self.start(connected=False)
        self.assertEqual(service.process.wait(timeout=10), 1)
        self.assertEqual(self.moonraker.calls, [])

    def test_it_connects_again_after_moonraker_restarts(self) -> None:
        self.start()
        # Taken before the drop, which the agent can see as soon as the first socket is shut down.
        dropped = time.monotonic()
        self.moonraker.disconnect()
        self.moonraker.wait_for("server.connection.identify", 2)
        again = [at for at, method, _ in self.moonraker.calls if method == "server.connection.identify"][1]
        # It waits 2 s between tries.
        self.assertGreaterEqual(again - dropped, 2.0 * self.time_scale)
        self.moonraker.wait_for("printer.objects.subscribe", 2)
        self.assertEqual(self.result("get_all_error_list"), {"event": "GetAll", "results": []})


def printing(**fields) -> dict:
    """A status update during a print."""
    return {"print_stats": {"state": "printing", "info": {"current_layer": fields.pop("layer", 3)}}, **fields}


class PrintState(AgentCase):
    """The print_state rows of QIDI's config table, which QIDI's power-loss resume reads."""

    def records(self) -> list[list[tuple[str, str]]]:
        """The rows of each call."""
        return [[(item["key"], item["value"]) for item in params["items"] if item["section"] == "print_state"]
                for params in self.moonraker.called("server.database.config.update_batch")]

    def written(self) -> list[tuple[str, str]]:
        return [row for record in self.records() for row in record]

    def settled(self, update: dict) -> None:
        """Send a status update and wait until the agent has taken it, by a call that comes after it."""
        self.moonraker.status_update(update)
        self.result("get_all_error_list")

    def wait_written(self, count: int) -> list[tuple[str, str]]:
        self.moonraker.wait_until(lambda: len(self.written()) >= count, message=f"{count} rows written")
        return self.written()

    def test_the_print_state_is_written_as_qidis_app_writes_it(self) -> None:
        self.start()
        self.settled(printing(
            gcode_move={"extrude_factor": 1.0, "speed_2": 250.7, "speed_factor_2": 1 / 60,
                        "absolute_coordinates": True, "absolute_extrude": False,
                        "gcode_position": [10.0, 20.5, 0.6, 1234.5], "homing_position": [0.0, 0.0, -0.02, 0.0],
                        "base_position": [0.0, 0.0, 0.0, 0.0]},
            extruder={"target": 219.6}, heater_bed={"target": 60.0},
            **{"heater_generic chamber": {"target": 0.0}, "fan_generic cooling_fan": {"speed": 0.6}},
            virtual_sdcard={"file_position": 900, "plate_index": "1"},
            exclude_object={"excluded_objects": [], "objects": [{"name": "a", "center": [1.0, 2.0],
                                                                 "polygon": [[0.0, 0.0]]}]}))
        # Nothing until the file has moved more than 1024 bytes.
        self.assertEqual(self.written(), [])

        # Then each field that differs from the last record, in the app's order and string forms; fields at the app's
        # defaults (absolute positioning, a 0 chamber target, idle fans) aren't written.
        self.moonraker.status_update({"virtual_sdcard": {"file_position": 2000}})
        first = [
            ("extrude_factor", "1.000000"), ("speed", "250.000000"), ("speed_factor", "0.016667"),
            ("current_layer", "3"), ("absolute_extrude", "0"), ("base_position", "[0.0,0.0,0.0,0.0]"),
            ("gcode_position", "[10.0,20.5,0.6,1234.5]"), ("homing_position", "[0.0,0.0,-0.02,0.0]"),
            ("extruder_target", "220"), ("heater_bed_target", "60"), ("cooling_fan_speed", "0.600000"),
            ("file_position", "2000"), ("plate_index", "1"), ("exclude_objects", "[]"),
            ("all_objects", '[{"center":[1.0,2.0],"name":"a","polygon":[[0.0,0.0]]}]'),
        ]
        self.assertEqual(self.wait_written(len(first)), first)

        # Only what changed is written again, and only once the file moved another 1024 bytes.
        self.settled({"gcode_move": {"gcode_position": [11.0, 20.5, 0.6, 1300.0]},
                      "virtual_sdcard": {"file_position": 2500}})
        self.moonraker.status_update({"virtual_sdcard": {"file_position": 3100}})
        self.assertEqual(self.wait_written(len(first) + 2)[len(first):],
                         [("gcode_position", "[11.0,20.5,0.6,1300.0]"), ("file_position", "3100")])
        # One call for each record, which Moonraker saves whole or not at all.
        self.assertEqual([len(record) for record in self.records()], [len(first), 2])

    def test_a_print_records_the_fields_it_never_changes(self) -> None:
        # Moonraker sends only changes: flow, speed factor, plate, and no excluded objects come with the status read
        # before the print starts, and never again during it. QIDI's app records them, and a power-loss resume reads
        # the plate from them.
        self.status.update({
            "gcode_move": {"extrude_factor": 0.95, "speed_factor_2": 1 / 60},
            "virtual_sdcard": {"file_position": 0, "plate_index": 2},
            "exclude_object": {"excluded_objects": [], "objects": []}})
        self.start()
        self.moonraker.status_update(printing(virtual_sdcard={"file_position": 1500}))
        written = dict(self.wait_written(6))
        self.assertEqual((written["extrude_factor"], written["speed_factor"], written["plate_index"],
                          written["exclude_objects"], written["current_layer"], written["file_position"]),
                         ("0.950000", "0.016667", "2", "[]", "3", "1500"))

    def test_a_new_print_writes_its_record_from_the_start(self) -> None:
        self.start()
        self.moonraker.status_update(printing(gcode_move={"extrude_factor": 1.0}, virtual_sdcard={"file_position": 5000}))
        self.wait_written(3)
        self.settled({"print_stats": {"state": "complete"}})
        before = len(self.written())
        self.moonraker.status_update(printing(gcode_move={"extrude_factor": 1.0},
                                              virtual_sdcard={"file_position": 1500}))
        self.assertEqual(self.wait_written(before + 3)[before:],
                         [("extrude_factor", "1.000000"), ("current_layer", "3"), ("file_position", "1500")])


class PrintStateBacklog(AgentCase):
    """Rows asked for while Moonraker doesn't answer are written once each, with their newest values."""

    def methods(self) -> dict:
        self.asked, self.answering = threading.Event(), threading.Event()

        def update(params):
            self.asked.set()
            self.answering.wait(WAIT)
            return {"status": "success"}

        return {**super().methods(), "server.database.config.update_batch": update}

    def test_a_stalled_moonraker_gets_each_rows_newest_value_once(self) -> None:
        self.start()
        self.moonraker.status_update(printing(virtual_sdcard={"file_position": 2000}))
        # Moonraker holds the first record's answer while the print moves on twice.
        self.assertTrue(self.asked.wait(WAIT))
        self.moonraker.status_update({"virtual_sdcard": {"file_position": 3100}})
        self.moonraker.status_update({"print_stats": {"info": {"current_layer": 5}},
                                      "virtual_sdcard": {"file_position": 4200}})
        time.sleep(0.3)
        self.answering.set()
        calls = self.moonraker.wait_for("server.database.config.update_batch", 2)
        # The file position went from 2000 to 4200 while the first record waited; only 4200 is written.
        self.assertEqual([[(item["key"], item["value"]) for item in params["items"]] for params in calls],
                         [[("current_layer", "3"), ("file_position", "2000")],
                          [("file_position", "4200"), ("current_layer", "5")]])


class PrintStateRetry(AgentCase):
    """A record Moonraker didn't save, as while it restarts, is written again. Most of its rows never change again."""

    time_scale = 0.05

    def methods(self) -> dict:
        self.failures = 2

        def update(params):
            self.failures -= 1
            if self.failures == 1:
                raise RpcFailure(500, "database is locked")
            if self.failures == 0:
                # QIDI's own handler's answer to a write that failed.
                return {"status": "error", "message": "Failed to update config item: database is locked"}
            return {"status": "success"}

        return {**super().methods(), "server.database.config.update_batch": update}

    def test_a_record_that_failed_is_written_again(self) -> None:
        self.start()
        self.moonraker.status_update(printing(virtual_sdcard={"file_position": 2000, "plate_index": 2}))
        calls = self.moonraker.wait_for("server.database.config.update_batch", 3)
        time.sleep(0.3)
        record = [("current_layer", "3"), ("file_position", "2000"), ("plate_index", "2")]
        self.assertEqual([[(item["key"], item["value"]) for item in params["items"]] for params in calls], [record] * 3)
        self.assertEqual(len(self.moonraker.called("server.database.config.update_batch")), 3)


class PrintStateWithoutBatches(AgentCase):
    """A Moonraker without the batch call still gets every row."""

    def methods(self) -> dict:
        methods = {**super().methods(), "server.database.config.update": {"status": "success"}}
        del methods["server.database.config.update_batch"]
        return methods

    def test_the_rows_are_written_one_at_a_time(self) -> None:
        self.start()
        self.moonraker.status_update(printing(virtual_sdcard={"file_position": 2000}))
        self.moonraker.wait_for("server.database.config.update", 2)
        self.moonraker.status_update({"virtual_sdcard": {"file_position": 3100}})
        rows = self.moonraker.wait_for("server.database.config.update", 3)
        self.assertEqual([(params["section"], params["key"], params["value"]) for params in rows],
                         [("print_state", "current_layer", "3"), ("print_state", "file_position", "2000"),
                          ("print_state", "file_position", "3100")])
        # It is asked for a batch once.
        self.assertEqual(len(self.moonraker.called("server.database.config.update_batch")), 1)


COPY = "/home/qidi/printer_data/.cache/part.gcode"
# The record of a print the power cut off at layer 53, as the agent and QIDI's app write it.
EARLIER = {"current_layer": "53", "file_position": "900000", "gcode_position": "[10.0,20.0,10.6,5.0]",
           "extruder_target": "250", "chamber_target": "60", "plate_index": "2",
           "vo_toolhead_position": "[10.0,20.0,10.6,5.0]", "vo_skew_factors": "[0.001,0.0,0.0]"}


class PrintRecord(AgentCase):
    """Which print's record a power cut would find. QIDI's Moonraker keeps the record of a print that failed or that the
    power cut off, and its resume prints the file of the newest start from it. Klipper deletes it as a print starts
    (installer/tests/klipper/test_print_record.py), and the agent again before it writes the new print's."""

    time_scale = 0.05

    def setUp(self) -> None:
        super().setUp()
        self.saved = dict(EARLIER)
        self.failing: set[str] = set()

    def methods(self) -> dict:
        def answer(name, change):
            if name in self.failing:
                return {"status": "error", "message": f"Failed to {name} config item: database is locked"}
            change()
            return {"status": "success"}

        def update(params):
            return answer("update", lambda: self.saved.update({item["key"]: item["value"] for item in params["items"]}))

        def delete(params):
            self.assertEqual(params, {"section": "print_state"})
            return answer("delete", self.saved.clear)

        return {**super().methods(), "server.database.config.update_batch": update,
                "server.database.config.delete": delete}

    def again(self) -> None:
        self.doCleanups()
        self.setUp()

    def settled(self, update: dict) -> None:
        self.moonraker.status_update(update)
        self.result("get_all_error_list")

    def begin(self, filename: str = "next.gcode", *, state: str = "standby", position: int = 0, **status) -> None:
        """The agent runs, and then a print starts."""
        self.status.update({
            "print_stats": {"state": state, "filename": "", "info": {"current_layer": None}},
            "extruder": {"target": 0.0}, "heater_generic chamber": {"target": 0.0},
            "toolhead": {"position": [0.0, 0.0, 0.0, 0.0], "homed_axes": ""},
            "gcode_move": {"gcode_position": [0.0, 0.0, 0.0, 0.0]}, "vo_skew": {"print_factors": []},
            "virtual_sdcard": {"file_position": 0, "plate_index": "1"}, **status})
        self.start()
        self.printing(filename, position)

    def printing(self, filename: str, position: int) -> None:
        self.settled({"print_stats": {"state": "printing", "filename": filename},
                      "virtual_sdcard": {"file_position": position}})

    def wait_saved(self, **rows: str) -> None:
        self.moonraker.wait_until(lambda: rows.items() <= self.saved.items(), message=f"{rows} in {self.saved}")

    def assert_new_record(self) -> None:
        """The next record is the new print's alone."""
        self.settled({"extruder": {"target": 210.0}, "virtual_sdcard": {"file_position": 2000}})
        self.wait_saved(file_position="2000", extruder_target="210")
        for key in ("current_layer", "chamber_target", "vo_skew_factors"):
            self.assertNotIn(key, self.saved)

    def test_a_new_print_ends_the_last_ones_record_however_it_ended(self) -> None:
        for state in ("standby", "error", "cancelled", "complete"):
            with self.subTest(state):
                self.again()
                self.begin(state=state)
                self.moonraker.wait_until(lambda: not self.saved, message="the record deleted")
                self.assert_new_record()

    def test_a_3mf_ends_it_too(self) -> None:
        self.status["print_stats"] = {"state": "standby", "filename": ""}
        self.start()
        self.settled({"print_stats": {"state": "extracting"}})
        self.settled({"toolhead": {"position": [0.0, 0.0, 0.0, 0.0], "homed_axes": ""}})
        self.assertEqual(self.saved, EARLIER)
        self.printing("next.gcode.3mf", 0)
        self.moonraker.wait_until(lambda: not self.saved, message="the record deleted")
        self.assert_new_record()

    def test_the_offer_stays_until_another_print_starts(self) -> None:
        for update in ({"print_stats": {"state": "error"}}, {"print_stats": {"state": "standby"}},
                       {"heater_bed": {"target": 60.0}, "toolhead": {"position": [5.0, 5.0, 5.0, 0.0]}}):
            with self.subTest(update=update):
                self.again()
                self.start()
                self.settled(update)
                time.sleep(0.2)
                self.assertEqual(self.saved, EARLIER)

    def test_an_agent_that_starts_during_a_print_keeps_its_record(self) -> None:
        self.status["print_stats"] = {"state": "printing", "filename": "part.gcode", "info": {"current_layer": 54}}
        self.status["virtual_sdcard"] = {"file_position": 910000}
        self.start()
        self.wait_saved(file_position="910000", current_layer="54")
        self.assertEqual(self.moonraker.called("server.database.config.delete"), [])

    def test_nothing_is_written_beside_a_record_that_cant_be_deleted(self) -> None:
        self.failing = {"delete"}
        self.begin()
        self.settled({"extruder": {"target": 210.0}, "virtual_sdcard": {"file_position": 2000}})
        self.moonraker.wait_for("server.database.config.delete", 3)
        self.assertEqual(self.saved, EARLIER)
        self.assertEqual(self.moonraker.called("server.database.config.update_batch"), [])
        self.failing.clear()
        self.wait_saved(file_position="2000", extruder_target="210")
        self.assertNotIn("current_layer", self.saved)

    def test_a_record_that_cant_be_written_leaves_none_of_the_last_one(self) -> None:
        self.failing = {"update"}
        self.begin()
        self.settled({"extruder": {"target": 210.0}, "virtual_sdcard": {"file_position": 2000}})
        self.moonraker.wait_for("server.database.config.update_batch", 2)
        self.assertEqual(self.saved, {})
        self.failing.clear()
        self.wait_saved(file_position="2000", extruder_target="210", plate_index="1")

    def test_a_print_that_starts_while_moonraker_is_away_is_told_from_the_last(self) -> None:
        # Klipper went on without Moonraker: the first print failed or was cancelled, and another one runs by the time
        # the agent is connected again, so both states it sees are "printing".
        for name, filename, position in (("another file", "next.gcode", 5000), ("the same file", "part.gcode", 1500)):
            with self.subTest(name):
                self.again()
                self.begin("part.gcode")
                self.settled({"heater_generic chamber": {"target": 60.0}, "virtual_sdcard": {"file_position": 3000}})
                self.wait_saved(file_position="3000", chamber_target="60")
                self.status.update({
                    "print_stats": {"state": "printing", "filename": filename, "info": {"current_layer": None}},
                    "virtual_sdcard": {"file_position": position, "plate_index": "1"},
                    "extruder": {"target": 210.0}, "heater_bed": {"target": 55.0}})
                self.moonraker.disconnect()
                self.wait_saved(file_position=str(position), extruder_target="210", heater_bed_target="55")
                self.assertNotIn("chamber_target", self.saved)

    def test_a_reconnect_during_a_print_keeps_its_record(self) -> None:
        self.begin("part.gcode")
        self.settled({"heater_generic chamber": {"target": 60.0}, "virtual_sdcard": {"file_position": 3000}})
        self.wait_saved(file_position="3000", chamber_target="60")
        self.status.update({"print_stats": {"state": "printing", "filename": "part.gcode"},
                            "heater_generic chamber": {"target": 60.0}, "virtual_sdcard": {"file_position": 5000}})
        self.moonraker.disconnect()
        self.wait_saved(file_position="5000", chamber_target="60")
        self.assertEqual(len(self.moonraker.called("server.database.config.delete")), 1)

    def test_a_resumed_print_keeps_its_record_until_it_is_past_it(self) -> None:
        # QIDI's resume starts 4096 bytes before the record, and Klipper reads as printing at Z 0 with cold heaters
        # until the restore has heated and homed.
        self.begin(COPY, position=900000 - 4096)
        self.settled({"extruder": {"target": 250.0}, "heater_generic chamber": {"target": 60.0}})
        # Valve Oil's resume starts at the first layer when that is later.
        self.settled({"virtual_sdcard": {"file_position": 899000}})
        self.assertEqual(self.saved, EARLIER)
        # The restore says where the toolhead is and lifts it. A second power cut would leave it up there.
        self.settled({"toolhead": {"position": [10.0, 20.0, 10.6, 5.0], "homed_axes": "xyz"}})
        self.settled({"toolhead": {"position": [10.0, 20.0, 15.6, 5.0]}})
        self.wait_saved(vo_toolhead_position="[10.0,20.0,15.6,5.0]")
        self.settled({"toolhead": {"position": [10.0, 20.0, 10.6, 5.0]}})
        self.wait_saved(vo_toolhead_position="[10.0,20.0,10.6,5.0]")
        self.settled({"gcode_move": {"gcode_position": [11.0, 21.0, 10.6, 6.0]},
                      "virtual_sdcard": {"file_position": 900500}})
        self.assertEqual(self.saved, EARLIER)
        # Past it, one call replaces it, and the layer stays, since Klipper gives a resumed print none. What the print
        # no longer has, a chamber target and a skew correction here, goes too.
        self.settled({"heater_generic chamber": {"target": 0.0}})
        before = len(self.moonraker.called("server.database.config.update_batch"))
        self.settled({"virtual_sdcard": {"file_position": 902000}})
        self.wait_saved(file_position="902000", gcode_position="[11.0,21.0,10.6,6.0]", current_layer="53",
                        extruder_target="250", chamber_target="0", vo_skew_factors="[]")
        self.assertEqual(len(self.moonraker.called("server.database.config.update_batch")), before + 1)
        self.assertEqual(self.moonraker.called("server.database.config.delete"), [])
        # From there it is recorded as any print is.
        self.settled({"virtual_sdcard": {"file_position": 903100}})
        self.wait_saved(file_position="903100")

    def test_a_resumed_print_paused_before_its_record_keeps_it(self) -> None:
        self.begin(COPY, position=900000 - 4096)
        self.settled({"print_stats": {"state": "paused"}})
        self.settled({"toolhead": {"position": [135.0, 403.0, 20.6, 5.0], "homed_axes": "xyz"}})
        self.wait_saved(vo_toolhead_position="[135.0,403.0,20.6,5.0]")
        self.settled({"print_stats": {"state": "printing"}})
        self.settled({"virtual_sdcard": {"file_position": 899900}})
        self.assertEqual(self.saved, {**EARLIER, "vo_toolhead_position": "[135.0,403.0,20.6,5.0]"})


RESUME = "printer.print.power_off_print"
MARK = "server.history.update.one_job_id"
RESUME_ERRORS = ("Lost communication with MCU 'mcu'", "Heater extruder not heating at expected rate",
                 "MCU 'mcu' shutdown: Move queue overflow")


class ErrorResume(AgentCase):
    """After the Klipper errors QIDI's app resumed a print from, Klipper is restarted and both screens offer the resume.
    The app resumed the print by itself 40 s after Klipper was ready. A print here never moves until the operator says
    so (the user's decision on issue #669)."""

    time_scale = 0.02

    def stopped(self, *updates: dict, layer: int | None = 12, message: str = RESUME_ERRORS[0], state: str = "printing",
                after_restart: str = "ready", stops: bool = True, restarts: int = 0) -> list[str]:
        """Klipper stops with `message` during a print at `layer`, `state` (printing or paused), and Moonraker sends
        `updates`, or only the stop. After FIRMWARE_RESTART it starts up and ends as `after_restart` has it: ready,
        stopped by a board that kept its configuration ("failed reset"), or stopped by another error. A second
        FIRMWARE_RESTART brings it up ready. Waits for `restarts`, then well past the app's 40 s, and returns what the
        agent did."""
        self.status["print_stats"] = {"filename": "part.gcode", **self.status["print_stats"], "state": state,
                                      "info": {"current_layer": layer}}
        starting = {"count": 0}

        def server_info(params):
            restarts = self.gcode().count("FIRMWARE_RESTART")
            if not restarts:
                return {"klippy_state": self.klippy_state}
            starting["count"] += 1
            if starting["count"] == 1:
                return {"klippy_state": "startup"}
            return {"klippy_state": "ready" if restarts > 1 or after_restart == "ready" else "error"}

        def printer_info(params):
            text = {"failed reset": "Failed automated reset of MCU 'mcu_box1'", "error": "ADC out of range"}
            return {"state": "error", "state_message": text.get(after_restart, "")}

        self.server_info = server_info
        self.printer_info = printer_info
        self.start()
        if stops:
            self.klippy_state = "shutdown"
        for update in updates or (self.stop(message),):
            self.moonraker.status_update(update)
        if restarts:
            self.moonraker.wait_for("printer.gcode.script", restarts)
        time.sleep(50 * self.time_scale)
        return [params["script"] if method == "printer.gcode.script" else method
                for _, method, params in self.moonraker.calls if method in ("printer.gcode.script", RESUME, MARK)]

    @staticmethod
    def stop(message: str = RESUME_ERRORS[0], state: str | None = None) -> dict:
        """Klipper's stop, with the print's state in the same update when given."""
        return {"webhooks": {"state": "shutdown", "state_message": message},
                **({"print_stats": {"state": state}} if state else {})}

    def again(self, job: str = "klippy_shutdown") -> None:
        """A new printer for a subtest, whose newest job ended as `job`."""
        self.doCleanups()
        self.setUp()
        self.jobs = [{"job_id": "00002A", "status": job}, {"job_id": "000029", "status": "completed"}]

    def assert_offered(self, *updates: dict, restarts: int = 1, **stop) -> None:
        # Marked before the restart, since both screens read the history when Klipper is ready again.
        self.assertEqual(self.stopped(*updates, restarts=restarts, **stop), [MARK] + ["FIRMWARE_RESTART"] * restarts)
        self.assertEqual(self.moonraker.called(MARK),
                         [{"job_id": "00002A", "update_fields": "status", "update_value": "interrupted"}])

    def test_each_error_restarts_klipper_and_offers_the_print(self) -> None:
        # Klipper ends the print as paused, or as failed when the stop came inside a macro, in the stop's update or the
        # one after it. A pause just before the stop comes the other way round. 2026-12-11: a Box dropped off USB as
        # filament went into it during a runout pause, and the resume started the printer with the operator at it.
        paused, failed, printing_again = ({"print_stats": {"state": state}} for state in ("paused", "error", "printing"))
        for message in RESUME_ERRORS:
            for name, state, updates in (
                    ("printing", "printing", [self.stop(message)]),
                    ("paused", "paused", [self.stop(message)]),
                    ("one update, paused", "printing", [self.stop(message, "paused")]),
                    ("one update, failed", "printing", [self.stop(message, "error")]),
                    ("stop, then paused", "printing", [self.stop(message), paused]),
                    ("stop, then failed", "printing", [self.stop(message), failed]),
                    ("paused, then stop", "printing", [paused, self.stop(message)]),
                    ("resumed, then stop", "paused", [printing_again, self.stop(message)])):
                with self.subTest(name, message=message):
                    self.again("error" if "failed" in name else "klippy_shutdown")
                    self.assert_offered(*updates, state=state)

    def test_a_board_that_kept_its_configuration_gets_one_more_firmware_restart(self) -> None:
        for state in ("printing", "paused"):
            with self.subTest(state):
                self.again()
                self.assert_offered(state=state, after_restart="failed reset", restarts=2)

    def test_klipper_stopped_by_another_error_after_the_restart_is_left_alone(self) -> None:
        self.again()
        self.assert_offered(after_restart="error")

    def test_the_first_layer_and_other_errors_are_left_alone(self) -> None:
        for stop in ({"layer": 1}, {"message": "ADC out of range"}):
            with self.subTest(**stop):
                self.again()
                self.assertEqual(self.stopped(**stop), [])

    def test_a_print_the_beds_heating_error_stopped_is_not_resumed(self) -> None:
        # What Klipper reports first when the mainboard drops off USB (issue #669).
        self.again()
        self.assertEqual(self.stopped(message="Heater heater_bed not heating at expected rate"), [])
        self.moonraker.status_update(self.stop())
        time.sleep(50 * self.time_scale)
        self.assertEqual(self.moonraker.called(RESUME), [])

    def test_a_print_that_failed_before_the_stop_is_left_alone(self) -> None:
        self.again("error")
        self.assertEqual(self.stopped({"print_stats": {"state": "error"}}, self.stop()), [])

    def test_a_newest_job_klipper_did_not_stop_is_left_as_it_is(self) -> None:
        self.again("cancelled")
        self.assertEqual(self.stopped(state="paused", restarts=1), ["FIRMWARE_RESTART"])

    def test_an_earlier_prints_layer_does_not_count_for_the_next(self) -> None:
        # Klipper gives no layer until a print's G-code sets the total, and QIDI's Moonraker keeps the record of a print
        # that ended with an error.
        self.again()
        self.config["print_state.current_layer"] = "12"
        self.assertEqual(self.stopped(
            {"print_stats": {"state": "complete"}},
            {"print_stats": {"state": "standby", "info": {"current_layer": None}}},
            {"print_stats": {"state": "printing", "filename": "next.gcode"}}, self.stop()), [])

    def test_a_print_resumed_after_a_power_cut_is_offered_again(self) -> None:
        # It reports no layer, as the resume skips the start G-code. The record keeps the layer of the power cut.
        self.again()
        self.config["print_state.current_layer"] = "53"
        self.status["print_stats"] = {"filename": "/home/qidi/printer_data/.cache/part.gcode"}
        self.assert_offered(layer=None)

    def test_klipper_that_does_not_stop_is_left_running(self) -> None:
        # The app waits up to 60 s for Klipper to stop; FIRMWARE_RESTART would end a print that still runs.
        self.again()
        self.assertEqual(self.stopped(stops=False), [])
        time.sleep(11 * self.time_scale + 1.5)
        self.assertGreaterEqual(len(self.moonraker.called("server.info")), 60)
        self.assertEqual(self.gcode(), [])


class BoxCount(AgentCase):
    def boxes(self, count: int) -> None:
        folder = self.printer.path(BY_ID)
        for path in folder.iterdir():
            path.unlink()
        names = ["usb-Klipper_QIDI_BOX_V2_4B8E2C1A-if00", "usb-Klipper_02.03.00.11_3F2A-if00",
                 "usb-Klipper_QIDI_BOX_V1_77AB-if00"]
        for name in names[:count]:
            (folder / name).write_text("")
        (folder / "usb-Klipper_rp2040_E6625C05E7-if00").write_text("")

    def test_box_count_is_saved_from_the_usb_boxes_when_it_differs(self) -> None:
        self.boxes(2)
        self.status["save_variables"] = {"variables": {"box_count": 1}}
        self.start()
        self.moonraker.wait_for("printer.gcode.script")
        self.assertEqual(self.gcode(), ["SAVE_VARIABLE VARIABLE=box_count VALUE=2"])

    def test_box_count_is_saved_again_each_time_klipper_is_ready(self) -> None:
        self.boxes(2)
        self.status["save_variables"] = {"variables": {"box_count": 2}}
        self.start()
        self.result("get_all_error_list")
        self.assertEqual(self.gcode(), [])
        self.boxes(1)
        self.moonraker.notify("notify_klippy_ready")
        self.moonraker.wait_for("printer.gcode.script")
        self.assertEqual(self.gcode(), ["SAVE_VARIABLE VARIABLE=box_count VALUE=1"])

    def test_a_saved_count_is_not_saved_again_once_klipper_is_ready(self) -> None:
        # At boot the agent connects before Klipper is ready, and has no saved count until its status comes.
        self.boxes(2)
        self.klippy_state, self.status = "startup", {}
        self.start()
        answer = self.subscribe
        self.status = {"save_variables": {"variables": {"box_count": 2}}}

        def slowly(params):
            time.sleep(0.3)
            return answer(params)

        self.moonraker.methods["printer.objects.subscribe"] = slowly
        self.klippy_state = "ready"
        self.moonraker.notify("notify_klippy_ready")
        self.moonraker.wait_for("printer.objects.subscribe", 2)
        time.sleep(0.8)
        self.assertEqual(self.gcode(), [])

    def test_nothing_is_saved_while_klipper_is_not_ready(self) -> None:
        self.boxes(1)
        self.klippy_state = "startup"
        self.start()
        self.moonraker.wait_for("server.info")
        self.result("get_all_error_list")
        self.assertEqual(self.gcode(), [])


for_each_implementation("qidi-agent", globals(), Agent)
for_each_implementation("qidi-agent", globals(), PrintState)
for_each_implementation("qidi-agent", globals(), PrintStateBacklog)
for_each_implementation("qidi-agent", globals(), PrintStateRetry)
for_each_implementation("qidi-agent", globals(), PrintStateWithoutBatches)
for_each_implementation("qidi-agent", globals(), PrintRecord)
for_each_implementation("qidi-agent", globals(), ErrorResume)
for_each_implementation("qidi-agent", globals(), BoxCount)
