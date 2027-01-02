"""QIDI Boxes with their tag readers on a simulated clock, for QIDI's box_rfid.so and Valve Oil's box_rfid.py alike, and
what a comparison of the two runs.

Klipper's own code runs, as in box_sensor.py: its reactor, its query and SPI commands, and the message encoding. The
readers, the tags, and each Box's link are box_reader.py's. A slot is what QIDI's box_stepper hands the reader's
start_rfid_read: its name and its label, and for QIDI's module the reactor and box_extras.save_variable, which are all it
takes from a slot. The flow tests run both modules under the real box_stepper."""
from __future__ import annotations

import ast
import itertools
import types

from installer.tests.klipper import box_sensor
from installer.tests.klipper.box_reader import Board, Link, Reader, Tag


class Printer:
    """Klipper with BOXES Boxes, each with two readers, card_reader_1 on. READER_MODULE is QIDI's box_rfid.so or Valve
    Oil's. FFI is box_reader.SerialFfi for Valve Oil's. Slot 0 is 1A, and slots 0 and 1 share reader 0."""

    command_error = config_error = error = box_sensor.CommandError

    def __init__(self, reader_module, *, boxes=1, valve_oil=False, ffi=None):
        self.reactor = box_sensor.Reactor(self._pass)
        self.handlers, self.objects = {}, {"gcode": self, "pins": self, "save_variables": self}
        self.objects["configfile"] = types.SimpleNamespace(deprecate_mcu_code=lambda *args: None)
        self.console, self.crashes, self.shutdown, self.saved = [], [], None, []
        self.links, self.boards, self.readers, self.modules = [], {}, [], []
        self.on_pass = []
        for number in range(boxes):
            link = Link(self.reactor, valve_oil)
            if ffi is not None:
                ffi.attach(link)
            self.links.append(link)
            self.boards["mcu_box%d" % (number + 1)] = Board(self, "mcu_box%d" % (number + 1), link)
            for pin in ("PB12", "PA4"):
                reader = Reader(None, valve_oil)
                name = "card_reader_%d" % (len(self.readers) + 1)
                config = box_sensor.Config(self, "box_rfid " + name, {"cs_pin": "mcu_box%d:%s" % (number + 1, pin)})
                module = reader_module.load_config_prefix(config)
                self.objects["box_rfid " + name] = module
                self.options = config.read
                self.readers.append(reader)
                self.modules.append(module)
        self.extras = types.SimpleNamespace(save_variable=lambda name, value: self.saved.append([name, value]))
        self.slots = [types.SimpleNamespace(
            stepper_name="slot%d" % slot, stepper_label="%d%s" % (slot // 4 + 1, "ABCD"[slot % 4]), reactor=self.reactor,
            box_extras=self.extras) for slot in range(4 * boxes)]
        for event in ("klippy:mcu_identify", "test:configure", "klippy:connect", "klippy:ready"):
            self.reactor.register_callback(lambda now, event=event: self.send_event(event))
        self.run(.1)
        readers = iter(self.readers)
        for link, board in zip(self.links, self.boards.values()):
            for command in board.configured:
                if command.startswith("config_fm17550 "):
                    link.readers[int(command.split("oid=")[1].split()[0])] = next(readers)

    def _pass(self, step):
        for call in self.on_pass:
            call()

    # Klipper's printer, pins, and G-code, as far as the readers use them
    get_reactor = lambda self: self.reactor
    get_start_args = lambda self: {}
    is_shutdown = lambda self: self.shutdown is not None
    get_pin_resolver = lambda self, chip: None

    def register_event_handler(self, event, callback):
        self.handlers.setdefault(event, []).append(callback)

    def send_event(self, event):
        for callback in self.handlers.get(event, []):
            callback()

    def lookup_object(self, name, default=box_sensor.Config._required):
        if name in self.objects or default is not box_sensor.Config._required:
            return self.objects.get(name, default)
        raise box_sensor.CommandError(f"Unknown config object '{name}'")

    def lookup_pin(self, pin, share_type=None):
        chip, name = pin.split(":")
        return {"chip": self.boards[chip], "pin": name}

    def respond_info(self, message, log=True):
        self.console.append(message)

    respond_raw = respond_info

    def create_gcode_command(self, command, commandline, params):
        return types.SimpleNamespace(get=params.__getitem__)

    def cmd_SAVE_VARIABLE(self, gcmd):
        """Klipper's save_variables."""
        self.extras.save_variable(gcmd.get("VARIABLE"), ast.literal_eval(gcmd.get("VALUE")))

    def invoke_shutdown(self, message):
        if self.shutdown is None:
            self.shutdown = message
            self.send_event("klippy:shutdown")

    # The test
    def run(self, seconds):
        """Run Klipper for SECONDS. An exception out of its main loop shuts it down, as Printer.run does."""
        end = self.reactor.now + seconds
        timer = self.reactor.register_timer(lambda eventtime: self.reactor.end() or self.reactor.NEVER, end)
        while self.reactor.now < end:
            try:
                self.reactor.run()
            except Exception as error:
                self.crashes.append(repr(error))
                if len(self.crashes) > 100:
                    raise
                self.reactor.register_callback(lambda eventtime: self.invoke_shutdown("Unhandled exception during run"))
        self.reactor.unregister_timer(timer)
        return self

    def at(self, seconds, call):
        self.reactor.register_callback(lambda now: call(), self.reactor.now + seconds)

    def read(self, slot):
        """Start SLOT's read from Klipper's main loop, as QIDI's modules and Valve Oil's do."""
        self.at(0., lambda: self.modules[slot // 2].start_rfid_read(self.slots[slot]))

    def reading(self, reader=0):
        return self.modules[reader].read_rfid_timer is not None


def original(material=1, color=18, maker=1):
    """Block 4 of a QIDI spool's tag."""
    return bytes([material, color, maker]).ljust(16, b"\0")


def block(series="A", number=0, colors=("228332",)):
    """Block 4 in QIDI's newer layout, of filament QF<series><number>."""
    return (series.encode() + bytes([number, 0x10 | len(colors)]) + bytes.fromhex("".join(colors))).ljust(16, b"\0")


GOOD, OTHER = original(), block("Z", 27, ("ec008c", "ff4d0a"))


def spool(data=GOOD, uid="c0ffee42", **more):
    return Tag("classic", block4=data, uid=bytes.fromhex(uid), **more)


class Passing:
    """A reader's tag by the time since its read began: PARTS of (from, until, tag)."""

    def __init__(self, printer, *parts):
        self.printer, self.parts, self.began = printer, parts, printer.reactor.now

    def __call__(self):
        since = self.printer.reactor.now - self.began
        return next((tag for start, end, tag in self.parts if start <= since < end), None)


def _tags(*parts):
    def scenario(printer):
        printer.readers[0].at = Passing(printer, *parts)
        printer.read(0)
    return scenario


def _alternating(printer):
    first, second, polls = spool(), spool(OTHER, "0badcafe"), itertools.count()
    printer.readers[0].at = lambda: (first, second)[next(polls) % 2]
    printer.read(0)


def _half_read(printer):
    printer.readers[0].tag, printer.readers[0].lost_after = spool(), 0
    printer.read(0)


def _fault(fault, tag=None):
    def scenario(printer):
        printer.readers[0].fault, printer.readers[0].tag = fault, tag
        printer.read(0)
    return scenario


def _reply(answer):
    """The reader's first reply is ANSWER, and the ones after it are the tag's."""
    def scenario(printer):
        reader = printer.readers[0]
        reader.tag, real, answers = spool(), reader.answer, iter([answer])
        reader.answer = lambda name, args: (next(answers, None) or real(name, args)[0], .02)
        printer.read(0)
    return scenario


def _link(change, when=1.):
    def scenario(printer):
        printer.at(when, lambda: change(printer))
        printer.read(0)
    return scenario


def _dropped(count):
    def scenario(printer):
        printer.readers[0].tag, printer.links[0].drop = spool(), count
        printer.read(0)
    return scenario


def _again(slot, when=2.):
    def scenario(printer):
        printer.read(0)
        printer.at(when, lambda: printer.read(slot))
    return scenario


def _stopped(printer):
    printer.read(0)
    printer.at(2., lambda: printer.modules[0].stop_read())


def _every_reader(printer):
    for number, reader in enumerate(printer.readers):
        reader.tag = spool(block("A", number, ("%06X" % number,)), "%08x" % (0x10203040 + number))
        printer.read(2 * number)


# What a comparison runs, each a function of a Printer that starts its reads, and how many Boxes it has.
SCENARIOS = {
    "a tag that stays": (_tags((0, 99, spool())), 1),
    "a tag in QIDI's newer layout with two colors": (_tags((0, 99, spool(OTHER))), 1),
    "no tag": (_tags(), 1),
    "a tag that comes past for two looks": (_tags((5., 5.7, spool())), 1),
    "a tag that comes past for one look": (_tags((5., 5.35, spool())), 1),
    "a tag seen twice with looks between that find none": (_tags((5., 5.35, spool()), (8., 8.35, spool())), 1),
    "a tag in the last half second": (_tags((29.4, 99, spool())), 1),
    "two tags in turn": (_alternating, 1),
    "one tag and then another": (_tags((3., 3.15, spool()), (6., 99, spool(OTHER, "0badcafe"))), 1),
    "a tag lost while it is read": (_half_read, 1),
    "a tag whose block says nothing": (_tags((0, 99, spool(bytes(16)))), 1),
    "a tag of data nobody knows": (_tags((0, 99, spool(b"\xde\xad\xbe\xef" * 4))), 1),
    "a tag of data nobody knows and then a good one": (_tags((2., 3., spool(b"\xde\xad\xbe\xef" * 4, "0badcafe")),
                                                             (6., 99, spool())), 1),
    "a tag with another key": (_tags((0, 99, spool(key=b"\x12" * 6))), 1),
    "an NTAG": (_tags((0, 99, Tag("ntag", bytes(range(180))))), 1),
    "a reader that doesn't answer the Box": (_fault("missing"), 1),
    "a reader stuck busy": (_fault("silent"), 1),
    "a reply with half its bytes": (_reply({"status": 1, "data": GOOD[:8]}), 1),
    "a reply with no bytes": (_reply({"status": 1, "data": b""}), 1),
    "a reply with an unknown status": (_reply({"status": 7, "data": GOOD}), 1),
    "one reply lost": (_dropped(1), 1),
    "three replies lost": (_dropped(3), 1),
    "the board stops answering": (_link(lambda printer: setattr(printer.links[0], "shut_down", True)), 1),
    "the Box is unplugged": (_link(lambda printer: setattr(printer.links[0], "gone", True)), 1),
    "Klipper shuts down": (_link(lambda printer: printer.invoke_shutdown("Test shutdown")), 1),
    "the slot's read starts again": (_again(0), 1),
    "the reader's other slot starts a read": (_again(1), 1),
    "the read is stopped": (_stopped, 1),
    "both readers of a Box": (_every_reader, 1),
    "all eight readers of four Boxes": (_every_reader, 4),
}
RUN = 40.


def observe(printer, name):
    """Run SCENARIOS[name] and give what it did, times in seconds from the read's start."""
    began = printer.reactor.now
    ended = {}

    def ends():
        for number in range(len(printer.modules)):
            if printer.reading(number):
                ended.pop(number, None)
            elif number not in ended:
                ended[number] = round(printer.reactor.now - began, 1)
    console, saved = [], []
    printer.respond_info = lambda message, log=True: console.append([round(printer.reactor.now - began, 1), message])
    printer.extras.save_variable = lambda key, value: saved.append([round(printer.reactor.now - began, 1), key, value])
    SCENARIOS[name][0](printer)
    printer.at(.01, lambda: printer.on_pass.append(ends))
    printer.run(RUN)
    sent = [when - began for link in printer.links for when, *_ in link.sent]
    readers = len(printer.modules) if "readers" in name else 1
    return {
        "looks": len(sent), "first looks": [round(when, 2) for when in sorted(sent)[:4 * readers]],
        "last look": round(max(sent), 1) if sent else None,
        "commands": sorted({name for link in printer.links for _, _, name, _ in link.sent}),
        "saved": saved, "console": console,
        "ended": {"%d" % number: when for number, when in sorted(ended.items()) if number < readers},
        "still reading": printer.reading(), "shutdown": printer.shutdown, "crashes": printer.crashes,
    }


def conversion(printer, data):
    """What a slot is given for a tag with DATA in block 4: [filament, colors], or the console's line."""
    printer.saved, printer.console = [], []
    printer.extras.save_variable = lambda key, value: printer.saved.append([key, value])
    printer.readers[0].tag = spool(data)
    printer.read(0)
    printer.run(.5)
    while printer.reading():
        printer.run(.5)
    if printer.saved:
        return [value for _, value in printer.saved]
    return printer.console


def blocks():
    """Every block 4 a comparison reads, by a name for its kind and then by what varies."""
    series = [chr(code) for code in range(0x20, 0x7f)]
    return {
        "original materials": {code: original(material=code) for code in range(256)},
        "original colors": {code: original(color=code) for code in range(256)},
        "original makers": {code: original(maker=code) for code in (0, 1, 2, 3, 16, 17, 18, 255)},
        "original with more data": {at: original()[:at] + b"\x01" + original()[at + 1:] for at in range(3, 16)},
        "series": {name: block(name) for name in series},
        "numbers": {number: block("A", number) for number in (0, 1, 9, 10, 41, 98, 99, 100, 101, 127, 128, 200, 255)},
        "version and colors": {code: b"A\x00" + bytes([code]) + bytes(range(1, 14)) for code in range(256)},
        "black": {count: block("A", 0, ("000000",) * count) for count in (1, 2, 3, 4)},
        "data after the colors": {1: block("A", 0)[:15] + b"\x55", 2: block("A", 0)[:6] + b"\x99" * 10},
    }


def observe_conversions(printer):
    """blocks() read one after the other, with the blocks of a kind that end alike under one entry."""
    seen = {}
    for kind, entries in blocks().items():
        results = seen[kind] = {}
        for key, data in entries.items():
            result = conversion(printer, data)
            if result and isinstance(result[0], str) and result[0].startswith("QF"):
                results[str(key)] = result
            else:
                results.setdefault(" ".join(result) or "nothing", []).append(key)
    return seen


def record(module, ffi=None):
    """All a comparison looks at, of a reader MODULE."""
    def ran(name, valve_oil):
        printer = Printer(module, boxes=SCENARIOS[name][1], valve_oil=valve_oil, ffi=ffi)
        seen = observe(printer, name)
        printer.reactor.finalize()
        return seen
    printer = Printer(module, ffi=ffi)
    return {
        "set up": {"commands": printer.boards["mcu_box1"].configured, "options": printer.options},
        "QIDI's Box firmware": {name: ran(name, False) for name in SCENARIOS},
        "Valve Oil's Box firmware": {name: ran(name, True) for name in SCENARIOS},
        "blocks": observe_conversions(printer),
    }
