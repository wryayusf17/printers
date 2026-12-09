"""Printer telemetry (SNMP ink levels & status) and maintenance actions (Head Clean, Nozzle Check, Reboot)."""

from __future__ import annotations

import ipaddress
import socket
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from app.config import config
from app.models import (
    ActionResponse,
    HeadCleanMode,
    HeadCleanStrength,
    InkSupply,
    PrinterHealth,
    PrinterRecord,
    PrinterVendor,
    RebootMode,
    SupplyStatus,
)
from app.snmp_client import (
    SNMP_V1,
    SNMP_V2C,
    SnmpError,
    SnmpProtocolError,
    SnmpTimeoutError,
    decode_snmp_text,
    snmp_get,
    snmp_get_many,
    snmp_set_int,
    snmp_walk,
)
from app.store import PrinterStore, utc_now_iso

# ---------------------------------------------------------------------------
# Standard MIB-II, Host-Resources-MIB, RFC 3805 Printer-MIB & Vendor OIDs
# ---------------------------------------------------------------------------
OID_SYS_DESCR = "1.3.6.1.2.1.1.1.0"
OID_SYS_OBJECT_ID = "1.3.6.1.2.1.1.2.0"
OID_SYS_UPTIME = "1.3.6.1.2.1.1.3.0"
OID_SYS_NAME = "1.3.6.1.2.1.1.5.0"

# Brother enterprise private OIDs (enterprise 2435)
OID_BROTHER_DEVID = "1.3.6.1.4.1.2435.2.3.9.1.1.7.0"
OID_BROTHER_MAINTENANCE = "1.3.6.1.4.1.2435.2.3.9.4.2.1.5.5.8.0"

# Epson enterprise SNMP tunnel for @BDC ST2 status (maintenance box %)
OID_EPSON_ST2 = "1.3.6.1.4.1.1248.1.2.2.44.1.1.2.1.115.116.1.0.1"

ENTERPRISE_VENDOR_MAP: dict[str, PrinterVendor] = {
    "1248": "epson",
    "2435": "brother",
    "1602": "canon",
    "253": "xerox",
    "11": "hp",
    "367": "ricoh",
    "1347": "kyocera",
}

OID_HR_DEVICE_DESCR = "1.3.6.1.2.1.25.3.2.1.3.1"
OID_HR_DEVICE_STATUS = "1.3.6.1.2.1.25.3.2.1.5.1"
OID_HR_PRINTER_STATUS = "1.3.6.1.2.1.25.3.5.1.1.1"

OID_PRT_GENERAL_RESET = "1.3.6.1.2.1.43.5.1.1.3.1"
OID_PRT_SERIAL_NUMBER = "1.3.6.1.2.1.43.5.1.1.17.1"
OID_PRT_MARKER_LIFE_COUNT = "1.3.6.1.2.1.43.10.2.1.4.1.1"
OID_PRT_CONSOLE_TEXT = "1.3.6.1.2.1.43.16.5.1.2.1.1"

OID_SUPPLIES_COLORANT_INDEX = "1.3.6.1.2.1.43.11.1.1.3"
OID_SUPPLIES_CLASS = "1.3.6.1.2.1.43.11.1.1.4"
OID_SUPPLIES_TYPE = "1.3.6.1.2.1.43.11.1.1.5"
OID_SUPPLIES_DESCR = "1.3.6.1.2.1.43.11.1.1.6"
OID_SUPPLIES_UNIT = "1.3.6.1.2.1.43.11.1.1.7"
OID_SUPPLIES_MAX_CAPACITY = "1.3.6.1.2.1.43.11.1.1.8"
OID_SUPPLIES_LEVEL = "1.3.6.1.2.1.43.11.1.1.9"
OID_COLORANT_VALUE = "1.3.6.1.2.1.43.12.1.1.4"

# RFC 3805 PrtGeneralResetTC values (deliberately excluding 6 = resetToFactoryDefaults)
RESET_POWER_CYCLE = 4  # powerCycleReset (cold reboot)
RESET_NVRAM = 5        # resetToNVRAM (warm reboot)

# ESC/P2 Remote Mode byte frames (Epson raw TCP port 9100)
# Includes EJL header + JS/LD/JE job framing (from Epson WF-C5890 driver) and
# Form Feed (0x0C) on nozzle checks so the sheet prints & ejects immediately.
ESCP_EJL_HEADER = b"\x00\x00\x00\x1b\x01@EJL 1284.4\n@EJL     \n"
ESCP_ENTER_REMOTE = b"\x1b@\x1b(R\x08\x00\x00REMOTE1"
ESCP_REENTER_REMOTE = b"\x1b(R\x08\x00\x00REMOTE1"
ESCP_EXIT_REMOTE = b"\x1b\x00\x00\x00"
ESCP_JOB_START = b"JS\x04\x00\x00\x00\x00\x00"
ESCP_JOB_END = b"LD\x00\x00JE\x01\x00\x00"
ESCP_RESET = b"\x1b@"

HEAD_CLEAN_TARGET_BYTES: dict[HeadCleanMode, int] = {
    "all": 0x00,
    "black": 0x01,
    "color": 0x02,
}

# Brother raw TCP 9100 PJL maintenance commands (DCP-T / MFC-J series)
BROTHER_PJL_UEL = b"\x1b%-12345X"
BROTHER_PURGE_COMMANDS: dict[HeadCleanStrength, bytes] = {
    "normal": b"NORMALPURGE",
    "strong": b"POWERPURGE",
    "strongest": b"SUPERPOWERPURGE",
}
BROTHER_PURGE_TARGETS: dict[HeadCleanMode, bytes] = {
    "all": b"ALL",
    "black": b"BLACK",
    "color": b"COLOR",
}

SUPPLY_UNIT_NAMES = {
    3: "tenThousandthsOfInches",
    4: "micrometers",
    7: "impressions",
    8: "sheets",
    11: "hours",
    12: "thousandthsOfOunces",
    13: "tenthsOfGrams",
    14: "hundredthsOfFluidOunces",
    15: "tenthsOfMilliliters",
    16: "feet",
    17: "meters",
    18: "items",
    19: "percent",
}

