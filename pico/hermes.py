import asyncio
import sys
import uselect
import leds

MAX_LINE = 256  # commands are short; anything longer is noise


def handle_line(line, on_json):
    if line in ("thinking", "message", "idle", "error"):
        leds.current_state = line
        print(f"ACK:{line}")
    elif line.startswith("{") and on_json:
        on_json(line)


async def listen(on_json=None):
    # Non-blocking reader on the USB serial connection. We take one character
    # at a time, because readline() would freeze the LEDs and telemetry until
    # a newline arrived.
    poll = uselect.poll()
    poll.register(sys.stdin, uselect.POLLIN)
    buffer = ""
    skipping = False  # True while throwing away an over-long line

    while True:
        for _ in range(MAX_LINE):  # bounded, so a flood cannot starve the LEDs
            if not poll.poll(0):
                break
            char = sys.stdin.read(1)
            if char == "\n":
                if not skipping:
                    handle_line(buffer.strip(), on_json)
                buffer = ""
                skipping = False
            elif len(buffer) < MAX_LINE:
                buffer += char
            else:
                skipping = True
        await asyncio.sleep(0.05)
