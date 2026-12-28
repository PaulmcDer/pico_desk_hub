import asyncio
import sys
import uselect
import leds

async def listen():
    # Non-blocking reader on the USB serial connection
    poll = uselect.poll()
    poll.register(sys.stdin, uselect.POLLIN)

    while True:
        if poll.poll(0):
            line = sys.stdin.readline().strip()
            if line in ("thinking", "message", "idle", "error"):
                leds.current_state = line
                print(f"ACK:{line}")
        await asyncio.sleep(0.05)