COLOR_PALETTE: list[tuple[tuple[str, ...], str, str]] = [
    (("maintenance", "waste", "box", "absorber", "pad"), "maintenance", "#a78bfa"),
    (("light cyan", "lightcyan", "photo cyan", "lc"), "light_cyan", "#67e8f9"),
    (("light magenta", "lightmagenta", "photo magenta", "vivid light magenta", "lm", "vlm"), "light_magenta", "#f9a8d4"),
    (("light black", "light gray", "light grey", "llk", "lk", "gray", "grey"), "gray", "#94a3b8"),
    (("matte black", "photo black", "black", "bk", "pk", "mk"), "black", "#1f2937"),
    (("cyan",), "cyan", "#06b6d4"),
    (("magenta",), "magenta", "#ec4899"),
    (("yellow",), "yellow", "#eab308"),
    (("orange",), "orange", "#f97316"),
    (("red",), "red", "#ef4444"),
    (("green",), "green", "#22c55e"),
    (("blue", "violet"), "blue", "#3b82f6"),
]


def validate_ipv4(ip: str) -> str:
    try:
        return str(ipaddress.IPv4Address(ip.strip()))
    except ValueError as exc:
        raise ValueError(f"Invalid IPv4 address: {ip!r}") from exc


def build_head_clean_payload(mode: HeadCleanMode = "all") -> bytes:
    """Build raw ESC/P2 Remote Mode head-cleaning command bytes (Epson)."""
    target = HEAD_CLEAN_TARGET_BYTES.get(mode, 0x00)
    ch_cmd = b"CH\x02\x00" + bytes([target, 0x00])
    return (
        ESCP_EJL_HEADER
        + ESCP_ENTER_REMOTE
        + ESCP_JOB_START
        + ch_cmd
        + ESCP_JOB_END
        + ESCP_EXIT_REMOTE
        + ESCP_RESET
    )


def build_nozzle_check_payload() -> bytes:
    """Build raw ESC/P2 Remote Mode nozzle-check bytes with Form Feed + Job End to eject immediately."""
    vi_cmd = b"VI\x02\x00\x00\x00"
    nc_cmd = b"NC\x02\x00\x00\x00"
    return (
        ESCP_EJL_HEADER
        + ESCP_ENTER_REMOTE
        + ESCP_JOB_START
        + vi_cmd
        + nc_cmd
        + ESCP_EXIT_REMOTE
        + b"\x0c"  # Form Feed: print and eject the nozzle check sheet immediately
        + ESCP_REENTER_REMOTE
        + ESCP_JOB_END
        + ESCP_EXIT_REMOTE
        + ESCP_RESET
    )


def build_brother_head_clean_payload(
    mode: HeadCleanMode = "all",
    strength: HeadCleanStrength = "normal",
) -> bytes:
    """Build raw Brother PJL print-head purge command over TCP 9100."""
    cmd = BROTHER_PURGE_COMMANDS.get(strength, b"NORMALPURGE")
    target = BROTHER_PURGE_TARGETS.get(mode, b"ALL")
    return BROTHER_PJL_UEL + b"@PJL EXECUTE " + cmd + b"=" + target + b"\r\n" + BROTHER_PJL_UEL


def build_brother_nozzle_check_payload() -> bytes:
    """Build raw Brother PJL Print Quality Check Sheet (PINCHKPRINT) command over TCP 9100."""
    return BROTHER_PJL_UEL + b"@PJL EXECUTE PINCHKPRINT\r\n" + BROTHER_PJL_UEL


PCL_LASER_VENDORS = ("canon", "xerox", "hp", "ricoh", "kyocera")
DIRECT_ACTION_VENDORS = ("epson", "brother", *PCL_LASER_VENDORS)


def build_pcl_cleaning_page_payload(
    mode: HeadCleanMode = "all",
    *,
    printer_name: str = "Network Printer",
    ip: str = "",
) -> bytes:
    """Build raw TCP 9100 PJL/PCL5c laser maintenance command (Canon/Xerox/HP).

    - mode == 'color': sends PJL soft engine reset (@PJL RESET) without feeding paper.
    - mode == 'black': prints a black horizontal fuser-roller cleaning sheet.
    - mode == 'all': prints full-width K, C, M, Y drum & fuser cleaning bands.
    """
    if mode == "color":
        return b"\x1b%-12345X@PJL COMMENT Fleet Manager Soft Reset\r\n@PJL RESET\r\n\x1b%-12345X"

    parts: list[bytes] = [
        b'\x1b%-12345X@PJL JOB NAME="Drum and Fuser Cleaning Sheet"\r\n',
        b"@PJL ENTER LANGUAGE=PCL\r\n",
        b"\x1bE",          # Printer reset
        b"\x1b&u300D",     # 300 dpi PCL unit of measure
        b"\x1b*r-4U",      # 4-plane KCMY simple color palette (1=K, 2=C, 4=M, 8=Y)
        b"\x1b*v0T",       # Solid foreground pattern
        b"\x1b(s0p12h0s3b4099T",  # Bold Courier 12 cpi
        b"\x1b*v1S",       # Black foreground
        b"\x1b*p150x160Y",
        f"LASER DRUM & FUSER CLEANING SHEET - {printer_name} ({ip})".encode("ascii", "replace"),
    ]

    if mode == "black":
        bands = [(1, 320, 420), (1, 900, 420), (1, 1480, 420)]
    else:
        # Full-width K, C, M, Y bands to wipe loose toner off all 4 drums & fuser roller
        bands = [(1, 320, 320), (2, 740, 320), (4, 1160, 320), (8, 1580, 320)]

    for color_idx, y_pos, height in bands:
        parts.append(f"\x1b*v{color_idx}S".encode("ascii"))
        parts.append(f"\x1b*p150x{y_pos}Y".encode("ascii"))
        parts.append(f"\x1b*c2100a{height}b5P".encode("ascii"))

    parts.extend(
        [
            b"\x0c",  # Form feed: eject cleaning sheet immediately
            b"\x1bE",
            b'\x1b%-12345X@PJL EOJ NAME="Drum and Fuser Cleaning Sheet"\r\n',
            b"\x1b%-12345X",
        ]
    )
    return b"".join(parts)


