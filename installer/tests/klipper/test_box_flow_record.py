"""How Klipper hands finished QIDI Box flow records to vo-services (vo_box_flow_record), and which length a slot uses
(vo_box_motion's MotionSettings). What a flow's record holds is tested in installer/tests/gcode_flow."""
from __future__ import annotations

import json
import types
import unittest

from installer.tests.klipper.test_box_motion import MODULE
from installer.tests.klipper_fakes import load_extra

RECORD = load_extra("box_flow_record")
PUSH, PULL = MODULE.PUSH, MODULE.PULL


class Client:
    def __init__(self):
        self.sent, self.closed = [], False

    def is_closed(self):
        return self.closed

    def send(self, message):
        # Klipper's own encoder shuts the printer down for a message it can't encode.
        self.sent.append(json.loads(json.dumps(message, allow_nan=False)))


class Request:
    def __init__(self, client=None, **params):
        self.client, self.params, self.response = client, params, None

    def get_dict(self, name, default):
        return self.params.get(name, default)

    def get_str(self, name):
        return self.params[name]

    def get_client_connection(self):
        return self.client

    def send(self, response):
        self.response = response


class Webhooks:
    def __init__(self):
        self.endpoints = {}

    def register_endpoint(self, path, handler):
        self.endpoints[path] = handler


def recorder():
    webhooks = Webhooks()
    printer = types.SimpleNamespace(
        lookup_object=lambda name, default=None: {"webhooks": webhooks}.get(name, default),
        register_event_handler=lambda event, handler: None)
    box = types.SimpleNamespace(printer=printer, reactor=types.SimpleNamespace(monotonic=lambda: 10.),
                                motion=types.SimpleNamespace(hardware=types.SimpleNamespace(on=lambda sensor, handler: None)))
    return RECORD.Recorder(box), webhooks.endpoints


def finish(made, count=1):
    names = []
    for _ in range(count):
        record = RECORD.Record(5., "load")
        names.append(record.data["id"])
        made._finish(record, "done", 10.)
    return names


class HandOverTests(unittest.TestCase):
    """The service can be stopped, restarted, or slower than a print's filament changes, and a record it hasn't
    stored may not be lost or keep growing in Klipper's memory."""

    def follow(self, endpoints):
        client = Client()
        request = Request(client, response_template={"method": "flow"})
        endpoints["vo_box_flows/follow"](request)
        return client, request.response

    def ids(self, client):
        return [message["params"]["id"] for message in client.sent]

    def test_a_service_that_connects_late_gets_what_waited_and_then_each_new_one(self):
        made, endpoints = recorder()
        waited = finish(made, 3)
        client, response = self.follow(endpoints)
        self.assertEqual((self.ids(client), response), (waited, {"waiting": 3}))
        self.assertEqual(client.sent[0]["method"], "flow")
        self.assertEqual(json.loads(client.sent[0]["params"]["record"])["id"], waited[0])
        new = finish(made)
        self.assertEqual(self.ids(client), waited + new)

    def test_only_stored_records_go(self):
        made, endpoints = recorder()
        first, second = finish(made, 2)
        for number in (first, first, "unknown"):
            endpoints["vo_box_flows/stored"](Request(id=number))
        client, _response = self.follow(endpoints)
        self.assertEqual(self.ids(client), [second])

    def test_a_lost_connection_gets_the_unanswered_ones_again(self):
        made, endpoints = recorder()
        client, _response = self.follow(endpoints)
        first, = finish(made)
        client.closed = True
        second, = finish(made)
        self.assertEqual(self.ids(client), [first])
        client, _response = self.follow(endpoints)
        self.assertEqual(self.ids(client), [first, second])

    def test_the_newest_fifty_wait(self):
        made, endpoints = recorder()
        names = finish(made, 60)
        client, _response = self.follow(endpoints)
        self.assertEqual(self.ids(client), names[-50:])

    def test_a_record_that_cant_be_encoded_is_dropped_before_the_socket(self):
        made, endpoints = recorder()
        client, _response = self.follow(endpoints)
        made.current = record = RECORD.Record(5., "load")
        record.data["marks"].append({"mm": float("nan")})
        with self.assertLogs(level="ERROR"):
            made.end("done")
        self.assertEqual((client.sent, made.current, len(made.waiting)), ([], None, 0))

    def test_a_slots_color_is_read_as_the_printer_saves_it(self):
        for saved, color in ((["2F6BFF"], "#2F6BFF"), (["2e3a8c", "FFFFFF"], "#2E3A8C"), ("#FF0000", "#FF0000"),
                             (1, None), ([], None), ([3], None), ("blue", None), (None, None)):
            with self.subTest(saved=saved):
                self.assertEqual(RECORD._color(saved), color)

    def test_a_record_stops_growing(self):
        record = RECORD.Record(5., "load")
        for number in range(1000):
            record.add("sensors", {"t": number})
        self.assertEqual(len(record.data["sensors"]), RECORD.MOST)


