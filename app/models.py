"""Pydantic models for API requests, responses, and persisted state."""

from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, Field, field_validator
import ipaddress


SupplyStatus = Literal["ok", "low", "critical", "unknown", "ok_unknown_exact", "unrestricted"]
PrinterHealth = Literal["idle", "printing", "warmup", "warning", "error", "offline", "unknown"]
PrinterVendor = Literal["epson", "brother", "canon", "xerox", "hp", "ricoh", "kyocera", "other"]
HeadCleanMode = Literal["all", "black", "color"]
HeadCleanStrength = Literal["normal", "strong", "strongest"]
RebootMode = Literal["cold", "warm"]
ActionStatus = Literal["success", "error", "cooldown"]


class InkSupply(BaseModel):
    index: int
    name: str
    color_key: str = "other"
    color_hex: str = "#64748b"
    level: int | None = None  # 0..100 percentage when known
    raw_level: int | None = None
    max_capacity: int | None = None
    unit: str = "percent"
    status: SupplyStatus = "unknown"
    is_waste_receptacle: bool = False


class CooldownStatus(BaseModel):
    action: Literal["head_clean", "nozzle_check", "reboot"]
    active: bool = False
    remaining_seconds: int = 0
    total_seconds: int = 0
    last_triggered_at: str | None = None


class PrinterRecord(BaseModel):
    ip: str
    name: str
    model: str = "Network Printer"
    vendor: PrinterVendor = "other"
    port: int = 9100
    online: bool = True
    health: PrinterHealth = "unknown"
    status_message: str | None = None
    serial_number: str | None = None
    page_count: int | None = None
    uptime_seconds: int | None = None
    read_community: str = "public"
    write_community: str = "private"
    discovery_source: Literal["mdns", "subnet", "manual", "demo"] = "mdns"
    is_demo: bool = False
    pinned: bool = False
    ink_levels: list[InkSupply] = Field(default_factory=list)
    last_seen_at: str | None = None
    last_polled_at: str | None = None
    last_head_clean_at: str | None = None
    last_nozzle_check_at: str | None = None
    last_reboot_at: str | None = None
    head_clean_timestamps: list[float] = Field(default_factory=list)


class PrinterResponse(BaseModel):
    ip: str
    name: str
    model: str
    vendor: PrinterVendor = "other"
    supports_head_clean: bool = False
    port: int
    online: bool
    health: PrinterHealth
    status_message: str | None = None
    serial_number: str | None = None
    page_count: int | None = None
    uptime_seconds: int | None = None
    read_community: str
    write_community: str
    discovery_source: Literal["mdns", "subnet", "manual", "demo"]
    is_demo: bool
    pinned: bool
    ink_levels: list[InkSupply]
    has_low_ink: bool = False
    lowest_ink_percent: int | None = None
    last_seen_at: str | None = None
    last_polled_at: str | None = None
    head_clean_count_24h: int = 0
    cooldowns: dict[str, CooldownStatus]


class PrinterCreateRequest(BaseModel):
    ip: str
    name: str | None = None
    port: int = Field(default=9100, ge=1, le=65535)
    read_community: str = Field(default="public", min_length=1, max_length=64)
    write_community: str = Field(default="private", min_length=1, max_length=64)

    @field_validator("ip")
    @classmethod
    def validate_ip(cls, value: str) -> str:
        cleaned = value.strip()
        try:
            addr = ipaddress.IPv4Address(cleaned)
        except ValueError as exc:
            raise ValueError("Invalid IPv4 address") from exc
        return str(addr)


class PrinterUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    port: int | None = Field(default=None, ge=1, le=65535)
    read_community: str | None = Field(default=None, min_length=1, max_length=64)
    write_community: str | None = Field(default=None, min_length=1, max_length=64)
    pinned: bool | None = None


class DiscoverRequest(BaseModel):
    subnet: str | None = None
    read_community: str | None = None


class HeadCleanRequest(BaseModel):
    mode: HeadCleanMode = "all"
    strength: HeadCleanStrength = "normal"


class RebootRequest(BaseModel):
    community: str | None = None
    reset_type: RebootMode = "cold"


class ActionResponse(BaseModel):
    status: ActionStatus
    action: str
    ip: str
    message: str
    cooldown_remaining_seconds: int = 0
    cooldown_total_seconds: int = 0
    printer: PrinterResponse | None = None


class ActivityLogEntry(BaseModel):
    id: str
    timestamp: str
    action: str
    status: ActionStatus
    printer_ip: str | None = None
    printer_name: str | None = None
    message: str


class RuntimeSettings(BaseModel):
    head_clean_cooldown_seconds: int = Field(default=600, ge=0, le=86400)
    nozzle_check_cooldown_seconds: int = Field(default=60, ge=0, le=3600)
    reboot_cooldown_seconds: int = Field(default=120, ge=0, le=3600)
    low_ink_threshold: int = Field(default=20, ge=1, le=90)
    snmp_read_community: str = Field(default="public", min_length=1, max_length=64)
    snmp_write_community: str = Field(default="private", min_length=1, max_length=64)
    auto_refresh_seconds: int = Field(default=60, ge=0, le=3600)
    saved_subnets: list[str] = Field(default_factory=list)


class SettingsResponse(RuntimeSettings):
    auth_enabled: bool = False


class AuthStatusResponse(BaseModel):
    auth_enabled: bool
    authenticated: bool


class LoginRequest(BaseModel):
    password: str


class LoginResponse(BaseModel):
    token: str
    expires_in: int


PaperSize = Literal["a4", "letter"]
ColorMode = Literal["color", "monochrome"]
DuplexMode = Literal["one-sided", "two-sided-long-edge", "two-sided-short-edge"]
FitMode = Literal["fit", "fill"]


class PrintTextRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=500_000)
    title: str = Field(default="Quick Note", max_length=120)
    copies: int = Field(default=1, ge=1, le=50)
    color_mode: ColorMode = "monochrome"
    paper_size: PaperSize = "a4"
    sides: DuplexMode = "one-sided"


class PrinterCapabilitiesResponse(BaseModel):
    ip: str
    ipp_url: str | None = None
    document_formats: list[str] = Field(default_factory=list)
    sides_supported: list[str] = Field(default_factory=list)
    color_supported: bool = True
    default_media: str = "iso_a4_210x297mm"
    max_copies: int = 99
    supports_direct_pdf: bool = False
    supports_pwg_raster: bool = False
    supports_pcl: bool = False


class PrintJobResponse(BaseModel):
    status: Literal["success", "error"]
    ip: str
    filename: str
    pages: int = 0
    copies: int = 1
    transport: str = ""
    document_format: str = ""
    job_id: int | None = None
    message: str
    printer: PrinterResponse | None = None