def build_pcl_color_test_page_payload(
    *,
    printer_name: str = "Network Printer",
    model: str = "Laser Printer",
    ip: str = "",
) -> bytes:
    """Build raw TCP 9100 PJL + PCL5c CMYK diagnostic test page (100% / 50% / 25% density bars)."""
    parts: list[bytes] = [
        b'\x1b%-12345X@PJL JOB NAME="CMYK Color Diagnostic Test Page"\r\n',
        b"@PJL ENTER LANGUAGE=PCL\r\n",
        b"\x1bE",
        b"\x1b&u300D",
        b"\x1b*r-4U",  # KCMY 4-plane: 1=Black, 2=Cyan, 4=Magenta, 8=Yellow
        b"\x1b*v0T",
        b"\x1b(s0p10h0s3b4099T",
        b"\x1b*v1S",
        b"\x1b*p150x180Y",
        b"PRINTER FLEET MANAGER - CMYK COLOR DIAGNOSTIC TEST PAGE",
        b"\x1b(s0p12h0s0b4099T",
        b"\x1b*p150x260Y",
        f"Printer: {printer_name}   Model: {model}   IP: {ip}".encode("ascii", "replace"),
        b"\x1b*p150x330Y",
        b"Columns: 100% Solid  |  50% Midtone  |  25% Light  (Check for streaks or banding)",
    ]

    rows = [
        ("BLACK (K)", 1, 460),
        ("CYAN (C)", 2, 760),
        ("MAGENTA (M)", 4, 1060),
        ("YELLOW (Y)", 8, 1360),
    ]
    for label, color_idx, y_pos in rows:
        parts.append(b"\x1b*v1S")
        parts.append(f"\x1b*p150x{y_pos - 25}Y".encode("ascii"))
        parts.append(label.encode("ascii"))

        parts.append(f"\x1b*v{color_idx}S".encode("ascii"))
        # 100% solid bar
        parts.append(b"\x1b*v0T")
        parts.append(f"\x1b*p150x{y_pos}Y".encode("ascii"))
        parts.append(b"\x1b*c660a180b5P")
        # 50% shaded bar
        parts.append(f"\x1b*p850x{y_pos}Y".encode("ascii"))
        parts.append(b"\x1b*c660a180b50g2P")
        # 25% shaded bar
        parts.append(f"\x1b*p1550x{y_pos}Y".encode("ascii"))
        parts.append(b"\x1b*c660a180b25g2P")

    parts.extend(
        [
            b"\x0c",
            b"\x1bE",
            b'\x1b%-12345X@PJL EOJ NAME="CMYK Color Diagnostic Test Page"\r\n',
            b"\x1b%-12345X",
        ]
    )
    return b"".join(parts)


def classify_supply_color(name: str, colorant: str | None = None, is_waste: bool = False) -> tuple[str, str]:
    if is_waste:
        return "maintenance", "#a78bfa"
    combined = f"{colorant or ''} {name}".lower()
    for keywords, key, hex_code in COLOR_PALETTE:
        for kw in keywords:
            # Match short codes as whole tokens to avoid matching "c" inside "black"
            if len(kw) <= 3:
                tokens = [tok.strip("()[]-_/:,.") for tok in combined.split()]
                if kw in tokens:
                    return key, hex_code
            elif kw in combined:
                return key, hex_code
    return "other", "#64748b"


def _row_index(oid: str) -> str:
    """Extract table row suffix (e.g. '1.2' from '...43.11.1.1.9.1.2')."""
    parts = oid.split(".")
    return ".".join(parts[-2:]) if len(parts) >= 2 else parts[-1]


def _classify_health(hr_device_status: int | None, hr_printer_status: int | None, online: bool) -> PrinterHealth:
    if not online:
        return "offline"
    if hr_device_status == 5:
        return "error"
    if hr_device_status == 3:
        return "warning"
    if hr_printer_status == 4:
        return "printing"
    if hr_printer_status == 5:
        return "warmup"
    if hr_printer_status == 3 or hr_device_status == 2:
        return "idle"
    return "unknown"


def detect_vendor(
    sys_object_id: str | None = None,
    model: str | None = None,
    name: str | None = None,
    sys_descr: str | None = None,
) -> PrinterVendor:
    """Identify printer vendor via SNMP sysObjectID enterprise number with text fallback."""
    if sys_object_id and sys_object_id.startswith("1.3.6.1.4.1."):
        parts = sys_object_id.split(".")
        if len(parts) > 6:
            ent = parts[6]
            if ent in ENTERPRISE_VENDOR_MAP:
                return ENTERPRISE_VENDOR_MAP[ent]

    combined = f"{model or ''} {name or ''} {sys_descr or ''}".lower()
    if "epson" in combined:
        return "epson"
    if "brother" in combined or (name or "").lower().startswith("brw") or (name or "").lower().startswith("brn"):
        return "brother"
    if "canon" in combined:
        return "canon"
    if "xerox" in combined or "docucentre" in combined:
        return "xerox"
    if "hewlett" in combined or "hp " in combined or combined.startswith("hp") or "laserjet" in combined or "officejet" in combined:
        return "hp"
    if "ricoh" in combined:
        return "ricoh"
    if "kyocera" in combined:
        return "kyocera"
    return "other"


def parse_brother_device_model(devid: str | None) -> str | None:
    """Extract clean model name from Brother IEEE-1284 device ID (e.g. 'MDL:DCP-T720DW;')."""
    if not devid:
        return None
    for part in devid.split(";"):
        if ":" not in part:
            continue
        k, v = part.split(":", 1)
        if k.strip().upper() == "MDL" and v.strip():
            mdl = v.strip()
            return mdl if mdl.lower().startswith("brother") else f"Brother {mdl}"
    return None