class LengthOrderTests(unittest.TestCase):
    """The operator's value for the slot, for all slots, the slot's measurement, its Box's, the default."""

    def setUp(self):
        self.settings = MODULE.MotionSettings(720, 250)

    def used(self, variables, slot, key="fast_length"):
        return self.settings.resolve(variables, slot)[0][key]

    def test_each_step_of_the_order(self):
        own = {"slot0": [1001, 1016, 1008]}
        cases = (
            ({}, 0, 720),
            ({"vo_box_measured": {PUSH: {"slot0": [1001, 1016]}}}, 0, 720),
            ({"vo_box_measured": {PUSH: own}}, 0, 976),
            # Another slot of the Box, and one of another Box, whose tube is its own.
            ({"vo_box_measured": {PUSH: own}}, 3, 976),
            ({"vo_box_measured": {PUSH: own}}, 4, 720),
            ({"vo_box_measured": {PUSH: dict(own, slot3=[900])}}, 3, 875),
            ({"vo_box_measured": {PUSH: dict(own, slot3=[900, 901, 902])}}, 0, 976),
            ({"vo_box_measured": {PUSH: own}, "vo_box_load_fast_length": 800}, 0, 800),
            ({"vo_box_measured": {PUSH: own}, "vo_box_load_fast_length": 800, "vo_box_load_fast_length_slot0": 700},
             0, 700),
            ({"vo_box_measured": {PUSH: own}, "vo_box_load_fast_length": None}, 0, 976),
            ({"vo_box_measured": {PUSH: own}, "vo_box_load_fast_length": 5}, 0, 976),
            ({"vo_box_measured": {PUSH: {"slot0": [110, 110, 110]}}}, 0, 100),
        )
        for variables, slot, expected in cases:
            with self.subTest(variables=variables, slot=slot):
                self.assertEqual(self.used(variables, slot), expected)

    def test_a_measurement_that_cant_be_read_uses_the_default(self):
        for saved in ("text", 5, [1], {PUSH: 7}, {PUSH: {"slot0": 9}}, {PUSH: {"slot0": ["a", None, -4, 1.5, True]}}):
            with self.subTest(saved=saved):
                variables = {"vo_box_measured": saved}
                self.assertEqual(self.used(variables, 0), 720)
                self.assertEqual(self.settings.with_distance(variables, PUSH, 0, 1000.4)[PUSH]["slot0"], [1000])

    def test_an_invalid_length_is_one_problem_however_the_measured_one_moves(self):
        said = set()
        for shortest in (1001, 990, 1010):
            variables = {"vo_box_load_fast_length": 5, "vo_box_measured": {PUSH: {"slot0": [shortest] * 3}}}
            said.update(self.settings.resolve(variables, 0)[1])
        self.assertEqual(len(said), 1)
        self.assertTrue(said.pop().endswith("; using the measured length"))
        # Two loads aren't enough to use yet.
        variables = {"vo_box_load_fast_length": 5, "vo_box_measured": {PUSH: {"slot0": [1001, 1001]}}}
        self.assertTrue(self.settings.resolve(variables, 0)[1][0].endswith("; using 720"))

    def test_the_last_ten_are_kept_and_nothing_outside_the_settings_range(self):
        variables = {}
        for distance in range(1000, 1015):
            variables["vo_box_measured"] = self.settings.with_distance(variables, PUSH, 1, distance)
        self.assertEqual(variables["vo_box_measured"], {PUSH: {"slot1": list(range(1005, 1015))}})
        for distance in (3., 99.4, 2001., -5.):
            self.assertIsNone(self.settings.with_distance(variables, PUSH, 1, distance))

    def test_a_run_to_the_hub_changes_no_length(self):
        variables = {"vo_box_measured": self.settings.with_distance({}, "run", 0, 1114.6)}
        self.assertEqual(variables["vo_box_measured"], {"run": {"slot0": [1115]}})
        self.assertEqual(self.settings.resolve(variables, 0), self.settings.resolve({}, 0))
        self.assertEqual(self.settings.measured(variables, 0), {})
        self.assertEqual([self.settings.behind_hub(variables, slot) for slot in (0, 3, 4)], [1115, 915, None])

    def test_the_pull_rises_over_the_default_up_to_its_cap(self):
        for pulls, expected in (([30, 41], 55), ([30, 90, 40], 90), ([260], 120)):
            with self.subTest(pulls=pulls):
                self.assertEqual(self.used({"vo_box_measured": {PULL: {"slot0": pulls}}}, 0,
                                           "unload_extruder_length"), expected)
        # Another slot's filament says nothing about this one's.
        self.assertEqual(self.used({"vo_box_measured": {PULL: {"slot1": [90]}}}, 0, "unload_extruder_length"), 55)


if __name__ == "__main__":
    unittest.main()
