import asyncio
import json
import os
import select
import subprocess
import threading
import time
import serial
from pathlib import Path

SERIAL_PORT = "/dev/ttyACM0"
BAUD_RATE = 115200
HERMES_LOGS = Path("/home/hermesbot/.hermes/logs")
GATEWAY_LOG = HERMES_LOGS / "gateway.log"

MESSAGE_TIMEOUT = 15    # Green/red light stays on for 15s after completion
THINKING_TIMEOUT = 90   # Safety timeout (90s) if a job ever hangs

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

# --- TCP-to-Serial multiplexer ----------------------------------------------
#
# A serial port is a single byte stream with a single reader. If two programs
# open /dev/ttyACM0, each one gets a random share of the incoming bytes (lines
# arrive torn in half) and their writes can interleave. So BoardInspector must
# NOT open the port itself. Instead this bridge is the only owner, and everyone
# else goes through it:
#
#   Hermes log watcher --\                                 /-- LED commands
#                         >-- SerialLink -- /dev/ttyACM0 --  Pico
#   TCP clients (:7777) -/                                 \-- JSON telemetry
#
#   Pico -> clients: one reader thread splits the stream into lines and copies
#                    each JSON line to every TCP client.
#   Clients -> Pico: each command is checked, then written as one whole line
#                    under a lock, so it never lands inside another message.
#
# Point BoardInspector at socket://<pi-address>:7777.
# There is no password: anyone who can reach this port can drive the free pins.

TCP_HOST = "100.89.162.67"       # the Pi's Tailscale address, not the LAN
TCP_PORT = 7777
TCP_RETRY_SECONDS = 10          # Tailscale may come up after this service
MAX_COMMAND = 256               # matches MAX_LINE on the Pico
MAX_SERIAL_LINE = 8192          # a telemetry frame is about 1 KB
MAX_CLIENT_BACKLOG = 64 * 1024  # drop a client that stops reading

class SerialLink:
    """The one shared handle on the serial port."""

    def __init__(self):
        self.port = None
        self.lost = threading.Event()  # tells the main loop to reconnect
        self._write_lock = threading.Lock()

    def attach(self, port):
        with self._write_lock:
            self.port = port
            self.lost.clear()

    def detach(self):
        with self._write_lock:
            port, self.port = self.port, None
        if port:
            try:
                port.close()
            except OSError:
                pass

    def write(self, data):
        with self._write_lock:
            if self.port is None:
                raise serial.SerialException("Pico is not connected")
            try:
                self.port.write(data)
            except (serial.SerialException, OSError):
                self.lost.set()
                raise

def read_serial(link, on_line):
    """Reader thread. It must keep draining the port even with no clients."""
    buffer = b""
    source = None
    while True:
        port = link.port
        if port is None or link.lost.is_set():
            time.sleep(0.1)
            continue
        if port is not source:  # new connection: forget any half line
            source, buffer = port, b""
        try:
            buffer += port.read(port.in_waiting or 1)
        except Exception:  # pyserial raises various types on unplug
            if port is link.port:
                link.lost.set()
            continue
        *lines, buffer = buffer.split(b"\n")
        if len(buffer) > MAX_SERIAL_LINE:
            buffer = b""
        for raw in lines:
            on_line(raw.decode("utf-8", errors="replace").strip())

def is_telemetry(line):
    if not line.startswith("{"):
        return False
    try:
        return isinstance(json.loads(line), dict)
    except (ValueError, RecursionError):
        return False

def encode_command(raw):
    """Turn a client's line into safe serial bytes, or None to reject it.

    Only JSON objects with a "cmd" get through, so a TCP client cannot send
    LED words or control characters such as Ctrl+C to the Pico.
    """
    try:
        command = json.loads(raw)
        if not isinstance(command, dict) or not isinstance(command.get("cmd"), str):
            return None
        data = json.dumps(command, separators=(",", ":"), allow_nan=False).encode()
    except (ValueError, RecursionError):
        return None
    return data + b"\n" if len(data) <= MAX_COMMAND else None

