# Epson Network Printer Manager

A self-hosted web dashboard (**FastAPI + React + TypeScript + Tailwind CSS**) that automatically discovers Epson network printers on your LAN or across VLANs, displays **live SNMP ink & maintenance box levels**, and runs **cooldown-protected maintenance actions** (Head Cleaning, Nozzle Check, and SNMP Reboot).

## Features

- **Zero-Config Auto-Discovery**
  - **mDNS / Bonjour (`zeroconf`)** automatically discovers printers broadcasting `_pdl-datastream._tcp.local.`, `_ipp._tcp.local.`, and `_printer._tcp.local.` on startup and on demand.
  - **Parallel Subnet Scanner** scans remote VLANs/subnets (e.g. `192.168.1.0/24`) on TCP Port `9100` and pulls full SNMP model & supply telemetry.
  - **Manual Add & Custom Aliases** for static IPs behind strict firewall rules.
- **Live SNMP Ink Level Bars (Zero OS Dependencies)**
  - Pure-Python ASN.1 BER SNMPv1/v2c UDP client (`app/snmp_client.py`) — works out of the box on Windows, Linux, macOS, and Docker without installing `net-snmp` (`snmpget`/`snmpset`).
  - Reads RFC 3805 Printer-MIB `prtMarkerSuppliesTable` + `prtMarkerColorantTable` for color-coded ink levels, low/critical alerts, and **Maintenance Box / Waste Ink** remaining capacity.
  - Pulls printer panel LCD text, health status, serial number, uptime, and lifetime page count.
- **Cooldown Protection & 24h Safeguards**
  - Backend-enforced, disk-persisted per-printer cooldowns (`HTTP 429 Too Many Requests` with atomic thread locking):
    - **Head Cleaning:** 10 min default (`HEAD_CLEAN_COOLDOWN_SECONDS=600`)
    - **Nozzle Check:** 1 min default (`NOZZLE_CHECK_COOLDOWN_SECONDS=60`)
    - **SNMP Reboot:** 2 min default (`REBOOT_COOLDOWN_SECONDS=120`)
  - Tracks 24-hour head-clean count per printer and warns staff if a printer has already run multiple clean cycles.
  - Live ticking countdown timers in the React dashboard.
- **Maintenance Actions**
  - **Head Cleaning (`All`, `Black Only`, `Color Only`)** via raw ESC/P2 Remote Mode (`REMOTE1` + `CH`) over TCP `9100`.
  - **Nozzle Check Pattern** via raw ESC/P2 Remote Mode (`REMOTE1` + `NC`) over TCP `9100`.
  - **SNMP Reboot (`Cold Power-Cycle` / `Warm NVRAM Reset`)** via RFC 3805 `prtGeneralReset` (`1.3.6.1.2.1.43.5.1.1.3.1`).
- **Offline-Ready & Optional Authentication**
  - All React, CSS, and icon assets are bundled locally into `app/static/` (zero external CDN requests).
  - Set `DASHBOARD_PASSWORD` to require sign-in before staff can trigger maintenance actions.
  - Includes a safe **Simulated Demo Fleet** button in the UI for previewing ink bars and cooldowns without consuming real ink.

---

## Quick Start (Docker — Recommended)

### Linux Host (Full mDNS + Subnet Discovery)

```bash
docker compose up -d --build
```

Open `http://<server-ip>:8085`.

> **Important:** On Linux, `network_mode: host` is required so mDNS multicast (`224.0.0.251:5353`) reaches the container.

### Docker Desktop (Windows / macOS)

Docker Desktop runs containers inside a VM where `--network host` cannot receive LAN mDNS broadcasts. Build and run with port mapping, then use the **Subnet Scanner** (e.g. `192.168.1.0/24`) or **Add Printer**:

```bash
docker build -t epson-manager .
docker run -d --name epson-manager -p 8085:8085 -v epson_manager_data:/app/data epson-manager
```

Or run the FastAPI backend natively on Windows/macOS (below) to get instant mDNS discovery on the host network.

---

## Local Development (Without Docker)

### 1. Build the React Frontend

```bash
cd frontend
npm install
npm run build
```

This compiles the React + TypeScript + Tailwind SPA directly into `app/static/`.

*(For live frontend HMR during development, run `npm run dev` on port `5173` — API calls to `/api` automatically proxy to `http://127.0.0.1:8085`.)*

### 2. Run the FastAPI Backend

```bash
python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
# Linux / macOS:
# source .venv/bin/activate

pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8085
```

Or simply run `.\start.ps1` on Windows.

Open `http://localhost:8085` (API docs at `http://localhost:8085/docs`).

---

## Running Tests

```bash
pip install -r requirements-dev.txt
pytest -v
```

---

## Configuration (Environment Variables)

Copy `.env.example` or set these environment variables in `docker-compose.yml`:

| Variable | Default | Description |
| --- | --- | --- |
| `PORT` | `8000` | HTTP server port |
| `DATA_DIR` | `./data` | Persistent storage for printers, cooldowns, settings, and activity logs |
| `DISCOVER_ON_STARTUP` | `true` | Run mDNS discovery automatically when server starts |
| `MDNS_TIMEOUT` | `3.0` | Seconds to listen for mDNS broadcasts |
| `SNMP_READ_COMMUNITY` | `public` | Default SNMP read community for ink & status queries |
| `SNMP_WRITE_COMMUNITY` | `private` | Default SNMP write community for remote reboots |
| `HEAD_CLEAN_COOLDOWN_SECONDS` | `600` | Cooldown lock after a head clean (seconds) |
| `NOZZLE_CHECK_COOLDOWN_SECONDS` | `60` | Cooldown lock after a nozzle check (seconds) |
| `REBOOT_COOLDOWN_SECONDS` | `120` | Cooldown lock after an SNMP reboot (seconds) |
| `LOW_INK_THRESHOLD` | `20` | Percentage at or below which ink bars trigger Low Ink alerts |
| `DASHBOARD_PASSWORD` | *(empty)* | Set a password to enable login authentication |
| `DEMO_MODE` | `false` | Pre-load 3 simulated Epson printers on first start |
