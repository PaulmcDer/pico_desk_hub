import os
import time
import serial
from pathlib import Path

SERIAL_PORT = "/dev/ttyACM0"
BAUD_RATE = 115200
HERMES_LOGS = Path("/home/hermesbot/.hermes/logs")
GATEWAY_LOG = HERMES_LOGS / "gateway.log"

# Exact Hermes Telegram phrases (ignores housekeeping & background ticks)
THINKING_MARKERS = (
    "inbound message: platform=telegram",
    "running cron job",
)
MESSAGE_MARKERS = (
    "[telegram] sending response",
    "response ready: platform=telegram",
)
ERROR_MARKERS = (
    "traceback (most recent call last)",
    "fatal error",
    "api_calls=0",
)

def open_pico():
    while True:
        try:
            ser = serial.Serial(SERIAL_PORT, BAUD_RATE, timeout=1)
            time.sleep(2)
            print(f"Connected to Pico on {SERIAL_PORT}")
            return ser
        except Exception as e:
            print(f"Waiting for Pico on {SERIAL_PORT}... ({e})")
            time.sleep(3)

def send_state(ser, state, current_state):
    if state != current_state:
        ser.write(f"{state}\n".encode("utf-8"))
        print(f"Sent state -> {state}")
        return state
    return current_state

def tail_file(path):
    if not path.exists():
        return None
    f = open(path, "r", encoding="utf-8", errors="ignore")
    f.seek(0, os.SEEK_END)
    return f

def main():
    ser = open_pico()
    gw_file = tail_file(GATEWAY_LOG)

    current_state = "idle"
    last_activity = 0
    MESSAGE_TIMEOUT = 15  # Green light stays on for 15s after reply arrives
    THINKING_TIMEOUT = 90  # Safety timeout (90s) only if Hermes ever hangs

    while True:
        try:
            if gw_file:
                line = gw_file.readline()
                if line:
                    low = line.lower()
                    now = time.time()

                    if any(k in low for k in THINKING_MARKERS):
                        last_activity = now
                        current_state = send_state(ser, "thinking", current_state)
                    elif any(k in low for k in MESSAGE_MARKERS):
                        last_activity = now
                        current_state = send_state(ser, "message", current_state)
                    elif any(k in low for k in ERROR_MARKERS):
                        last_activity = now
                        current_state = send_state(ser, "error", current_state)

            elapsed = time.time() - last_activity
            if current_state == "thinking" and elapsed > THINKING_TIMEOUT:
                current_state = send_state(ser, "idle", current_state)
            elif current_state in ("message", "error") and elapsed > MESSAGE_TIMEOUT:
                current_state = send_state(ser, "idle", current_state)

            time.sleep(0.1)

        except serial.SerialException:
            print("Pico disconnected, reconnecting...")
            ser = open_pico()
            current_state = "idle"

if __name__ == "__main__":
    main()