class TcpMux:
    """TCP server with its own asyncio loop in a background thread.

    The Hermes LED loop in main() never waits on the network.
    """

    def __init__(self, link, host=TCP_HOST, port=TCP_PORT):
        self.link = link
        self.host = host
        self.port = port
        self.clients = set()
        self.loop = None
        self._ready = threading.Event()

    def start(self):
        threading.Thread(target=lambda: asyncio.run(self._serve()), daemon=True).start()
        self._ready.wait(5)

    async def _serve(self):
        warned = False
        while True:
            try:
                server = await asyncio.start_server(
                    self._client, self.host, self.port, limit=1024)
                break
            except OSError as e:
                # The LED job carries on while we keep trying in this thread.
                if not warned:
                    print(f"TCP server unavailable on {self.host}:{self.port}, retrying: {e}")
                    warned = True
                self._ready.set()
                await asyncio.sleep(TCP_RETRY_SECONDS)
        self.port = server.sockets[0].getsockname()[1]
        self.loop = asyncio.get_running_loop()
        print(f"BoardInspector TCP server listening on {self.host}:{self.port}")
        self._ready.set()
        async with server:
            await server.serve_forever()

    async def _client(self, reader, writer):
        self.clients.add(writer)
        try:
            while raw := await reader.readline():
                data = encode_command(raw)
                if data is None:
                    continue
                try:
                    self.link.write(data)
                except (serial.SerialException, OSError) as e:
                    print(f"Command dropped: {e}")
        except (OSError, ValueError):  # reset, or an over-long line
            pass
        finally:
            self.clients.discard(writer)
            writer.close()

    def broadcast(self, line):
        """Safe to call from any thread."""
        if self.loop and is_telemetry(line):
            self.loop.call_soon_threadsafe(self._send, line.encode() + b"\n")

    def _send(self, data):
        for writer in list(self.clients):
            if writer.transport.is_closing():
                continue
            if writer.transport.get_write_buffer_size() > MAX_CLIENT_BACKLOG:
                writer.transport.abort()
            else:
                writer.write(data)  # only buffers, never blocks

def open_pico():
    while True:
        try:
            # exclusive: a second bridge fails loudly instead of sharing bytes
            ser = serial.Serial(SERIAL_PORT, BAUD_RATE, timeout=1,
                                write_timeout=1, exclusive=True)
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
    return subprocess.Popen(
        ["journalctl", "-f", "-n", "0", "--no-pager"],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        bufsize=1,
    )

def main():
    ser = SerialLink()
    mux = TcpMux(ser)
    mux.start()
    threading.Thread(target=read_serial, args=(ser, mux.broadcast), daemon=True).start()
    ser.attach(open_pico())
    gw_file = tail_file(GATEWAY_LOG)
    journal_proc = start_journal_watcher()

    current_state = "idle"
    last_activity = 0

    while True:
        try:
            if ser.lost.is_set():
                raise serial.SerialException("serial link lost")
            now = time.time()

            # 1. Check gateway.log for Telegram messages (and handle log rotation)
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
                elif GATEWAY_LOG.exists() and GATEWAY_LOG.stat().st_size < gw_file.tell():
                    gw_file.close()
                    gw_file = tail_file(GATEWAY_LOG)
            else:
                gw_file = tail_file(GATEWAY_LOG)

            # 2. Non-blocking check on journalctl for scheduled cron workers
            if journal_proc.stdout and journal_proc.poll() is None:
                ready, _, _ = select.select([journal_proc.stdout], [], [], 0)
                while ready:
                    jline = journal_proc.stdout.readline()
                    if not jline:
                        break
                    if "hermes-worker-cron-" in jline:
                        jlow = jline.lower()
                        if "started hermes-worker-cron-" in jlow:
                            last_activity = now
                            current_state = send_state(ser, "thinking", current_state)
                        elif "consumed" in jlow:
                            last_activity = now
                            current_state = send_state(ser, "message", current_state)
                    ready, _, _ = select.select([journal_proc.stdout], [], [], 0)
            else:
                journal_proc = start_journal_watcher()

            # 3. Auto-return to idle after timeout
            elapsed = time.time() - last_activity
            if current_state == "thinking" and elapsed > THINKING_TIMEOUT:
                current_state = send_state(ser, "idle", current_state)
            elif current_state in ("message", "error") and elapsed > MESSAGE_TIMEOUT:
                current_state = send_state(ser, "idle", current_state)

            # Guaranteed sleep so CPU usage stays at 0.0%
            time.sleep(0.1)

        except serial.SerialException:
            print("Pico disconnected, reconnecting...")
            ser.detach()  # release the old device so it can come back as ACM0
            ser.attach(open_pico())
            current_state = "idle"
        except Exception as e:
            print(f"Bridge error: {e}")
            time.sleep(1)

if __name__ == "__main__":
    main()
