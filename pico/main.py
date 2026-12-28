import asyncio
import leds
import hermes
# import sensors  # <-- Uncomment later when you add motion/temp!

async def main():
    await asyncio.gather(
        leds.led_loop(),
        hermes.listen(),
        # sensors.watch(),  # <-- Runs in parallel without touching Hermes!
    )

asyncio.run(main())
