<div align="center">

# 🖨️ Printer Fleet Manager

**Self-hosted, multi-brand network printer dashboard for IT teams & homelabs.**  
*Auto-discover Epson, Brother, Canon, Xerox & HP printers across LANs and VLANs, **print PDFs, images, Word docs & text directly from your browser**, monitor live SNMP ink/toner/maintenance box levels, and run cooldown-protected head cleans, nozzle checks, test pages, and reboots — all from one tab.*

[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-Backend-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![React](https://img.shields.io/badge/React_18-TypeScript-61DAFB?logo=react&logoColor=black)](https://react.dev/)
[![Tailwind CSS](https://img.shields.io/badge/Tailwind_CSS-Offline_Bundled-06B6D4?logo=tailwindcss&logoColor=white)](https://tailwindcss.com/)
[![Docker](https://img.shields.io/badge/Docker-Multi--Stage-2496ED?logo=docker&logoColor=white)](https://www.docker.com/)
[![Zero OS Deps](https://img.shields.io/badge/SNMP-Pure_Python_(No_net--snmp)-10B981)](#why-pure-python-snmp)

[Features](#-highlights) •
[Brand Support](#-supported-brands--protocols) •
[Quick Start](#-quick-start) •
[Architecture](#-how-it-works) •
[Configuration](#%EF%B8%8F-configuration) •
[API Reference](#-api-reference)

</div>

---

## 💡 Why This Exists

Managing dozens of office printers usually means juggling bloated vendor apps, walking from room to room to press tiny LCD buttons, or chasing staff who accidentally run print-head cleaning five times in a row and flood the maintenance box.

**Printer Fleet Manager** replaces all of that with a single lightweight, self-hosted web app:

- **No vendor drivers or `net-snmp` required** — speaks raw TCP `9100`, IPP/IPPS `631`, UDP `161` (pure-Python ASN.1 BER SNMP), UDP `3289` (Epson ENPC), UDP `3702` (WS-Discovery), and mDNS directly.
- **Print anything from any browser (zero drivers needed)** — upload PDFs, PNG/JPG/WebP/TIFF images, Word (`.docx`), text/code/logs, raw `.pcl`/`.ps`, or paste screenshots (`Ctrl+V`) and quick notes. Automatically negotiates native IPP `application/pdf`, 300 DPI PWG-Raster 5102.4 (`image/pwg-raster` over IPP/IPPS), or PCL5c/PCL5e raster!
- **No printer Web Admin logins needed** for daily maintenance — triggers native Epson ESC/P2 `REMOTE1`, Brother PJL `PURGE` / `PINCHKPRINT`, and Canon/Xerox/HP PCL5c diagnostic & cleaning sheets straight over Port `9100`.
- **100% offline-ready** — all React, Tailwind CSS, and Lucide icon assets compile into a local static bundle with zero external CDN requests, ideal for air-gapped or clinic/corporate networks.

> 💡 **Want to preview it safely before touching real printers?**  
> Launch with `DEMO_MODE=true` (or click **Load Demo Fleet** in the UI) to test live ink bars, maintenance alerts, and cooldown timers on simulated Epson & Brother printers with zero network traffic.

---

## ✨ Highlights

### 🖨️ Print Anything — PDFs, Images, Word Docs & Quick Text (Zero Drivers)
- **Drag-and-drop, file picker, or `Ctrl+V` paste** screenshots right into the dashboard — or type/paste text in the **Quick Print Text** tab
- **Multi-printer fan-out:** Print a PDF or notice to one printer or broadcast to multiple online printers in one click
- **Full print options:** Copies (`1–50`), Color / Grayscale, A4 / Letter, One-Sided / Two-Sided Duplex (Long & Short Edge), PDF page ranges (`1-3, 5`), and Image Fit / Fill
- **Automatic protocol negotiation:** Queries each printer's IPP/IPPS capabilities (`/api/printers/{ip}/capabilities`) and picks the best native format automatically:
  1. Native IPP `application/pdf` when supported
  2. Pure-Python **PWG-Raster 5102.4 (`image/pwg-raster` @ 300 DPI)** over IPP/IPPS (works on Epson WorkForce/EcoTank, Brother DCP-T/MFC-J, Canon, HP)
  3. Pure-Python **PCL5c / PCL5e Raster** over IPP or Raw TCP `9100` (works on Xerox DocuCentre SC2020 & legacy PCL laser printers)

### 🔍 5-Protocol Auto-Discovery (LAN + Routed VLANs)
Finds printers across flat `/16` networks and routed multi-VLAN offices in seconds by running five discovery protocols in parallel:
1. **mDNS / Bonjour (`zeroconf`)** — `_pdl-datastream._tcp`, `_ipp._tcp`, `_ipps._tcp`, `_printer._tcp`, `_uscan._tcp`
2. **Epson ENPC Broadcast (UDP `3289`)** — Epson's native `EPSONQ` discovery protocol (finds Epson units even when mDNS & SNMP are disabled)
3. **SNMP Broadcast (UDP `161`)** — single-packet subnet broadcast filtered to Printer-MIB devices
4. **WS-Discovery Multicast (UDP `3702`)** — discovers Windows/WSD network printers
5. **Multi-VLAN Port `9100` Subnet Scanner** — scans comma-separated CIDRs (e.g. `10.0.10.0/24, 10.0.20.0/24`), persists **Saved Auto-Scan VLAN Subnets**, and auto-seeds remote printer VLANs from Windows Standard TCP/IP ports on first run

### 📊 Deep Live Telemetry (Beyond Standard Printer-MIB)
- **Live Color-Coded Ink, Toner & Drum Bars** with low (`≤ 20%`) and critical (`≤ 10%`) alerts
- **Epson Maintenance Box %** parsed directly from Epson's `@BDC ST2` SNMP tunnel (`1.3.6.1.4.1.1248.1.2.2.44.1.1.2.1`) even when standard Printer-MIB omits it
- **Brother Exact Ink Tank % & Model Names** decoded from Brother's proprietary `brInfoMaintenance` (`1.3.6.1.4.1.2435.2.3.9.4.2.1.5.5.8.0`) TLV hex bytes and `brInfoDeviceId` (`MDL:`) — solving Brother inkjets that only report `-3` ("some remaining") in standard Printer-MIB
- **Fleet KPIs & Hardware Details:** Online count, low-ink alerts, active cooldowns, lifetime fleet page count, LCD panel status text, serial number, and uptime

### 🛡️ Anti-Waste Cooldown Protection & Audit Log
- **Backend-enforced, disk-persisted cooldown locks** (`HTTP 429 Too Many Requests` with atomic thread locking) survive container/server restarts and stop concurrent double-clicks across browser tabs
  - Default cooldowns: **10 min** Head Clean · **1 min** Nozzle Check / Test Page · **2 min** Reboot (all live-tunable in Settings)
- **Automatic rollback** on network errors so a failed send never locks out a button
- **24-hour Head Clean counter** warns staff before running repeated ink-heavy cleaning cycles
- **Dedicated Scheduled Print Automation Screen (`/print-schedules`):** Upload 1, 2, or up to 10 files (PDF, images, DOCX, text, PCL/PS) and schedule them to print automatically **per day** or **per week** at exact times on any selected printers — each rule with its own ON/OFF switch, copies/duplex/color settings, and manual **Run Now** button
- **Web-Managed Head Clean Scheduler:** Built-in background scheduler with a 1-click **ON/OFF toggle switch**, inline time picker, and full **Manage Schedule** UI to configure multiple daily run times, active days of the week, timezone, clean mode/strength, and target printers (all online inkjets, all online printers, or custom-selected printers) — with restart-safe per-slot deduplication
- **Live ticking `MM:SS` countdown timers** on every card + slide-over **Maintenance Activity Log**
- **Optional Password Protection** (`DASHBOARD_PASSWORD` env var with HMAC-signed Bearer tokens)

---

## 🏷️ Supported Brands & Protocols

| Brand | Live Ink / Toner | Waste / Maint. Box | Direct Clean / Maintenance (Port `9100`) | Direct Nozzle / Test Page (Port `9100`) | Remote Reboot (SNMP) |
| --- | :---: | :---: | --- | --- | :---: |
| **Epson** *(WorkForce Pro, EcoTank, Stylus)* | ✅ Printer-MIB | ✅ `@BDC ST2` % | ✅ ESC/P2 `REMOTE1 CH` *(All / Black / Color)* | ✅ ESC/P2 `REMOTE1 NC` + Form Feed + `JE` | ✅ `prtGeneralReset`* |
| **Brother** *(DCP-T / InkTank, MFC-J, HL)* | ✅ `brInfoMaintenance` % | ✅ Printer-MIB | ✅ PJL `NORMAL` / `POWER` / `SUPERPOWERPURGE` *(All / Black / Color)* | ✅ PJL `EXECUTE PINCHKPRINT` | ✅ `prtGeneralReset`* |
| **Canon** *(imageCLASS, imageRUNNER)* | ✅ Printer-MIB | ✅ Printer-MIB | ✅ PCL5c CMYK / Black Fuser Cleaning Sheet + `@PJL RESET` | ✅ PCL5c CMYK Diagnostic Sheet *(100/50/25%)* | ✅ `prtGeneralReset`* |
| **Xerox / HP / Ricoh / Kyocera** | ✅ Printer-MIB | ✅ Printer-MIB | ✅ PCL5c Drum & Fuser Cleaning Sheet + `@PJL RESET` | ✅ PCL5c CMYK Diagnostic Sheet *(100/50/25%)* | ✅ `prtGeneralReset`* |

*\*SNMP Reboot uses standard RFC 3805 `prtGeneralReset` (`1.3.6.1.2.1.43.5.1.1.3.1`, Cold=`4` / Warm=`5`; factory reset `6` is deliberately excluded). Printers that ship with SNMP set to Read-Only require enabling **SNMPv1/v2c Read/Write** in the printer's Web Config.*

---

## 🚀 Quick Start

### Option 1: Docker Compose (Fastest)

```bash
git clone https://github.com/<your-username>/<your-repo>.git
cd <your-repo>
docker compose up -d --build
```

Open **`http://localhost:8085`**.

> **Linux Host mDNS Tip:** On Linux servers, comment out `ports:` and uncomment `network_mode: host` in [`docker-compose.yml`](docker-compose.yml) so mDNS/ENPC/SNMP broadcasts reach your physical LAN directly.  
> On **Docker Desktop (Windows / macOS)**, keep `ports: ["8085:8085"]` and add your office subnets in **Settings → Saved Auto-Scan VLAN Subnets** (or run natively below for full LAN broadcast discovery).

### Option 2: Native Windows (1-Command Launcher + Full LAN Broadcast Discovery)

Requires Python 3.11+ (and Node.js 20+ if building the React frontend locally instead of via Docker):

```powershell
# 1. Build the React frontend once (if app/static is not built yet)
cd frontend
npm install
npm run build
cd ..

# 2. Launch the dashboard
.\start.ps1
```

Open **`http://localhost:8085`**.

### Option 3: Native Linux / macOS

```bash
# 1. Build the React UI into app/static/
cd frontend && npm install && npm run build && cd ..

# 2. Start the FastAPI server
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8085
```

### Instant Demo Mode (No Printers Required)

```bash
DEMO_MODE=true uvicorn app.main:app --host 0.0.0.0 --port 8085
```

---

## 🧠 How It Works

Web browsers cannot send raw TCP `9100` or UDP SNMP `161` packets directly for security reasons. The **FastAPI backend** acts as a local network gateway while the **React SPA** provides a responsive fleet operations UI:

```mermaid
flowchart LR
    UI["React + TypeScript + Tailwind SPA<br/>(Offline-Bundled in app/static)"]
    API["FastAPI Backend (:8085)<br/>Cooldown Locks · Auth · JSON Store"]
    DISC["5-Protocol Auto-Discovery<br/>mDNS · ENPC 3289 · SNMP Bcast · WSD 3702 · Port 9100"]
    SNMP["Pure-Python ASN.1 BER SNMP Client<br/>Printer-MIB · Epson ST2 · Brother brInfoMaintenance"]
    PRINT["Universal Print Engine (IPP/IPPS 631 + TCP 9100)<br/>PDFium · PWG-Raster 5102.4 · PCL5c/5e · DOCX/Text"]
    RAW["Raw TCP 9100 Maintenance<br/>Epson ESC/P2 REMOTE1 · Brother PJL · PCL5c"]
    FLEET["Network Printer Fleet<br/>Epson · Brother · Canon · Xerox · HP"]

    UI <-->|"REST JSON + Multipart Upload"| API
    API --> DISC
    API --> SNMP
    API --> PRINT
    API --> RAW
    DISC -->|"LAN + Saved VLANs"| FLEET
    SNMP <-->|"UDP 161"| FLEET
    PRINT -->|"IPP/IPPS 631 / TCP 9100"| FLEET
    RAW -->|"TCP 9100"| FLEET
```

### Why Pure-Python SNMP?
Most Python printer projects either shell out to `snmpget`/`snmpset` (which breaks on Windows and bloats Docker images) or rely on heavy SNMP libraries that break across Python 3.12–3.15 upgrades. [`app/snmp_client.py`](app/snmp_client.py) implements RFC 1157/1905 ASN.1 BER encoding/decoding (`GET`, multi-OID `GET` with SNMPv1 fallback, `WALK`, and `SET`) in ~350 lines of standard-library Python—working identically on Windows, Linux, macOS, and Python 3.11–3.15 with **zero OS dependencies**.

---

## ⚙️ Configuration

Copy [`.env.example`](.env.example) or set environment variables in [`docker-compose.yml`](docker-compose.yml):

| Variable | Default | Description |
| --- | --- | --- |
| `HOST` | `0.0.0.0` | Bind address |
| `PORT` | `8085` | HTTP server port |
| `DATA_DIR` | `./data` | Persistent storage for printers, cooldowns, saved VLANs, and activity logs |
| `DISCOVER_ON_STARTUP` | `true` | Run non-blocking auto-discovery in the background on startup |
| `MDNS_TIMEOUT` | `3.0` | Discovery listen window (seconds) |
| `SNMP_READ_COMMUNITY` | `public` | Default SNMP read community for ink/toner & status polling |
| `SNMP_WRITE_COMMUNITY` | `private` | Default SNMP write community for remote reboots |
| `HEAD_CLEAN_COOLDOWN_SECONDS` | `600` | Per-printer cooldown after a head clean / drum clean (seconds) |
| `NOZZLE_CHECK_COOLDOWN_SECONDS` | `60` | Per-printer cooldown after a nozzle check / test page (seconds) |
| `REBOOT_COOLDOWN_SECONDS` | `120` | Per-printer cooldown after an SNMP reboot (seconds) |
| `LOW_INK_THRESHOLD` | `20` | Percentage threshold for Low Ink warning badges & filters |
| `MAX_SUBNET_HOSTS` | `4094` | Safety limit on total IPs scanned per manual CIDR scan |
| `DASHBOARD_PASSWORD` | *(empty)* | Set a password to require login before staff can access the dashboard |
| `DEMO_MODE` | `false` | Pre-populate simulated printers on first startup |

> **Security Note:** Before exposing this dashboard to general staff on a shared LAN, set `DASHBOARD_PASSWORD` (or place it behind Nginx/Caddy Basic Auth + HTTPS) so unauthorized users cannot trigger maintenance cycles or reboots.

---

## 📡 API Reference

Interactive OpenAPI / Swagger documentation is built in at **`http://localhost:8085/docs`**.

| Method & Endpoint | Description |
| --- | --- |
| `GET /api/health` | Health check & tracked printer count |
| `GET /api/printers` | List all printers with live ink/toner telemetry & cooldown timers |
| `POST /api/printers` | Manually probe & add a printer by IPv4 address |
| `PATCH /api/printers/{ip}` | Update display name, port, or per-printer SNMP communities |
| `DELETE /api/printers/{ip}` | Remove a printer from the dashboard |
| `POST /api/printers/{ip}/refresh` | Re-poll SNMP ink levels & status for a single printer |
| `POST /api/printers/refresh-all` | Re-poll all printers in parallel |
| `POST /api/discover` | Run full 5-protocol LAN + saved VLAN discovery (or pass `?subnet=192.168.1.0/24`) |
| `GET /api/printers/{ip}/capabilities` | Probe printer IPP/IPPS capabilities (formats, duplex, color, max copies) |
| `POST /api/printers/{ip}/print` | Upload & print PDF, image, `.docx`, text, or raw `.pcl`/`.ps` (`multipart/form-data`) |
| `POST /api/printers/{ip}/print-text` | Render and print typed/pasted text directly (`title`, `text`, `copies`, `paper_size`, `color_mode`, `sides`) |
| `POST /api/printers/{ip}/head-clean` | Trigger vendor-appropriate Clean (`mode`: `all`/`black`/`color`, `strength`: `normal`/`strong`/`strongest`); returns `429` if cooling down |
| `POST /api/printers/{ip}/nozzle-check` | Trigger Nozzle Check / Print Quality Check / PCL5c CMYK Test Page; returns `429` if cooling down |
| `POST /api/printers/{ip}/reboot` | Trigger RFC 3805 SNMP reboot (`reset_type`: `cold`/`warm`); returns `429` if cooling down |
| `GET` / `POST /api/automation/print-jobs` | List or create daily/weekly scheduled multi-file print jobs |
| `PUT` / `DELETE /api/automation/print-jobs/{id}` | Update or delete a scheduled print job and its stored files |
| `POST /api/automation/print-jobs/{id}/files` | Upload 1 or multiple files (`multipart/form-data`) onto a scheduled print job |
| `POST /api/automation/print-jobs/{id}/toggle` & `/run-now` | Toggle a scheduled print job ON/OFF or print all attached files immediately |
| `GET` / `PUT /api/automation/daily-clean` | View or manage scheduled head clean (`enabled`, `times`, `days_of_week`, `utc_offset_minutes`, `mode`, `strength`, `inkjet_only`, `target_ips`) |
| `POST /api/automation/daily-clean/toggle` | Instant ON/OFF switch for daily scheduled head cleaning (`{"enabled": true|false}`) |
| `POST /api/automation/daily-clean/run-now` | Manually trigger the configured fleet head clean across all online printers |
| `GET /api/logs` & `DELETE /api/logs` | View or clear maintenance & discovery audit logs |
| `GET /api/settings` & `PUT /api/settings` | Read or update cooldowns, thresholds, SNMP defaults, and saved VLAN subnets |
| `POST /api/demo/load` & `DELETE /api/demo` | Load or clear simulated demo printers |

---

## 🛠️ Project Structure

```text
.
├── app/
│   ├── main.py              # FastAPI server, optional auth, static React SPA serving
│   ├── config.py            # Environment configuration
│   ├── models.py            # Pydantic v2 schemas
│   ├── snmp_client.py       # Pure-Python ASN.1 BER SNMPv1/v2c client (zero OS deps)
│   ├── discovery.py         # mDNS + Epson ENPC + SNMP Broadcast + WSD + Subnet Scanner
│   ├── printer_service.py   # Ink telemetry (Printer-MIB, Epson ST2, Brother) & TCP 9100 / SNMP actions
│   ├── print_service.py     # Universal IPP/IPPS, PWG-Raster 5102.4, PCL5c/5e & PDF/Image/DOCX/Text engine
│   ├── scheduler.py         # Built-in daily scheduled head-cleaning automation (timezone-aware, restart-safe)
│   ├── store.py             # Thread-safe persistent JSON store, cooldown locks, logs & demo fleet
│   └── static/              # Compiled offline React bundle (generated by Vite)
├── frontend/                # React 18 + TypeScript + Vite + Tailwind CSS dashboard
├── tests/                   # Unit & API integration tests (with live loopback UDP SNMP & TCP 9100 mocks)
├── Dockerfile               # Multi-stage build (Node 22 -> Python 3.12-slim)
├── docker-compose.yml       # Ready-to-run Docker Compose config
├── start.ps1                # One-command Windows launcher
└── requirements.txt
```

---

## 🧪 Development & Testing

### Frontend Live Dev Server (HMR)
```bash
# Terminal 1: FastAPI backend on :8085
uvicorn app.main:app --reload --port 8085

# Terminal 2: Vite dev server on :5173 (auto-proxies /api -> :8085)
cd frontend && npm install && npm run dev
```

### Run Automated Test Suite
The test suite includes live local UDP mock SNMP agents and loopback TCP `9100` servers to verify actual wire bytes (ASN.1 BER, Epson ESC/P2 `REMOTE1`, Brother PJL `PURGE`/`PINCHKPRINT`, Canon PCL5c, `HTTP 429` cooldown persistence, and authentication):

```bash
pip install -r requirements-dev.txt
pytest -v
```

---

## 🤝 Contributing

Contributions are welcome! If you have captures or protocol specs for additional printer models (e.g., HP InkTank, Canon PIXMA/MAXIFY inkjets, Kyocera/Ricoh private MIBs, or IPP-over-TLS workflows), feel free to open an issue or pull request.

If this project saved you a walk across the office, consider giving it a ⭐ on GitHub!
