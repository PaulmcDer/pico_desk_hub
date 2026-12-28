import asyncio
import machine
import neopixel

NUM_LEDS = 10
np = neopixel.NeoPixel(machine.Pin(0), NUM_LEDS)

# Shared state that any module can update
current_state = "idle"

COLORS = {
    "idle": (0, 0, 0),           # Off
    "thinking": (0, 20, 50),     # Soft Cyan/Blue pulse
    "message": (0, 50, 15),      # Bright Green flash
    "error": (50, 0, 0),         # Red
}

async def led_loop():
    global current_state
    step = 0
    while True:
        if current_state == "thinking":
            # Smooth breathing effect while Hermes thinks
            brightness = abs((step % 40) - 20) / 20.0
            r, g, b = COLORS["thinking"]
            np.fill((int(r * brightness), int(g * brightness), int(b * brightness)))
            np.write()
            step += 1
            await asyncio.sleep(0.05)
        elif current_state == "message":
            # Quick double-blink when a new message arrives, then hold steady
            np.fill(COLORS["message"])
            np.write()
            await asyncio.sleep(0.2)
            np.fill((0, 0, 0))
            np.write()
            await asyncio.sleep(0.2)
            np.fill(COLORS["message"])
            np.write()
            current_state = "idle_lit"
        elif current_state == "idle_lit":
            await asyncio.sleep(0.2)
        else:
            np.fill(COLORS.get(current_state, (0, 0, 0)))
            np.write()
            await asyncio.sleep(0.2)