def parse_brother_maintenance_levels(raw: bytes | None) -> dict[str, int]:
    """Parse Brother brInfoMaintenance TLV bytes into {color_key: percent}.

    Brother encodes 7-byte chunks: [code, 0x01, 0x04, val3, val2, val1, val0].
    Verified on Brother DCP-T720DW against embedded status.html:
      0x81 / 0x6F = black, 0x82 / 0x70 = cyan, 0x83 / 0x71 = magenta, 0x84 / 0x72 = yellow.
    """
    if not isinstance(raw, bytes) or len(raw) < 7:
        return {}

    direct_map = {0x81: "black", 0x82: "cyan", 0x83: "magenta", 0x84: "yellow"}
    scaled_map = {0x6F: "black", 0x70: "cyan", 0x71: "magenta", 0x72: "yellow"}

    direct: dict[str, int] = {}
    scaled: dict[str, int] = {}
    i = 0
    while i + 7 <= len(raw) and raw[i] != 0xFF:
        code, _flag, length = raw[i], raw[i + 1], raw[i + 2]
        if length != 4 or i + 3 + length > len(raw):
            break
        val = int.from_bytes(raw[i + 3 : i + 7], "big")
        if code in direct_map and 0 <= val <= 100:
            direct[direct_map[code]] = val
        elif code in scaled_map and 0 <= val <= 10000:
            scaled[scaled_map[code]] = round(val / 100.0)
        i += 7

    merged = dict(scaled)
    merged.update(direct)
    return merged


def enrich_brother_supplies(
    ip: str,
    supplies: list[InkSupply],
    *,
    community: str = "public",
    low_ink_threshold: int = 20,
    snmp_port: int = 161,
    timeout: float = 1.5,
) -> list[InkSupply]:
    """Populate exact Brother ink/toner percentages from brInfoMaintenance when Printer-MIB reports -3."""
    try:
        raw = snmp_get(ip, OID_BROTHER_MAINTENANCE, community=community, port=snmp_port, timeout=timeout)
    except SnmpError:
        return supplies

    levels_by_color = parse_brother_maintenance_levels(raw if isinstance(raw, bytes) else None)
    if not levels_by_color:
        return supplies

    non_waste = [s for s in supplies if not s.is_waste_receptacle]
    if non_waste:
        for sup in non_waste:
            if sup.level is None and sup.color_key in levels_by_color:
                pct = levels_by_color[sup.color_key]
                sup.level = pct
                sup.raw_level = pct
                sup.max_capacity = 100
                sup.unit = "percent"
                sup.status = "critical" if pct <= 10 else ("low" if pct <= low_ink_threshold else "ok")
        return supplies

    # Fallback if Printer-MIB returned no rows at all
    default_slots = [
        ("Black Ink/Toner", "black", "#1f2937"),
        ("Cyan Ink/Toner", "cyan", "#06b6d4"),
        ("Magenta Ink/Toner", "magenta", "#ec4899"),
        ("Yellow Ink/Toner", "yellow", "#eab308"),
    ]
    built: list[InkSupply] = []
    for idx, (label, color_key, color_hex) in enumerate(default_slots, start=1):
        if color_key not in levels_by_color:
            continue
        pct = levels_by_color[color_key]
        built.append(
            InkSupply(
                index=idx,
                name=label,
                color_key=color_key,
                color_hex=color_hex,
                level=pct,
                raw_level=pct,
                max_capacity=100,
                unit="percent",
                status="critical" if pct <= 10 else ("low" if pct <= low_ink_threshold else "ok"),
                is_waste_receptacle=False,
            )
        )
    return built


def parse_epson_st2_maintenance_box(raw: bytes | None) -> int | None:
    """Parse Epson @BDC ST2 binary TLV response for tag 0x0D (Maintenance Box remaining %)."""
    if not isinstance(raw, bytes):
        return None
    marker = b"@BDC ST2\r\n"
    idx = raw.find(marker)
    if idx == -1:
        return None
    body_start = idx + len(marker)
    if body_start + 2 > len(raw):
        return None
    # 2-byte little-endian payload length precedes TLV records
    pos = body_start + 2
    while pos + 2 <= len(raw):
        tag = raw[pos]
        length = raw[pos + 1]
        val_start = pos + 2
        val_end = val_start + length
        if val_end > len(raw):
            break
        if tag == 0x0D and length == 1:
            pct = raw[val_start]
            if 0 <= pct <= 100:
                return pct
        pos = val_end
    return None


def enrich_epson_supplies(
    ip: str,
    supplies: list[InkSupply],
    *,
    community: str = "public",
    low_ink_threshold: int = 20,
    snmp_port: int = 161,
    timeout: float = 1.5,
) -> list[InkSupply]:
    """Append Epson Maintenance Box % from @BDC ST2 when standard Printer-MIB omits it."""
    if any(s.is_waste_receptacle for s in supplies):
        return supplies
    try:
        raw = snmp_get(ip, OID_EPSON_ST2, community=community, port=snmp_port, timeout=timeout)
    except SnmpError:
        return supplies
    pct = parse_epson_st2_maintenance_box(raw if isinstance(raw, bytes) else None)
    if pct is None:
        return supplies
    return [
        *supplies,
        InkSupply(
            index=len(supplies) + 1,
            name="Maintenance Box",
            color_key="maintenance",
            color_hex="#a78bfa",
            level=pct,
            raw_level=pct,
            max_capacity=100,
            unit="percent",
            status="critical" if pct <= 10 else ("low" if pct <= low_ink_threshold else "ok"),
            is_waste_receptacle=True,
        ),
    ]


def check_tcp_port(ip: str, port: int = 9100, timeout: float | None = None) -> bool:
    try:
        with socket.create_connection((ip, port), timeout=timeout or config.scan_timeout):
            return True
    except OSError:
        return False


