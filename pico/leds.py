import asyncio
import machine
import neopixel

NUM_LEDS = 10
np = neopixel.NeoPixel(machine.Pin(0), NUM_LEDS)

# Shared state that any module can update
current_state = "idle"

COLORS = {
    "idle": (0, 0, 0),           # Off
    "thinking": (55, 22, 0),     # Warm Amber / Gold
    "message": (0, 60, 0),       # Pure Emerald Green
    "error": (50, 0, 0),         # Solid Red
}

async def led_loop():
    global current_state
    step = 0
    direction = 1
    pos = 0

    while True:
        if current_state == "thinking":
            # Sweeping Amber/Gold scanner animation while Hermes thinks
            np.fill((5, 2, 0))  # Dim warm background glow
            np[pos] = COLORS["thinking"]
            np.write()

            pos += direction
            if pos >= NUM_LEDS - 1 or pos <= 0:
                direction *= -1

            await asyncio.sleep(0.07)

        elif current_state == "message":
            # Quick double-blink in pure Green when a new message arrives
            for _ in range(2):
                np.fill(COLORS["message"])
                np.write()
                await asyncio.sleep(0.18)
                np.fill((0, 0, 0))
                np.write()
                await asyncio.sleep(0.15)

            np.fill(COLORS["message"])
            np.write()
            current_state = "idle_lit"

        elif current_state == "idle_lit":
            await asyncio.sleep(0.2)

        else:
            np.fill(COLORS.get(current_state, (0, 0, 0)))
            np.write()
            await asyncio.sleep(0.2)
