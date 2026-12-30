import os
import select
import subprocess
import time
import serial
from pathlib import Path

SERIAL_PORT = "/dev/ttyACM0"
BAUD_RATE = 115200
HERMES_LOGS = Path("/home/hermesbot/.hermes/logs")
GATEWAY_LOG = HERMES_LOGS / "gateway.log"

MESSAGE_TIMEOUT = 15    # Green/red light stays on for 15s after completion
THINKING_TIMEOUT = 90   # Safety timeout (90s) if a job ever hangs

# Exact Telegram gateway markers
THINKING_MARKERS = (
    "inbound message: platform=telegram",
)
MESSAGE_MARKERS = (
    "[telegram] sending response",
    "response ready: platform=telegram",
)
ERROR_MARKERS = (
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

def start_journal_watcher():
    # Stream new systemd journal lines so we catch hermes-worker-cron scopes
    return subprocess.Popen(
        ["journalctl", "-f", "-n", "0", "--no-pager"],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        bufsize=1,
    )

def main():
    ser = open_pico()
    gw_file = tail_file(GATEWAY_LOG)
    journal_proc = start_journal_watcher()

    current_state = "idle"
    last_activity = 0

    while True:
        try:
            now = time.time()

            # 1. Check gateway.log for Telegram messages
            if gw_file:
                line = gw_file.readline()
                if line:
                    low = line.lower()
                    if any(k in low for k in THINKING_MARKERS):
                        last_activity = now
                        current_state = send_state(ser, "thinking", current_state)
                    elif any(k in low for k in MESSAGE_MARKERS):
                        last_activity = now
                        current_state = send_state(ser, "message", current_state)
                    elif any(k in low for k in ERROR_MARKERS):
                        last_activity = now
                        current_state = send_state(ser, "error", current_state)

            # 2. Non-blocking check on journalctl for scheduled cron workers
            if journal_proc.stdout:
                ready, _, _ = select.select([journal_proc.stdout], [], [], 0.05)
                if ready:
                    jline = journal_proc.stdout.readline()
                    if jline and "hermes-worker-cron-" in jline:
                        if "started hermes-worker-cron-" in jline.lower():
                            last_activity = now
                            current_state = send_state(ser, "thinking", current_state)
                        elif "consumed" in jline.lower():
                            last_activity = now
                            current_state = send_state(ser, "message", current_state)
            else:
                time.sleep(0.05)

            # 3. Auto-return to idle after timeout
            elapsed = time.time() - last_activity
            if current_state == "thinking" and elapsed > THINKING_TIMEOUT:
                current_state = send_state(ser, "idle", current_state)
            elif current_state in ("message", "error") and elapsed > MESSAGE_TIMEOUT:
                current_state = send_state(ser, "idle", current_state)

        except serial.SerialException:
            print("Pico disconnected, reconnecting...")
            ser = open_pico()
            current_state = "idle"

if __name__ == "__main__":
    main()
