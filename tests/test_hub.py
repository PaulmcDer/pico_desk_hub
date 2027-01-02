"""Run on the PC: .venv/bin/python -m unittest discover -s tests -v"""

import asyncio
import io
import json
import os
import pty
import socket
import sys
import threading
import time
import types
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import serial

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "pico")]


class FakePin:
    IN, OUT = 0, 1

    def __init__(self, number, mode=IN, value=0):
        self.level = value

    def value(self):
        return self.level


# Stand-ins for the modules that only exist on the Pico.
machine = types.ModuleType("machine")
machine.Pin = FakePin
machine.ADC = lambda channel: types.SimpleNamespace(read_u16=lambda: 14000)
neopixel = types.ModuleType("neopixel")
neopixel.NeoPixel = lambda pin, count: mock.MagicMock()


class FakeRadio:
    def __init__(self):
        self.on = False
        self.advertising = None

    def gap_advertise(self, interval, adv_data=None, connectable=True):
        self.advertising = None if interval is None else (adv_data, connectable)

    def scan(self):
        return [object()] * 3

    def active(self, enabled=None):
        if enabled is not None:
            self.on = enabled
        return self.on


network = types.ModuleType("network")
network.STA_IF = 0
network.WLAN = lambda interface: FakeRadio()
bluetooth = types.ModuleType("bluetooth")
bluetooth.BLE = FakeRadio
sys.modules.update(machine=machine, neopixel=neopixel,
                   network=network, bluetooth=bluetooth,
                   uselect=types.ModuleType("uselect"))

import hermes
import leds
import main as firmware
import pi_bridge


class FirmwareTests(unittest.TestCase):
    def test_snapshot_reports_led_state_and_free_pins(self):
        leds.current_state = "thinking"
        frame = firmware.snapshot()
        self.assertEqual(frame["board"], "pico2w")
        self.assertEqual(frame["pins"]["0"], {"mode": "OUT", "val": 1})
        self.assertIn("28", frame["pins"])
        self.assertNotIn("25", frame["pins"])
        self.assertIsInstance(frame["temp"], float)
        leds.current_state = "idle"
        self.assertEqual(firmware.snapshot()["pins"]["0"]["val"], 0)

    def test_set_pin_and_rejections(self):
        self.assertIsNone(firmware.handle_command('{"cmd":"set_pin","pin":15,"val":1}'))
        self.assertEqual(firmware.snapshot()["pins"]["15"], {"mode": "OUT", "val": 1})
        for line in ('{"cmd":"set_pin","pin":0,"val":1}',
                     '{"cmd":"set_pin","pin":25,"val":1}',
                     '{"cmd":"set_pin","pin":15,"val":2}',
                     '{"cmd":"reboot"}', '{bad', '[]'):
            self.assertIsNotNone(firmware.handle_command(line), line)
        self.assertNotIn(0, firmware.pins)

    def test_set_radio_is_reported_in_snapshot(self):
        for radio in ("wifi", "ble"):
            for enabled in (True, False):
                line = json.dumps({"cmd": "set_radio", "radio": radio,
                                   "enabled": enabled})
                self.assertIsNone(firmware.handle_command(line))
                self.assertIs(firmware.snapshot()["radios"][radio], enabled)

    def switch(self, radio, enabled):
        return firmware.handle_command(json.dumps(
            {"cmd": "set_radio", "radio": radio, "enabled": enabled}))

    def test_ble_advertises_only_while_on(self):
        ble = firmware.radios["ble"]
        self.assertIsNone(self.switch("ble", True))
        self.assertEqual(ble.advertising,
                         (b"\x02\x01\x06\x0c\x09Pico2W-Test", False))
        self.assertIsNone(self.switch("ble", False))
        self.assertIsNone(ble.advertising)

    def test_wifi_scan_count_is_reported_only_while_on(self):
        self.assertIsNone(self.switch("wifi", True))
        self.assertEqual(firmware.snapshot()["radios"]["wifi_nets"], 3)
        self.assertIsNone(self.switch("wifi", False))
        self.assertNotIn("wifi_nets", firmware.snapshot()["radios"])

    def test_failed_scan_leaves_wifi_on_without_a_count(self):
        self.addCleanup(self.switch, "wifi", False)
        with mock.patch.object(firmware.radios["wifi"], "scan", side_effect=OSError):
            self.assertIsNone(self.switch("wifi", True))
        radios = firmware.snapshot()["radios"]
        self.assertTrue(radios["wifi"])
        self.assertNotIn("wifi_nets", radios)

    def test_set_radio_rejections(self):
        for line in ('{"cmd":"set_radio","radio":"lora","enabled":true}',
                     '{"cmd":"set_radio","radio":[],"enabled":true}',
                     '{"cmd":"set_radio","radio":"wifi","enabled":1}',
                     '{"cmd":"set_radio","radio":"wifi"}'):
            self.assertIsNotNone(firmware.handle_command(line), line)
        self.assertEqual(firmware.snapshot()["radios"],
                         {"wifi": False, "ble": False})

    def test_listener_keeps_led_words_and_passes_json(self):
        text = 'thinking\n' + 'x' * 400 + '\n{"cmd":"a"}\nidle\nmess'
        stdin = io.StringIO(text)
        poller = types.SimpleNamespace(
            register=lambda *a: None,
            poll=lambda ms: stdin.tell() < len(text))
        seen, states = [], []

        async def stop(seconds):
            if stdin.tell() == len(text):
                raise asyncio.CancelledError

        with mock.patch.object(hermes.uselect, "poll", lambda: poller, create=True), \
             mock.patch.object(hermes.uselect, "POLLIN", 1, create=True), \
             mock.patch.object(hermes.sys, "stdin", stdin), \
             mock.patch.object(hermes.asyncio, "sleep", stop), \
             redirect_stdout(io.StringIO()) as out:
            with self.assertRaises(asyncio.CancelledError):
                asyncio.run(hermes.listen(seen.append))
        self.assertEqual(seen, ['{"cmd":"a"}'])
        self.assertEqual(out.getvalue(), "ACK:thinking\nACK:idle\n")
        self.assertEqual(leds.current_state, "idle")