def fetch_ink_levels(
    ip: str,
    community: str = "public",
    low_ink_threshold: int = 20,
    snmp_port: int = 161,
    timeout: float | None = None,
) -> list[InkSupply]:
    """Query RFC 3805 Printer-MIB supply & colorant tables to return live ink levels."""
    t = timeout or config.snmp_timeout
    try:
        descriptions = snmp_walk(ip, OID_SUPPLIES_DESCR, community=community, port=snmp_port, timeout=t)
    except SnmpError:
        return []

    if not descriptions:
        return []

    def safe_walk(base_oid: str) -> dict[str, Any]:
        try:
            return {_row_index(oid): val for oid, val in snmp_walk(ip, base_oid, community=community, port=snmp_port, timeout=t)}
        except SnmpError:
            return {}

    colorant_indices = safe_walk(OID_SUPPLIES_COLORANT_INDEX)
    supply_classes = safe_walk(OID_SUPPLIES_CLASS)
    supply_types = safe_walk(OID_SUPPLIES_TYPE)
    supply_units = safe_walk(OID_SUPPLIES_UNIT)
    max_capacities = safe_walk(OID_SUPPLIES_MAX_CAPACITY)
    levels = safe_walk(OID_SUPPLIES_LEVEL)
    colorants = safe_walk(OID_COLORANT_VALUE)

    # Map colorant row index (e.g. "1.2") and trailing index ("2") -> colorant string
    colorant_by_idx: dict[str, str] = {}
    for row_key, val in colorants.items():
        text = decode_snmp_text(val)
        if text:
            colorant_by_idx[row_key] = text
            colorant_by_idx[row_key.split(".")[-1]] = text

    supplies: list[InkSupply] = []
    for pos, (oid, raw_descr) in enumerate(descriptions, start=1):
        row = _row_index(oid)
        descr = decode_snmp_text(raw_descr) or f"Supply {pos}"

        supply_class = supply_classes.get(row)
        supply_type = supply_types.get(row)
        unit_code = supply_units.get(row)
        max_cap = max_capacities.get(row)
        raw_level = levels.get(row)
        c_idx = colorant_indices.get(row)

        colorant_text = None
        if isinstance(c_idx, int) and c_idx > 0:
            hr_prefix = row.split(".")[0] if "." in row else "1"
            colorant_text = colorant_by_idx.get(f"{hr_prefix}.{c_idx}") or colorant_by_idx.get(str(c_idx))

        is_waste = (
            supply_class == 4
            or supply_type in (4, 8, 32)
            or any(word in descr.lower() for word in ("maintenance", "waste", "absorber"))
        )

        color_key, color_hex = classify_supply_color(descr, colorant_text, is_waste=is_waste)

        percent: int | None = None
        status: SupplyStatus = "unknown"

        if isinstance(raw_level, int):
            if raw_level == -3:
                status = "ok_unknown_exact"
            elif raw_level == -2:
                status = "unknown"
            elif raw_level == -1:
                status = "unrestricted"
            elif raw_level >= 0:
                if isinstance(max_cap, int) and max_cap > 0:
                    percent = round(min(100.0, max(0.0, (raw_level / max_cap) * 100.0)))
                elif unit_code == 19 and raw_level <= 100:
                    percent = raw_level
                if percent is not None:
                    if percent <= 10:
                        status = "critical"
                    elif percent <= low_ink_threshold:
                        status = "low"
                    else:
                        status = "ok"

        supplies.append(
            InkSupply(
                index=pos,
                name=descr,
                color_key=color_key,
                color_hex=color_hex,
                level=percent,
                raw_level=raw_level if isinstance(raw_level, int) else None,
                max_capacity=max_cap if isinstance(max_cap, int) else None,
                unit=SUPPLY_UNIT_NAMES.get(unit_code, "percent") if isinstance(unit_code, int) else "percent",
                status=status,
                is_waste_receptacle=is_waste,
            )
        )

    return supplies


