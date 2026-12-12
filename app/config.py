"""Application configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _env_int(name: str, default: int, minimum: int = 0) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return max(minimum, int(raw))
    except ValueError:
        return default


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_list(name: str) -> tuple[str, ...]:
    raw = os.getenv(name, "")
    if not raw.strip():
        return ()
    return tuple(part.strip() for part in raw.replace(";", ",").split(",") if part.strip())


@dataclass(frozen=True)
class AppConfig:
    host: str = os.getenv("HOST", "0.0.0.0")
    port: int = _env_int("PORT", 8085, minimum=1)
    data_dir: Path = Path(os.getenv("DATA_DIR", str(Path(__file__).resolve().parent.parent / "data")))
    discover_on_startup: bool = _env_bool("DISCOVER_ON_STARTUP", True)
    mdns_timeout: float = float(os.getenv("MDNS_TIMEOUT", "3.0"))
    snmp_read_community: str = os.getenv("SNMP_READ_COMMUNITY", "public")
    snmp_write_community: str = os.getenv("SNMP_WRITE_COMMUNITY", "private")
    snmp_timeout: float = float(os.getenv("SNMP_TIMEOUT", "1.5"))
    tcp_timeout: float = float(os.getenv("TCP_TIMEOUT", "5.0"))
    scan_timeout: float = float(os.getenv("SCAN_TIMEOUT", "0.6"))
    head_clean_cooldown_seconds: int = _env_int("HEAD_CLEAN_COOLDOWN_SECONDS", 600, minimum=0)
    nozzle_check_cooldown_seconds: int = _env_int("NOZZLE_CHECK_COOLDOWN_SECONDS", 60, minimum=0)
    reboot_cooldown_seconds: int = _env_int("REBOOT_COOLDOWN_SECONDS", 120, minimum=0)
    low_ink_threshold: int = _env_int("LOW_INK_THRESHOLD", 20, minimum=1)
    dashboard_password: str = os.getenv("DASHBOARD_PASSWORD", "")
    auth_secret: str = os.getenv("AUTH_SECRET", "")
    demo_mode: bool = _env_bool("DEMO_MODE", False)
    max_subnet_hosts: int = _env_int("MAX_SUBNET_HOSTS", 4094, minimum=1)
    auto_scan_subnets: tuple[str, ...] = _env_list("AUTO_SCAN_SUBNETS")
    daily_head_clean_enabled: bool = _env_bool("DAILY_HEAD_CLEAN_ENABLED", False)
    daily_head_clean_time: str = os.getenv("DAILY_HEAD_CLEAN_TIME", "08:00")
    daily_head_clean_utc_offset: int = int(os.getenv("DAILY_HEAD_CLEAN_UTC_OFFSET", "0") or "0")


config = AppConfig()