class BridgeTests(unittest.TestCase):
    """A pseudo-terminal plays the Pico; real TCP sockets play BoardInspector."""

    def setUp(self):
        self.pico, slave = pty.openpty()
        port = serial.Serial(os.ttyname(slave), 115200, timeout=0.05)
        self.link = pi_bridge.SerialLink()
        self.link.attach(port)
        with redirect_stdout(io.StringIO()):
            self.mux = pi_bridge.TcpMux(self.link, "127.0.0.1", 0)
            self.mux.start()
        threading.Thread(target=pi_bridge.read_serial,
                         args=(self.link, self.mux.broadcast), daemon=True).start()
        self.addCleanup(os.close, slave)
        self.addCleanup(os.close, self.pico)
        self.addCleanup(self.link.detach)

    def connect(self, count):
        client = socket.create_connection(("127.0.0.1", self.mux.port), timeout=3)
        self.addCleanup(client.close)
        deadline = time.time() + 3
        while len(self.mux.clients) < count and time.time() < deadline:
            time.sleep(0.01)
        return client.makefile("rwb")

    def test_telemetry_reaches_every_client_and_noise_does_not(self):
        clients = [self.connect(1), self.connect(2)]
        os.write(self.pico, b'ACK:idle\r\n{broken\r\n{"board":"pico2w"}\r\n')
        for client in clients:
            self.assertEqual(json.loads(client.readline()), {"board": "pico2w"})

    def test_only_json_commands_reach_the_pico(self):
        client = self.connect(1)
        client.write(b'thinking\n\x03\n{"x":1}\n{"cmd": "set_pin", "pin": 15, "val": 1}\n')
        client.flush()
        received = b""
        while not received.endswith(b"\n"):
            received += os.read(self.pico, 1024)
        self.assertEqual(received, b'{"cmd":"set_pin","pin":15,"val":1}\n')

    def test_led_words_still_go_out(self):
        with redirect_stdout(io.StringIO()):
            self.assertEqual(pi_bridge.send_state(self.link, "thinking", "idle"), "thinking")
        self.assertEqual(os.read(self.pico, 100), b"thinking\n")

    def test_busy_tcp_port_is_retried_without_blocking_the_bridge(self):
        blocker = socket.socket()
        blocker.bind(("127.0.0.1", 0))
        blocker.listen()
        with mock.patch.object(pi_bridge, "TCP_RETRY_SECONDS", 0.05), \
             redirect_stdout(io.StringIO()) as out:
            late = pi_bridge.TcpMux(self.link, "127.0.0.1", blocker.getsockname()[1])
            late.start()
            late.broadcast('{"a":1}')  # harmless while not listening
            self.assertIsNone(late.loop)
            blocker.close()
            deadline = time.time() + 3
            while late.loop is None and time.time() < deadline:
                time.sleep(0.01)
        self.assertIsNotNone(late.loop)
        self.assertIn("retrying", out.getvalue())


if __name__ == "__main__":
    unittest.main()