def probe_printer(
    ip: str,
    *,
    name: str | None = None,
    port: int = 9100,
    read_community: str = "public",
    write_community: str = "private",
    discovery_source: str = "manual",
    low_ink_threshold: int = 20,
    snmp_port: int = 161,
    timeout: float | None = None,
) -> PrinterRecord:
    """Probe a single printer via TCP 9100 and SNMP to collect full status & ink levels."""
    clean_ip = validate_ipv4(ip)
    t = timeout or config.snmp_timeout
    now_iso = utc_now_iso()

    tcp_up = check_tcp_port(clean_ip, port=port, timeout=min(t, 1.5))

    snmp_values: dict[str, Any] = {}
    snmp_up = False
    try:
        snmp_values = snmp_get_many(
            clean_ip,
            [
                OID_SYS_DESCR,
                OID_SYS_OBJECT_ID,
                OID_SYS_NAME,
                OID_SYS_UPTIME,
                OID_HR_DEVICE_DESCR,
                OID_HR_DEVICE_STATUS,
                OID_HR_PRINTER_STATUS,
                OID_PRT_SERIAL_NUMBER,
                OID_PRT_MARKER_LIFE_COUNT,
                OID_PRT_CONSOLE_TEXT,
            ],
            community=read_community,
            port=snmp_port,
            timeout=t,
        )
        snmp_up = any(v is not None for v in snmp_values.values())
    except SnmpError:
        snmp_up = False

    online = tcp_up or snmp_up
    sys_descr = decode_snmp_text(snmp_values.get(OID_SYS_DESCR))
    raw_sys_oid = snmp_values.get(OID_SYS_OBJECT_ID)
    sys_object_id = raw_sys_oid if isinstance(raw_sys_oid, str) else None
    hr_device_descr = decode_snmp_text(snmp_values.get(OID_HR_DEVICE_DESCR))
    sys_name = decode_snmp_text(snmp_values.get(OID_SYS_NAME))
    serial_number = decode_snmp_text(snmp_values.get(OID_PRT_SERIAL_NUMBER))
    console_text = decode_snmp_text(snmp_values.get(OID_PRT_CONSOLE_TEXT))

    raw_uptime = snmp_values.get(OID_SYS_UPTIME)
    uptime_seconds = int(raw_uptime // 100) if isinstance(raw_uptime, int) else None

    raw_pages = snmp_values.get(OID_PRT_MARKER_LIFE_COUNT)
    page_count = raw_pages if isinstance(raw_pages, int) and raw_pages >= 0 else None

    hr_dev = snmp_values.get(OID_HR_DEVICE_STATUS)
    hr_prt = snmp_values.get(OID_HR_PRINTER_STATUS)
    health = _classify_health(
        hr_dev if isinstance(hr_dev, int) else None,
        hr_prt if isinstance(hr_prt, int) else None,
        online=online,
    )

    vendor = detect_vendor(sys_object_id, hr_device_descr, name or sys_name, sys_descr)

    brother_model: str | None = None
    if snmp_up and vendor == "brother":
        try:
            devid_raw = snmp_get(clean_ip, OID_BROTHER_DEVID, community=read_community, port=snmp_port, timeout=t)
            brother_model = parse_brother_device_model(decode_snmp_text(devid_raw))
        except SnmpError:
            brother_model = None

    ink_levels = (
        fetch_ink_levels(
            clean_ip,
            community=read_community,
            low_ink_threshold=low_ink_threshold,
            snmp_port=snmp_port,
            timeout=t,
        )
        if snmp_up
        else []
    )
    if snmp_up and vendor == "brother":
        ink_levels = enrich_brother_supplies(
            clean_ip,
            ink_levels,
            community=read_community,
            low_ink_threshold=low_ink_threshold,
            snmp_port=snmp_port,
            timeout=t,
        )
    elif snmp_up and vendor == "epson":
        ink_levels = enrich_epson_supplies(
            clean_ip,
            ink_levels,
            community=read_community,
            low_ink_threshold=low_ink_threshold,
            snmp_port=snmp_port,
            timeout=t,
        )

    resolved_name = name or sys_name or brother_model or hr_device_descr or f"Printer ({clean_ip})"
    if brother_model:
        resolved_model = brother_model
    elif hr_device_descr and (not sys_descr or "built-in" in sys_descr.lower() or "print server" in sys_descr.lower()):
        resolved_model = hr_device_descr
    else:
        resolved_model = sys_descr or hr_device_descr or ("Network Printer (Port 9100)" if tcp_up else "Offline Printer")

    return PrinterRecord(
        ip=clean_ip,
        name=resolved_name,
        model=resolved_model,
        vendor=vendor,
        port=port,
        online=online,
        health=health,
        status_message=console_text or ("Ready" if health == "idle" else None),
        serial_number=serial_number or None,
        page_count=page_count,
        uptime_seconds=uptime_seconds,
        read_community=read_community,
        write_community=write_community,
        discovery_source=discovery_source,  # type: ignore[arg-type]
        is_demo=False,
        ink_levels=ink_levels,
        last_seen_at=now_iso if online else None,
        last_polled_at=now_iso,
    )


def refresh_printer_in_store(store: PrinterStore, ip: str) -> PrinterRecord | None:
    """Re-poll an existing printer and update its telemetry in the store."""
    existing = store.get_record(ip)
    if not existing:
        return None
    settings = store.get_settings()

    if existing.is_demo:
        existing.last_polled_at = utc_now_iso()
        existing.last_seen_at = existing.last_polled_at
        store.upsert_printer(existing, preserve_user_fields=False)
        return existing

    polled = probe_printer(
        existing.ip,
        name=existing.name,
        port=existing.port,
        read_community=existing.read_community,
        write_community=existing.write_community,
        discovery_source=existing.discovery_source,
        low_ink_threshold=settings.low_ink_threshold,
    )
    if not polled.online and existing.last_seen_at:
        polled.last_seen_at = existing.last_seen_at
    if not polled.online and existing.model and polled.model == "Offline Printer":
        polled.model = existing.model
    if not polled.online and existing.vendor != "other" and polled.vendor == "other":
        polled.vendor = existing.vendor
    store.upsert_printer(polled, preserve_user_fields=True)
    return store.get_record(ip)


def refresh_all_printers(store: PrinterStore) -> None:
    """Refresh all known printers in parallel."""
    printers = store.list_printers()
    if not printers:
        return
    with ThreadPoolExecutor(max_workers=min(16, len(printers))) as executor:
        list(executor.map(lambda p: refresh_printer_in_store(store, p.ip), printers))


# ---------------------------------------------------------------------------
# Maintenance Actions (Head Clean, Nozzle Check, SNMP Reboot)
# ---------------------------------------------------------------------------


def _send_raw_tcp(ip: str, payload: bytes, port: int = 9100, timeout: float | None = None) -> None:
    with socket.create_connection((ip, port), timeout=timeout or config.tcp_timeout) as sock:
        sock.settimeout(timeout or config.tcp_timeout)
        sock.sendall(payload)


def trigger_head_clean(
    ip: str,
    store: PrinterStore,
    *,
    mode: HeadCleanMode = "all",
    strength: HeadCleanStrength = "normal",
    port: int | None = None,
) -> ActionResponse:
    """Send raw TCP 9100 head cleaning command (Epson ESC/P2 or Brother PJL) with cooldown enforcement."""
    clean_ip = validate_ipv4(ip)
    existing = store.get_record(clean_ip)
    vendor: PrinterVendor = existing.vendor if existing else "epson"
    if existing and vendor == "other":
        vendor = detect_vendor(model=existing.model, name=existing.name)
    previous_iso = existing.last_head_clean_at if existing else None
    target_port = port or (existing.port if existing else 9100)

    acquired, cd = store.acquire_action_slot(clean_ip, "head_clean")
    if not acquired:
        msg = (
            f"Head cleaning cooldown active for {clean_ip}. "
            f"Wait {cd.remaining_seconds}s before running another cycle."
        )
        store.add_log("head_clean", "cooldown", msg, printer_ip=clean_ip)
        return ActionResponse(
            status="cooldown",
            action="head_clean",
            ip=clean_ip,
            message=msg,
            cooldown_remaining_seconds=cd.remaining_seconds,
            cooldown_total_seconds=cd.total_seconds,
            printer=store.get_printer(clean_ip),
        )

    # Safe simulated execution for demo printers
    if existing and existing.is_demo:
        updated = store.get_record(clean_ip)
        if updated:
            threshold = store.get_settings().low_ink_threshold
            for supply in updated.ink_levels:
                if supply.level is None:
                    continue
                if supply.is_waste_receptacle:
                    supply.level = max(0, supply.level - 1)
                elif mode == "all" or (mode == "black" and supply.color_key == "black") or (mode == "color" and supply.color_key != "black"):
                    supply.level = max(0, supply.level - 2)
                supply.status = "critical" if supply.level <= 10 else ("low" if supply.level <= threshold else "ok")
            updated.status_message = f"Head cleaning ({mode}, {strength}) cycle running..."
            updated.last_polled_at = utc_now_iso()
            store.upsert_printer(updated, preserve_user_fields=False)

        msg = f"[Simulated] Head cleaning ({mode}, {strength}) triggered on {clean_ip}. Cooldown active for {cd.total_seconds}s."
        store.add_log("head_clean", "success", msg, printer_ip=clean_ip)
        return ActionResponse(
            status="success",
            action="head_clean",
            ip=clean_ip,
            message=msg,
            cooldown_remaining_seconds=cd.remaining_seconds,
            cooldown_total_seconds=cd.total_seconds,
            printer=store.get_printer(clean_ip),
        )

    if vendor == "brother":
        payload = build_brother_head_clean_payload(mode=mode, strength=strength)
        protocol_label = f"Brother PJL {strength} purge ({mode})"
    elif vendor in PCL_LASER_VENDORS:
        payload = build_pcl_cleaning_page_payload(
            mode=mode,
            printer_name=existing.name if existing else clean_ip,
            ip=clean_ip,
        )
        protocol_label = (
            f"{vendor.title()} PJL soft engine reset"
            if mode == "color"
            else f"{vendor.title()} PCL5c {'black fuser' if mode == 'black' else 'CMYK drum & fuser'} cleaning sheet"
        )
    else:
        payload = build_head_clean_payload(mode=mode)
        protocol_label = f"Epson ESC/P2 head cleaning ({mode})"

    try:
        _send_raw_tcp(clean_ip, payload, port=target_port)
    except OSError as exc:
        store.rollback_action_slot(clean_ip, "head_clean", previous_iso)
        msg = f"Failed to send head clean command to {clean_ip}:{target_port}: {exc}"
        store.add_log("head_clean", "error", msg, printer_ip=clean_ip)
        return ActionResponse(
            status="error",
            action="head_clean",
            ip=clean_ip,
            message=msg,
            printer=store.get_printer(clean_ip),
        )

    msg = f"{protocol_label} sent to {clean_ip}:{target_port}. Cooldown active for {cd.total_seconds}s."
    store.add_log("head_clean", "success", msg, printer_ip=clean_ip)
    return ActionResponse(
        status="success",
        action="head_clean",
        ip=clean_ip,
        message=msg,
        cooldown_remaining_seconds=cd.remaining_seconds,
        cooldown_total_seconds=cd.total_seconds,
        printer=store.get_printer(clean_ip),
    )


def trigger_nozzle_check(
    ip: str,
    store: PrinterStore,
    *,
    port: int | None = None,
) -> ActionResponse:
    """Send raw TCP 9100 nozzle check / print quality check command (Epson ESC/P2 or Brother PJL)."""
    clean_ip = validate_ipv4(ip)
    existing = store.get_record(clean_ip)
    vendor: PrinterVendor = existing.vendor if existing else "epson"
    if existing and vendor == "other":
        vendor = detect_vendor(model=existing.model, name=existing.name)
    previous_iso = existing.last_nozzle_check_at if existing else None
    target_port = port or (existing.port if existing else 9100)

    acquired, cd = store.acquire_action_slot(clean_ip, "nozzle_check")
    if not acquired:
        msg = f"Nozzle check cooldown active for {clean_ip}. Wait {cd.remaining_seconds}s."
        store.add_log("nozzle_check", "cooldown", msg, printer_ip=clean_ip)
        return ActionResponse(
            status="cooldown",
            action="nozzle_check",
            ip=clean_ip,
            message=msg,
            cooldown_remaining_seconds=cd.remaining_seconds,
            cooldown_total_seconds=cd.total_seconds,
            printer=store.get_printer(clean_ip),
        )

    if existing and existing.is_demo:
        updated = store.get_record(clean_ip)
        if updated:
            if updated.page_count is not None:
                updated.page_count += 1
            updated.status_message = "Printing nozzle check pattern..."
            updated.last_polled_at = utc_now_iso()
            store.upsert_printer(updated, preserve_user_fields=False)
        msg = f"[Simulated] Nozzle check pattern sent to {clean_ip}."
        store.add_log("nozzle_check", "success", msg, printer_ip=clean_ip)
        return ActionResponse(
            status="success",
            action="nozzle_check",
            ip=clean_ip,
            message=msg,
            cooldown_remaining_seconds=cd.remaining_seconds,
            cooldown_total_seconds=cd.total_seconds,
            printer=store.get_printer(clean_ip),
        )

    if vendor == "brother":
        payload = build_brother_nozzle_check_payload()
        protocol_label = "Brother Print Quality Check (PINCHKPRINT)"
    elif vendor in PCL_LASER_VENDORS:
        payload = build_pcl_color_test_page_payload(
            printer_name=existing.name if existing else clean_ip,
            model=existing.model if existing else f"{vendor.title()} Printer",
            ip=clean_ip,
        )
        protocol_label = f"{vendor.title()} PCL5c CMYK diagnostic test page"
    else:
        payload = build_nozzle_check_payload()
        protocol_label = "Epson nozzle check pattern"

    try:
        _send_raw_tcp(clean_ip, payload, port=target_port)
    except OSError as exc:
        store.rollback_action_slot(clean_ip, "nozzle_check", previous_iso)
        msg = f"Failed to send nozzle check command to {clean_ip}:{target_port}: {exc}"
        store.add_log("nozzle_check", "error", msg, printer_ip=clean_ip)
        return ActionResponse(
            status="error",
            action="nozzle_check",
            ip=clean_ip,
            message=msg,
            printer=store.get_printer(clean_ip),
        )

    msg = f"{protocol_label} sent to {clean_ip}:{target_port}."
    store.add_log("nozzle_check", "success", msg, printer_ip=clean_ip)
    return ActionResponse(
        status="success",
        action="nozzle_check",
        ip=clean_ip,
        message=msg,
        cooldown_remaining_seconds=cd.remaining_seconds,
        cooldown_total_seconds=cd.total_seconds,
        printer=store.get_printer(clean_ip),
    )


def trigger_snmp_reboot(
    ip: str,
    store: PrinterStore,
    *,
    community: str | None = None,
    reset_type: RebootMode = "cold",
    snmp_port: int = 161,
) -> ActionResponse:
    """Trigger a printer reboot via RFC 3805 prtGeneralReset SNMP SET with cooldown enforcement."""
    clean_ip = validate_ipv4(ip)
    existing = store.get_record(clean_ip)
    previous_iso = existing.last_reboot_at if existing else None
    settings = store.get_settings()
    write_community = community or (existing.write_community if existing else settings.snmp_write_community)
    reset_val = RESET_POWER_CYCLE if reset_type == "cold" else RESET_NVRAM

    acquired, cd = store.acquire_action_slot(clean_ip, "reboot")
    if not acquired:
        msg = f"Reboot cooldown active for {clean_ip}. Wait {cd.remaining_seconds}s before rebooting again."
        store.add_log("reboot", "cooldown", msg, printer_ip=clean_ip)
        return ActionResponse(
            status="cooldown",
            action="reboot",
            ip=clean_ip,
            message=msg,
            cooldown_remaining_seconds=cd.remaining_seconds,
            cooldown_total_seconds=cd.total_seconds,
            printer=store.get_printer(clean_ip),
        )

    if existing and existing.is_demo:
        updated = store.get_record(clean_ip)
        if updated:
            updated.health = "warmup"
            updated.status_message = f"Rebooting ({reset_type})..."
            updated.uptime_seconds = 0
            updated.last_polled_at = utc_now_iso()
            store.upsert_printer(updated, preserve_user_fields=False)
        msg = f"[Simulated] SNMP {reset_type} reboot sent to {clean_ip}."
        store.add_log("reboot", "success", msg, printer_ip=clean_ip)
        return ActionResponse(
            status="success",
            action="reboot",
            ip=clean_ip,
            message=msg,
            cooldown_remaining_seconds=cd.remaining_seconds,
            cooldown_total_seconds=cd.total_seconds,
            printer=store.get_printer(clean_ip),
        )

    last_err: Exception | None = None
    succeeded = False
    for snmp_ver in (SNMP_V1, SNMP_V2C):
        try:
            snmp_set_int(
                clean_ip,
                OID_PRT_GENERAL_RESET,
                reset_val,
                community=write_community,
                port=snmp_port,
                timeout=2.0,
                retries=0,
                version=snmp_ver,
            )
            succeeded = True
            break
        except SnmpProtocolError as exc:
            # Authorization / read-only / noSuchName: try v2c once in case agent rejects v1 writes
            last_err = exc
        except (SnmpTimeoutError, SnmpError) as exc:
            last_err = exc
            break

    if not succeeded:
        store.rollback_action_slot(clean_ip, "reboot", previous_iso)
        read_community = existing.read_community if existing else settings.snmp_read_community
        if isinstance(last_err, SnmpTimeoutError) and write_community != read_community:
            # Diagnose whether SNMP is reachable on read_community (common when 'private' isn't configured)
            try:
                probe_val = snmp_get(
                    clean_ip, OID_PRT_GENERAL_RESET, community=read_community, port=snmp_port, timeout=1.2
                )
            except SnmpError:
                probe_val = None
            if probe_val is not None:
                msg = (
                    f"SNMP reboot rejected by {clean_ip}: write community '{write_community}' is not configured "
                    f"(SNMP is currently Read-Only on '{read_community}'). Enable SNMPv1/v2c Read/Write in the "
                    f"printer's Web Config (https://{clean_ip}) and set the Read/Write community name."
                )
            else:
                msg = (
                    f"SNMP reboot failed on {clean_ip} (community '{write_community}'): {last_err}. "
                    "Verify SNMP Read/Write is enabled in the printer's Web Config."
                )
        elif isinstance(last_err, SnmpProtocolError):
            msg = (
                f"SNMP reboot rejected by {clean_ip} ({last_err}): community '{write_community}' has Read-Only "
                f"access or this firmware blocks SNMP prtGeneralReset writes. Enable SNMPv1/v2c Read/Write in "
                f"Web Config (https://{clean_ip})."
            )
        else:
            msg = (
                f"SNMP reboot failed on {clean_ip} (community '{write_community}'): {last_err}. "
                "Verify SNMP Read/Write is enabled in the printer's Web Config."
            )
        store.add_log("reboot", "error", msg, printer_ip=clean_ip)
        return ActionResponse(
            status="error",
            action="reboot",
            ip=clean_ip,
            message=msg,
            printer=store.get_printer(clean_ip),
        )

    msg = f"SNMP {reset_type} reboot command accepted by {clean_ip}. Printer will restart shortly."
    store.add_log("reboot", "success", msg, printer_ip=clean_ip)
    return ActionResponse(
        status="success",
        action="reboot",
        ip=clean_ip,
        message=msg,
        cooldown_remaining_seconds=cd.remaining_seconds,
        cooldown_total_seconds=cd.total_seconds,
        printer=store.get_printer(clean_ip),
    )
