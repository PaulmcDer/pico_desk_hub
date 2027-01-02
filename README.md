# Pico Desk Hub (`pico_desk_hub`)

A Raspberry Pi 5 + Raspberry Pi Pico 2 W hardware status display and telemetry bridge. It watches live **Hermes Agent** service logs on the Raspberry Pi, drives visual WS2812/NeoPixel LED feedback on the Pico over USB Serial, and exposes a Tailscale-bound TCP telemetry server (`:7777`) for live inspection and remote GPIO testing in **[BoardInspector](https://github.com)**.

---

## Architecture

```text
[ Hermes Service (journalctl) ]
        │
        ▼
[ Raspberry Pi 5 (pi_bridge.py) ] ──── Tailscale TCP (:7777) ────► [ BoardInspector (Desktop UI) ]
        │
        │  USB Serial (/dev/ttyACM0 @ 115200 baud)
        ▼
[ Raspberry Pi Pico 2 W (pico/main.py) ]
  ├── GP0: WS2812 / NeoPixel Status Strip (Locked)
  └── GP1–GP22, GP26–GP28: Safe Test GPIOs & RP2350 Temp Sensor
```

---

## Features

* **Real-Time Hermes Status Feedback:** `pi_bridge.py` tails `systemd` logs for Hermes activity (`idle`, `thinking`, `message`, `error`) and updates the Pico's NeoPixel LED strip on `GP0` with smooth color animations.
* **Non-Blocking TCP-to-Serial Multiplexer (`:7777`):** Bound strictly to the Raspberry Pi's Tailscale interface (`100.89.162.67:7777`) with automatic boot-retry logic, allowing remote inspection without conflicting with `pi_bridge.py`'s exclusive `/dev/ttyACM0` serial lock.
* **Live Telemetry & Remote GPIO Control:** `pico/main.py` streams newline-delimited JSON frames containing live pin states, Hermes status, and internal RP2350 temperature, while safely honoring `{"cmd": "set_pin", ...}` commands on unused GPIOs (`GP0` remains locked in firmware). Frames also report `"radios": {"wifi": bool, "ble": bool}`, switched with `{"cmd": "set_radio", "radio": "wifi"|"ble", "enabled": true|false}`. BLE on advertises as `Pico2W-Test` (not connectable) until switched off. Wi-Fi on scans once and adds `"wifi_nets": N` to `radios`; LEDs and telemetry pause for the few seconds the scan takes.
* **Automated Deployment (`deploy.sh`):** Syncs code to the Raspberry Pi 5, flashes `pico/main.py` to the Pico via `mpremote`, and restarts the `pico-bridge` systemd service.

---

## Repository Structure

```text
pico_desk_hub/
├── pico/
│   └── main.py          # MicroPython firmware for Pico 2 W (NeoPixel status + JSON telemetry)
├── tests/               # Unit tests for serial protocol & TCP bridge multiplexing
├── deploy.sh            # Automated Pi 5 & Pico deployment script
├── pi_bridge.py         # Raspberry Pi systemd log watcher & Tailscale TCP (:7777) bridge
└── requirements.txt     # Python dependencies for the Raspberry Pi host
```

---

## Quick Start

### 1. Deploy to Raspberry Pi 5 & Pico 2 W
From your development machine:
```bash
./deploy.sh
```
This copies updated files to the Raspberry Pi, flashes `pico/main.py` onto the connected Pico 2 W, and restarts the `pico-bridge` background service.

### 2. Inspect Live in `BoardInspector`
Open **BoardInspector** on your desktop, select the **Hermes Status Pico (Pi TCP)** preset (or connect to `100.89.162.67:7777`), and view live `GP0` LED updates, RP2350 temperature, and free GPIO pins in real time.

---

## Running Tests

```bash
pytest
```
