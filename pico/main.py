import asyncio
import json
import machine
import leds
import hermes
# import sensors  # <-- Uncomment later when you add motion/temp!

# BoardInspector telemetry and pin control.
#
# This file never opens a port. It prints to stdout, which on a Pico IS the USB
# serial link, and pi_bridge.py (the only program holding /dev/ttyACM0) passes
# those lines on to BoardInspector over TCP. See the notes in pi_bridge.py.

TELEMETRY_SECONDS = 0.5

# Pins that belong to the Hermes LED job. They are reported, never driven.
# GP0 carries the NeoPixel data line (see leds.py).
RESERVED_PINS = (0,)

# Header pins that are free for set_pin. GP23-25 and GP29 are wired to the
# radio and board internals on the Pico 2 W, so they are left out.
FREE_PINS = tuple(n for n in tuple(range(23)) + (26, 27, 28)
                  if n not in RESERVED_PINS)

# Free pins start as inputs (they drive nothing) until a set_pin command.
# An unconnected input "floats", so it may read 0 or 1 at random.
pins = {n: machine.Pin(n, machine.Pin.IN) for n in FREE_PINS}
outputs = set()

BLE_NAME = "Pico2W-Test"
ADVERTISE_US = 250_000  # one advertisement every 250 ms
wifi_nets = None  # networks seen by the scan when Wi-Fi was switched on


def find_radios():
    """The radios this firmware can switch. A plain Pico has neither."""
    radios = {}
    try:
        import network
        radios["wifi"] = network.WLAN(network.STA_IF)
    except (ImportError, AttributeError, OSError, RuntimeError):
        pass
    try:
        import bluetooth
        radios["ble"] = bluetooth.BLE()
    except (ImportError, AttributeError, OSError, RuntimeError):
        pass
    return radios


radios = find_radios()


def temperature():
    """Chip temperature in Celsius (not room temperature)."""
    volts = machine.ADC(4).read_u16() * 3.3 / 65535
    return round(27 - (volts - 0.706) / 0.001721, 1)


def snapshot():
    status = {str(n): {"mode": "OUT" if n in outputs else "IN",
                       "val": pin.value()}
              for n, pin in pins.items()}
    # The NeoPixel line is a data stream, so reading its level says nothing.
    # Report 1 while the Hermes status is showing and 0 when it is idle.
    lit = 0 if leds.current_state == "idle" else 1
    for n in RESERVED_PINS:
        status[str(n)] = {"mode": "OUT", "val": lit}
    message = {"board": "pico2w", "pins": status, "temp": temperature(),
               "state": leds.current_state}
    if radios:
        message["radios"] = {name: bool(radio.active())
                             for name, radio in radios.items()}
        if message["radios"].get("wifi") and wifi_nets is not None:
            message["radios"]["wifi_nets"] = wifi_nets
    return message


def advertise(ble):
    """Make the board show up in a phone's BLE scanner. Nobody can connect."""
    name = BLE_NAME.encode()
    # Each field is: length, type, value. 0x01 = flags, 0x09 = full name.
    data = b"\x02\x01\x06" + bytes((len(name) + 1, 0x09)) + name
    ble.gap_advertise(ADVERTISE_US, adv_data=data, connectable=False)


def scan_wifi(wlan):
    """Count nearby networks, or None if the scan fails.

    scan() blocks for a few seconds: LEDs and telemetry pause meanwhile.
    """
    try:
        return len(wlan.scan())
    except (OSError, RuntimeError, MemoryError):
        return None


def set_radio(radio, enabled):
    """Switch Wi-Fi or BLE. Returns an error message, or None if fine."""
    if radio not in radios:  # a list as radio raises TypeError
        return "radio not available"
    if type(enabled) is not bool:
        return "enabled must be true or false"
    global wifi_nets
    device = radios[radio]
    try:
        if radio == "ble" and not enabled and device.active():
            device.gap_advertise(None)  # stop advertising before power off
        device.active(enabled)
        if radio == "ble" and enabled:
            advertise(device)
    except (OSError, RuntimeError, MemoryError):
        return "radio change failed"
    if radio == "wifi":
        wifi_nets = scan_wifi(device) if enabled else None
    return None


def handle_command(line):
    """Run one JSON command. Returns an error message, or None if fine."""
    try:
        command = json.loads(line)
        if command["cmd"] == "set_radio":
            return set_radio(command["radio"], command["enabled"])
        if command["cmd"] != "set_pin":
            return "unknown command"
        number, value = command["pin"], command["val"]
    except (ValueError, KeyError, TypeError):
        return "bad command"
    if not isinstance(number, int) or number not in pins:
        return "pin not available"
    if value not in (0, 1):
        return "val must be 0 or 1"
    # WARNING: this really drives the pin. Check what is wired to it first.
    pins[number] = machine.Pin(number, machine.Pin.OUT, value=value)
    outputs.add(number)
    return None


def on_json(line):
    error = handle_command(line)
    if error:
        print(json.dumps({"error": error}))


async def telemetry():
    while True:
        print(json.dumps(snapshot()))
        await asyncio.sleep(TELEMETRY_SECONDS)


async def main():
    await asyncio.gather(
        leds.led_loop(),
        hermes.listen(on_json),
        telemetry(),
        # sensors.watch(),  # <-- Runs in parallel without touching Hermes!
    )


if __name__ == "__main__":
    asyncio.run(main())
