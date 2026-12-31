"""How Valve Oil's Klipper opens a board's UART."""
from __future__ import annotations

import os
import pty
import sys
import termios
import types
import unittest
from unittest import mock

from installer.tests.helpers import REPO_ROOT

KLIPPY = REPO_ROOT / "klipper/klippy"


class Port:
    """pyserial's port, on one end of a pseudo-terminal."""

    def __init__(self, baudrate, timeout, exclusive):
        self.baudrate, self.port, self.rts, self.fd = baudrate, None, None, None

    def open(self):
        self.fd = os.open(self.port, os.O_RDWR | os.O_NOCTTY)

    def fileno(self):
        return self.fd


class SerialConnectTest(unittest.TestCase):
    def test_a_board_gets_nothing_before_klippers_session(self) -> None:
        """Upstream's AVR leave sequence, sent at 115200 baud, left the Smart 5's mainboard ignoring Klipper for 90 s,
        and an install said its new firmware didn't answer (2026-12-28)."""
        stand_ins = {name: types.ModuleType(name) for name in ("serial", "msgproto", "chelper", "util")}
        stand_ins["serial"].Serial, stand_ins["serial"].SerialException = Port, OSError
        cleared = []
        stand_ins["util"].clear_hupcl = cleared.append
        module = types.ModuleType("serialhdl")
        with mock.patch.dict(sys.modules, stand_ins):
            exec(compile((KLIPPY / "serialhdl.py").read_text(), "serialhdl.py", "exec"), module.__dict__)
        board, end = pty.openpty()
        self.addCleanup(os.close, board)
        self.addCleanup(os.close, end)
        attributes = termios.tcgetattr(end)
        attributes[3] &= ~(termios.ICANON | termios.ECHO)
        termios.tcsetattr(end, termios.TCSANOW, attributes)
        os.set_blocking(board, False)
        seen = []

        def session(port):
            try:
                seen.append(os.read(board, 100))
            except BlockingIOError:
                seen.append(b"")
            self.assertEqual((port.baudrate, cleared), (500000, [port.fd]))
            os.close(port.fd)
            return True
        reader = module.SerialReader.__new__(module.SerialReader)
        reader.warn_prefix, reader._start_session = "", session
        reader.reactor = types.SimpleNamespace(monotonic=lambda: 0., pause=lambda until: until)
        reader.connect_uart(os.ttyname(end), 500000)
        self.assertEqual(seen, [b""])


if __name__ == "__main__":
    unittest.main()
