import os
import time
import serial
from pathlib import Path

SERIAL_PORT = "/dev/ttyACM0"
BAUD_RATE = 115200
HERMES_LOGS = Path("/home/hermesbot/.hermes/logs")
GATEWAY_LOG = HERMES_LOGS / "gateway.log"
AGENT_LOG = HERMES_LOGS / "agent.log"

# Keywords in Hermes logs that signal activity vs. completion
THINKING_MARKERS = ("turn", "tool", "executing", "running", "cron", "session", "inbound", "processing")
MESSAGE_MARKERS = ("sent", "delivered", "reply", "outbound", "completed", "finished")
ERROR_MARKERS = ("error", "exception", "failed", "refused")

def open_pico():
    while True:
        try:
            ser = serial.Serial(SERIAL_PORT, BAUD_RATE, timeout=1)
            time.sleep(2)  # Give Pico a moment after serial connect
            print(f"Connected to Pico on {SERIAL_PORT}")
            return ser
        except Exception as e:
            print(f"Waiting for Pico on {SERIAL_PORT}... ({e})")
            time.sleep(3)

def send_state(ser, state, current_state):
    if state != current_state:
        try:
            ser.write(f"{state}\n".encode("utf-8"))
            print(f"Sent state -> {state}")
            return state
        except Exception:
            raise
    return current_state

def tail_file(path):
    if not path.exists():
        return None
    f = open(path, "r", encoding="utf-8", errors="ignore")
    f.seek(0, os.SEEK_END)  # Start watching only new lines
    return f

def main():
    ser = open_pico()
    gw_file = tail_file(GATEWAY_LOG)
    ag_file = tail_file(AGENT_LOG)

    current_state = "idle"
    last_activity = 0
    IDLE_TIMEOUT = 15  # Seconds after a reply before turning LEDs off

    while True:
        try:
            new_lines = []
            for f in (gw_file, ag_file):
                if f:
                    line = f.readline()
                    if line:
                        new_lines.append(line.lower())

            now = time.time()

            for line in new_lines:
                last_activity = now
                if any(k in line for k in ERROR_MARKERS):
                    current_state = send_state(ser, "error", current_state)
                elif any(k in line for k in MESSAGE_MARKERS):
                    current_state = send_state(ser, "message", current_state)
                elif any(k in line for k in THINKING_MARKERS):
                    current_state = send_state(ser, "thinking", current_state)

            # Return to idle (lights off) after message has been shown for 15s
            if current_state != "idle" and (now - last_activity) > IDLE_TIMEOUT:
                current_state = send_state(ser, "idle", current_state)

            time.sleep(0.1)

        except serial.SerialException:
            print("Pico disconnected, reconnecting...")
            ser = open_pico()
            current_state = "idle"

if __name__ == "__main__":
    main()
