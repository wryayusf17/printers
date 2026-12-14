"""Thread-safe persistent state store for printers, cooldowns, logs, and settings."""

from __future__ import annotations

import json
import os
import re
import shutil
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from app.config import config
from app.models import (
    ActionStatus,
    ActivityLogEntry,
    AutomationRunStatus,
    CooldownStatus,
    DailyHeadCleanSchedule,
    DailyHeadCleanState,
    InkSupply,
    PrinterRecord,
    PrinterResponse,
    RuntimeSettings,
    ScheduledPrintFile,
    ScheduledPrintJob,
    ScheduledPrintJobUpsertRequest,
)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_iso_epoch(ts: str | None) -> float | None:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except ValueError:
        return None


class PrinterStore:
    """Manages printers, cooldown locks, activity logs, and runtime settings."""

    MAX_LOGS = 200
    MAX_FILES_PER_PRINT_JOB = 10

    def __init__(self, state_file: Path | None = None):
        self.state_file = state_file or (config.data_dir / "state.json")
        self.scheduled_files_dir = self.state_file.parent / "scheduled_files"
        self._lock = threading.RLock()
        self._printers: dict[str, PrinterRecord] = {}
        self._logs: list[ActivityLogEntry] = []
        self._print_jobs: dict[str, ScheduledPrintJob] = {}
        self._settings = RuntimeSettings(
            head_clean_cooldown_seconds=config.head_clean_cooldown_seconds,
            nozzle_check_cooldown_seconds=config.nozzle_check_cooldown_seconds,
            reboot_cooldown_seconds=config.reboot_cooldown_seconds,
            low_ink_threshold=config.low_ink_threshold,
            snmp_read_community=config.snmp_read_community,
            snmp_write_community=config.snmp_write_community,
            saved_subnets=list(config.auto_scan_subnets),
        )
        self._automation = DailyHeadCleanState(
            schedule=DailyHeadCleanSchedule(
                enabled=config.daily_head_clean_enabled,
                time=config.daily_head_clean_time,
                utc_offset_minutes=config.daily_head_clean_utc_offset,
            )
        )
        self._load()
        if config.auto_scan_subnets:
            merged = list(self._settings.saved_subnets)
            changed = False
            for cidr in config.auto_scan_subnets:
                if cidr not in merged:
                    merged.append(cidr)
                    changed = True
            if changed:
                self._settings.saved_subnets = merged
                self._save()

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------

    def _load(self) -> None:
        if not self.state_file.exists():
            return
        try:
            raw = json.loads(self.state_file.read_text(encoding="utf-8"))
        except Exception:
            return
        with self._lock:
            if isinstance(raw.get("settings"), dict):
                try:
                    self._settings = RuntimeSettings(**raw["settings"])
                except Exception:
                    pass
            if isinstance(raw.get("automation"), dict):
                try:
                    loaded_auto = DailyHeadCleanState(**raw["automation"])
                    if loaded_auto.last_run_date and not loaded_auto.last_run_slots:
                        loaded_auto.last_run_slots = [
                            f"{loaded_auto.last_run_date}@{loaded_auto.schedule.time}"
                        ]
                    self._automation = loaded_auto
                except Exception:
                    pass
            for ip, item in raw.get("printers", {}).items():
                try:
                    rec = PrinterRecord(**item)
                    if rec.vendor == "other":
                        rec.vendor = self._infer_vendor(rec.model, rec.name)
                    self._printers[ip] = rec
                except Exception:
                    continue
            for entry in raw.get("logs", []):
                try:
                    self._logs.append(ActivityLogEntry(**entry))
                except Exception:
                    continue
            self._logs = self._logs[: self.MAX_LOGS]
            for raw_job in raw.get("print_jobs", []):
                try:
                    job = ScheduledPrintJob(**raw_job)
                    self._print_jobs[job.id] = job
                except Exception:
                    continue

    def _save(self) -> None:
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "settings": self._settings.model_dump(),
            "automation": self._automation.model_dump(),
            "print_jobs": [job.model_dump() for job in self._print_jobs.values()],
            "printers": {ip: p.model_dump() for ip, p in self._printers.items()},
            "logs": [entry.model_dump() for entry in self._logs[: self.MAX_LOGS]],
        }
        tmp_path = self.state_file.with_suffix(".tmp")
        tmp_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        os.replace(tmp_path, self.state_file)

    # ------------------------------------------------------------------
    # Settings
    # ------------------------------------------------------------------

    def get_settings(self) -> RuntimeSettings:
        with self._lock:
            return self._settings.model_copy(deep=True)

    def update_settings(self, new_settings: RuntimeSettings) -> RuntimeSettings:
        with self._lock:
            self._settings = new_settings.model_copy(deep=True)
            self._save()
            return self._settings.model_copy(deep=True)

    # ------------------------------------------------------------------
    # Scheduled Automation State
    # ------------------------------------------------------------------

    def get_automation_state(self) -> DailyHeadCleanState:
        with self._lock:
            return self._automation.model_copy(deep=True)

    def update_daily_clean_schedule(self, schedule: DailyHeadCleanSchedule) -> DailyHeadCleanState:
        with self._lock:
            self._automation.schedule = schedule.model_copy(deep=True)
            self._save()
            return self._automation.model_copy(deep=True)

    def set_daily_clean_enabled(self, enabled: bool) -> DailyHeadCleanState:
        with self._lock:
            self._automation.schedule.enabled = enabled
            self._save()
            return self._automation.model_copy(deep=True)

    def record_daily_clean_run(
        self,
        *,
        run_date: str | None,
        run_slot: str | None = None,
        status: AutomationRunStatus,
        summary: str,
        total: int,
        succeeded: int,
        failed: int,
        skipped: int,
        run_at: str | None = None,
    ) -> DailyHeadCleanState:
        with self._lock:
            if run_date is not None:
                self._automation.last_run_date = run_date
            if run_slot is not None:
                slots = [s for s in self._automation.last_run_slots if s != run_slot]
                slots.append(run_slot)
                self._automation.last_run_slots = slots[-30:]
            self._automation.last_run_at = run_at or utc_now_iso()
            self._automation.last_run_status = status
            self._automation.last_run_summary = summary
            self._automation.last_run_total = total
            self._automation.last_run_succeeded = succeeded
            self._automation.last_run_failed = failed
            self._automation.last_run_skipped = skipped
            self._save()
            return self._automation.model_copy(deep=True)

    # ------------------------------------------------------------------
    # Scheduled Print Jobs & Persistent Attached Files
    # ------------------------------------------------------------------

    def list_print_jobs(self) -> list[ScheduledPrintJob]:
        with self._lock:
            jobs = sorted(
                self._print_jobs.values(),
                key=lambda j: (not j.enabled, j.created_at),
            )
            return [j.model_copy(deep=True) for j in jobs]

    def get_print_job(self, job_id: str) -> ScheduledPrintJob | None:
        with self._lock:
            job = self._print_jobs.get(job_id)
            return job.model_copy(deep=True) if job else None

    def create_print_job(self, req: ScheduledPrintJobUpsertRequest) -> ScheduledPrintJob:
        with self._lock:
            now_iso = utc_now_iso()
            job = ScheduledPrintJob(
                id=uuid.uuid4().hex[:12],
                name=req.name,
                enabled=req.enabled,
                frequency=req.frequency,
                times=list(req.times),
                days_of_week=list(req.days_of_week),
                utc_offset_minutes=req.utc_offset_minutes,
                target_ips=list(req.target_ips),
                copies=req.copies,
                color_mode=req.color_mode,
                paper_size=req.paper_size,
                sides=req.sides,
                page_range=req.page_range.strip() if req.page_range and req.page_range.strip() else None,
                fit_mode=req.fit_mode,
                files=[],
                created_at=now_iso,
                updated_at=now_iso,
            )
            self._print_jobs[job.id] = job
            self._save()
            return job.model_copy(deep=True)

    def update_print_job(
        self, job_id: str, req: ScheduledPrintJobUpsertRequest
    ) -> ScheduledPrintJob | None:
        with self._lock:
            existing = self._print_jobs.get(job_id)
            if not existing:
                return None
            updated = existing.model_copy(
                update={
                    "name": req.name,
                    "enabled": req.enabled,
                    "frequency": req.frequency,
                    "times": list(req.times),
                    "days_of_week": list(req.days_of_week),
                    "utc_offset_minutes": req.utc_offset_minutes,
                    "target_ips": list(req.target_ips),
                    "copies": req.copies,
                    "color_mode": req.color_mode,
                    "paper_size": req.paper_size,
                    "sides": req.sides,
                    "page_range": req.page_range.strip()
                    if req.page_range and req.page_range.strip()
                    else None,
                    "fit_mode": req.fit_mode,
                    "updated_at": utc_now_iso(),
                }
            )
            self._print_jobs[job_id] = updated
            self._save()
            return updated.model_copy(deep=True)

    def set_print_job_enabled(self, job_id: str, enabled: bool) -> ScheduledPrintJob | None:
        with self._lock:
            existing = self._print_jobs.get(job_id)
            if not existing:
                return None
            existing.enabled = enabled
            existing.updated_at = utc_now_iso()
            self._save()
            return existing.model_copy(deep=True)

    def get_print_job_file_path(self, job_id: str, stored_name: str) -> Path:
        safe_job = re.sub(r"[^a-zA-Z0-9_-]", "", job_id)
        safe_file = Path(stored_name).name
        return self.scheduled_files_dir / safe_job / safe_file

    def add_print_job_file(
        self, job_id: str, filename: str, content: bytes
    ) -> tuple[ScheduledPrintJob, ScheduledPrintFile]:
        with self._lock:
            job = self._print_jobs.get(job_id)
            if not job:
                raise KeyError(f"Scheduled print job '{job_id}' not found")
            if len(job.files) >= self.MAX_FILES_PER_PRINT_JOB:
                raise ValueError(
                    f"Maximum of {self.MAX_FILES_PER_PRINT_JOB} files per print schedule reached."
                )
            safe_display = Path(filename or "document").name
            file_id = uuid.uuid4().hex[:10]
            ext = re.sub(r"[^a-zA-Z0-9.]", "", Path(safe_display).suffix.lower())[:12]
            stored_name = f"{file_id}{ext}"
            dest_path = self.get_print_job_file_path(job_id, stored_name)
            dest_path.parent.mkdir(parents=True, exist_ok=True)
            dest_path.write_bytes(content)

            meta = ScheduledPrintFile(
                id=file_id,
                filename=safe_display,
                stored_name=stored_name,
                size_bytes=len(content),
                uploaded_at=utc_now_iso(),
            )
            job.files.append(meta)
            job.updated_at = utc_now_iso()
            self._save()
            return job.model_copy(deep=True), meta.model_copy(deep=True)

    def remove_print_job_file(self, job_id: str, file_id: str) -> ScheduledPrintJob | None:
        with self._lock:
            job = self._print_jobs.get(job_id)
            if not job:
                return None
            target = next((f for f in job.files if f.id == file_id), None)
            if not target:
                return None
            file_path = self.get_print_job_file_path(job_id, target.stored_name)
            try:
                if file_path.is_file():
                    file_path.unlink()
            except OSError:
                pass
            job.files = [f for f in job.files if f.id != file_id]
            job.updated_at = utc_now_iso()
            self._save()
            return job.model_copy(deep=True)

    def delete_print_job(self, job_id: str) -> bool:
        with self._lock:
            if job_id not in self._print_jobs:
                return False
            del self._print_jobs[job_id]
            safe_job = re.sub(r"[^a-zA-Z0-9_-]", "", job_id)
            job_dir = self.scheduled_files_dir / safe_job
            try:
                if job_dir.exists():
                    shutil.rmtree(job_dir, ignore_errors=True)
            except OSError:
                pass
            self._save()
            return True

    def record_print_job_run(
        self,
        job_id: str,
        *,
        run_slot: str | None = None,
        status: AutomationRunStatus,
        summary: str,
        run_at: str | None = None,
    ) -> ScheduledPrintJob | None:
        with self._lock:
            job = self._print_jobs.get(job_id)
            if not job:
                return None
            if run_slot is not None:
                slots = [s for s in job.last_run_slots if s != run_slot]
                slots.append(run_slot)
                job.last_run_slots = slots[-30:]
            job.last_run_at = run_at or utc_now_iso()
            job.last_run_status = status
            job.last_run_summary = summary
            self._save()
            return job.model_copy(deep=True)

    # ------------------------------------------------------------------
    # Cooldown calculation & atomic acquisition
    # ------------------------------------------------------------------

    def _cooldown_duration(self, action: Literal["head_clean", "nozzle_check", "reboot"]) -> int:
        if action == "head_clean":
            return self._settings.head_clean_cooldown_seconds
        if action == "nozzle_check":
            return self._settings.nozzle_check_cooldown_seconds
        return self._settings.reboot_cooldown_seconds

    def _last_action_iso(
        self, printer: PrinterRecord, action: Literal["head_clean", "nozzle_check", "reboot"]
    ) -> str | None:
        if action == "head_clean":
            return printer.last_head_clean_at
        if action == "nozzle_check":
            return printer.last_nozzle_check_at
        return printer.last_reboot_at

    def compute_cooldown(
        self,
        printer: PrinterRecord,
        action: Literal["head_clean", "nozzle_check", "reboot"],
        now: float | None = None,
    ) -> CooldownStatus:
        total = self._cooldown_duration(action)
        last_iso = self._last_action_iso(printer, action)
        if total <= 0 or not last_iso:
            return CooldownStatus(
                action=action,
                active=False,
                remaining_seconds=0,
                total_seconds=total,
                last_triggered_at=last_iso,
            )
        last_epoch = _parse_iso_epoch(last_iso)
        if last_epoch is None:
            return CooldownStatus(
                action=action,
                active=False,
                remaining_seconds=0,
                total_seconds=total,
                last_triggered_at=last_iso,
            )
        now_ts = now if now is not None else time.time()
        elapsed = now_ts - last_epoch
        remaining = max(0, int(round(total - elapsed)))
        return CooldownStatus(
            action=action,
            active=remaining > 0,
            remaining_seconds=remaining,
            total_seconds=total,
            last_triggered_at=last_iso,
        )

    def check_cooldown(
        self, ip: str, action: Literal["head_clean", "nozzle_check", "reboot"]
    ) -> CooldownStatus:
        with self._lock:
            printer = self._printers.get(ip)
            if not printer:
                total = self._cooldown_duration(action)
                return CooldownStatus(action=action, active=False, remaining_seconds=0, total_seconds=total)
            return self.compute_cooldown(printer, action)

    def acquire_action_slot(
        self, ip: str, action: Literal["head_clean", "nozzle_check", "reboot"]
    ) -> tuple[bool, CooldownStatus]:
        """Atomically verify cooldown is clear and reserve the action timestamp.

        Returns (acquired, cooldown_status). If hardware send fails, call
        `rollback_action_slot` so failed commands don't lock the user out.
        """
        with self._lock:
            printer = self._printers.get(ip)
            if printer is None:
                printer = PrinterRecord(
                    ip=ip,
                    name=f"Printer ({ip})",
                    read_community=self._settings.snmp_read_community,
                    write_community=self._settings.snmp_write_community,
                    discovery_source="manual",
                )
                self._printers[ip] = printer

            now_ts = time.time()
            status = self.compute_cooldown(printer, action, now=now_ts)
            if status.active:
                return False, status

            now_iso = utc_now_iso()
            if action == "head_clean":
                printer.last_head_clean_at = now_iso
                cutoff = now_ts - 86400
                printer.head_clean_timestamps = [t for t in printer.head_clean_timestamps if t >= cutoff]
                printer.head_clean_timestamps.append(now_ts)
            elif action == "nozzle_check":
                printer.last_nozzle_check_at = now_iso
            elif action == "reboot":
                printer.last_reboot_at = now_iso

            self._save()
            new_status = self.compute_cooldown(printer, action, now=now_ts)
            return True, new_status

    def rollback_action_slot(
        self,
        ip: str,
        action: Literal["head_clean", "nozzle_check", "reboot"],
        previous_iso: str | None,
    ) -> None:
        """Restore previous cooldown timestamp if an action failed to transmit."""
        with self._lock:
            printer = self._printers.get(ip)
            if not printer:
                return
            if action == "head_clean":
                printer.last_head_clean_at = previous_iso
                if printer.head_clean_timestamps:
                    printer.head_clean_timestamps.pop()
            elif action == "nozzle_check":
                printer.last_nozzle_check_at = previous_iso
            elif action == "reboot":
                printer.last_reboot_at = previous_iso
            self._save()

    # ------------------------------------------------------------------
    # Printer CRUD & serialization
    # ------------------------------------------------------------------

    def to_response(self, printer: PrinterRecord) -> PrinterResponse:
        now_ts = time.time()
        threshold = self._settings.low_ink_threshold
        known_levels = [
            s.level
            for s in printer.ink_levels
            if s.level is not None and not s.is_waste_receptacle
        ]
        lowest_ink = min(known_levels) if known_levels else None
        has_low_ink = any(
            (s.level is not None and s.level <= threshold) or s.status in ("low", "critical")
            for s in printer.ink_levels
        )
        cutoff = now_ts - 86400
        clean_24h = sum(1 for ts in printer.head_clean_timestamps if ts >= cutoff)

        cooldowns = {
            "head_clean": self.compute_cooldown(printer, "head_clean", now=now_ts),
            "nozzle_check": self.compute_cooldown(printer, "nozzle_check", now=now_ts),
            "reboot": self.compute_cooldown(printer, "reboot", now=now_ts),
        }

        return PrinterResponse(
            ip=printer.ip,
            name=printer.name,
            model=printer.model,
            vendor=printer.vendor,
            supports_head_clean=(printer.vendor in ("epson", "brother", "canon", "xerox", "hp", "ricoh", "kyocera")),
            port=printer.port,
            online=printer.online,
            health=printer.health,
            status_message=printer.status_message,
            serial_number=printer.serial_number,
            page_count=printer.page_count,
            uptime_seconds=printer.uptime_seconds,
            read_community=printer.read_community,
            write_community=printer.write_community,
            discovery_source=printer.discovery_source,
            is_demo=printer.is_demo,
            pinned=printer.pinned,
            ink_levels=printer.ink_levels,
            has_low_ink=has_low_ink,
            lowest_ink_percent=lowest_ink,
            last_seen_at=printer.last_seen_at,
            last_polled_at=printer.last_polled_at,
            head_clean_count_24h=clean_24h,
            cooldowns=cooldowns,
        )

    def list_printers(self) -> list[PrinterResponse]:
        with self._lock:
            items = sorted(self._printers.values(), key=lambda p: (not p.pinned, p.name.lower(), p.ip))
            return [self.to_response(p) for p in items]

    def get_record(self, ip: str) -> PrinterRecord | None:
        with self._lock:
            rec = self._printers.get(ip)
            return rec.model_copy(deep=True) if rec else None

    def get_printer(self, ip: str) -> PrinterResponse | None:
        with self._lock:
            rec = self._printers.get(ip)
            return self.to_response(rec) if rec else None

    @staticmethod
    def _infer_vendor(model: str, name: str):
        combined = f"{model} {name}".lower()
        if "epson" in combined:
            return "epson"
        if "brother" in combined or name.lower().startswith(("brw", "brn")):
            return "brother"
        if "canon" in combined:
            return "canon"
        if "xerox" in combined or "docucentre" in combined:
            return "xerox"
        if "hewlett" in combined or "hp " in combined or "laserjet" in combined:
            return "hp"
        if "ricoh" in combined:
            return "ricoh"
        if "kyocera" in combined:
            return "kyocera"
        return "other"

    def upsert_printer(self, incoming: PrinterRecord, preserve_user_fields: bool = True) -> PrinterResponse:
        """Insert or update a printer while preserving cooldown history and custom aliases."""
        with self._lock:
            existing = self._printers.get(incoming.ip)
            if existing and preserve_user_fields:
                merged = incoming.model_copy(deep=True)
                # Keep custom pinned name / community / cooldown history
                if existing.pinned:
                    merged.name = existing.name
                    merged.pinned = True
                elif incoming.name.startswith("Printer (") and not existing.name.startswith("Printer ("):
                    merged.name = existing.name
                if merged.vendor == "other" and existing.vendor != "other":
                    merged.vendor = existing.vendor
                elif merged.vendor == "other":
                    merged.vendor = self._infer_vendor(merged.model, merged.name)
                merged.read_community = existing.read_community
                merged.write_community = existing.write_community
                merged.last_head_clean_at = existing.last_head_clean_at
                merged.last_nozzle_check_at = existing.last_nozzle_check_at
                merged.last_reboot_at = existing.last_reboot_at
                merged.head_clean_timestamps = list(existing.head_clean_timestamps)
                if not merged.ink_levels and existing.ink_levels and not merged.online:
                    merged.ink_levels = existing.ink_levels
                self._printers[incoming.ip] = merged
            else:
                self._printers[incoming.ip] = incoming.model_copy(deep=True)
            self._save()
            return self.to_response(self._printers[incoming.ip])

    def update_printer_fields(
        self,
        ip: str,
        *,
        name: str | None = None,
        port: int | None = None,
        read_community: str | None = None,
        write_community: str | None = None,
        pinned: bool | None = None,
    ) -> PrinterResponse | None:
        with self._lock:
            rec = self._printers.get(ip)
            if not rec:
                return None
            if name is not None:
                rec.name = name.strip()
                rec.pinned = True if pinned is None else pinned
            elif pinned is not None:
                rec.pinned = pinned
            if port is not None:
                rec.port = port
            if read_community is not None:
                rec.read_community = read_community.strip()
            if write_community is not None:
                rec.write_community = write_community.strip()
            self._save()
            return self.to_response(rec)

    def delete_printer(self, ip: str) -> bool:
        with self._lock:
            if ip not in self._printers:
                return False
            del self._printers[ip]
            self._save()
            return True

    def clear_demo_printers(self) -> int:
        with self._lock:
            demo_ips = [ip for ip, p in self._printers.items() if p.is_demo]
            for ip in demo_ips:
                del self._printers[ip]
            if demo_ips:
                self._save()
            return len(demo_ips)

    # ------------------------------------------------------------------
    # Activity Logs
    # ------------------------------------------------------------------

    def add_log(
        self,
        action: str,
        status: ActionStatus,
        message: str,
        printer_ip: str | None = None,
        printer_name: str | None = None,
    ) -> ActivityLogEntry:
        with self._lock:
            if printer_ip and not printer_name and printer_ip in self._printers:
                printer_name = self._printers[printer_ip].name
            entry = ActivityLogEntry(
                id=uuid.uuid4().hex[:10],
                timestamp=utc_now_iso(),
                action=action,
                status=status,
                printer_ip=printer_ip,
                printer_name=printer_name,
                message=message,
            )
            self._logs.insert(0, entry)
            self._logs = self._logs[: self.MAX_LOGS]
            self._save()
            return entry

    def get_logs(self, limit: int = 50) -> list[ActivityLogEntry]:
        with self._lock:
            return list(self._logs[: max(1, min(limit, self.MAX_LOGS))])

    def clear_logs(self) -> None:
        with self._lock:
            self._logs.clear()
            self._save()

    # ------------------------------------------------------------------
    # Realistic Demo Fleet (optional preview & safe testing)
    # ------------------------------------------------------------------

    def load_demo_fleet(self) -> list[PrinterResponse]:
        now_iso = utc_now_iso()
        demo_records = [
            PrinterRecord(
                ip="192.168.10.41",
                name="Front Desk ET-5850",
                model="EPSON ET-5850 Series EcoTank Pro",
                vendor="epson",
                port=9100,
                online=True,
                health="idle",
                status_message="Ready",
                serial_number="X7K2094812",
                page_count=18420,
                uptime_seconds=432900,
                discovery_source="demo",
                is_demo=True,
                last_seen_at=now_iso,
                last_polled_at=now_iso,
                ink_levels=[
                    InkSupply(index=1, name="Black Ink Tank", color_key="black", color_hex="#1f2937", level=82, raw_level=82, max_capacity=100, status="ok"),
                    InkSupply(index=2, name="Cyan Ink Tank", color_key="cyan", color_hex="#06b6d4", level=64, raw_level=64, max_capacity=100, status="ok"),
                    InkSupply(index=3, name="Magenta Ink Tank", color_key="magenta", color_hex="#ec4899", level=51, raw_level=51, max_capacity=100, status="ok"),
                    InkSupply(index=4, name="Yellow Ink Tank", color_key="yellow", color_hex="#eab308", level=14, raw_level=14, max_capacity=100, status="low"),
                    InkSupply(index=5, name="Maintenance Box", color_key="maintenance", color_hex="#a78bfa", level=76, raw_level=76, max_capacity=100, status="ok", is_waste_receptacle=True),
                ],
            ),
            PrinterRecord(
                ip="192.168.10.42",
                name="Design Studio WF-C5890",
                model="EPSON WF-C5890 WorkForce Pro",
                vendor="epson",
                port=9100,
                online=True,
                health="warning",
                status_message="Cyan Ink Pack Low",
                serial_number="X8M9103341",
                page_count=54912,
                uptime_seconds=1128400,
                discovery_source="demo",
                is_demo=True,
                last_seen_at=now_iso,
                last_polled_at=now_iso,
                ink_levels=[
                    InkSupply(index=1, name="Black Ink Pack", color_key="black", color_hex="#1f2937", level=47, raw_level=47, max_capacity=100, status="ok"),
                    InkSupply(index=2, name="Cyan Ink Pack", color_key="cyan", color_hex="#06b6d4", level=7, raw_level=7, max_capacity=100, status="critical"),
                    InkSupply(index=3, name="Magenta Ink Pack", color_key="magenta", color_hex="#ec4899", level=39, raw_level=39, max_capacity=100, status="ok"),
                    InkSupply(index=4, name="Yellow Ink Pack", color_key="yellow", color_hex="#eab308", level=44, raw_level=44, max_capacity=100, status="ok"),
                    InkSupply(index=5, name="Maintenance Box", color_key="maintenance", color_hex="#a78bfa", level=18, raw_level=18, max_capacity=100, status="low", is_waste_receptacle=True),
                ],
            ),
            PrinterRecord(
                ip="192.168.20.15",
                name="Warehouse Packing DCP-T720DW",
                model="Brother DCP-T720DW",
                vendor="brother",
                port=9100,
                online=True,
                health="printing",
                status_message="Printing Job #402",
                serial_number="X9P4420918",
                page_count=92105,
                uptime_seconds=89420,
                discovery_source="demo",
                is_demo=True,
                last_seen_at=now_iso,
                last_polled_at=now_iso,
                ink_levels=[
                    InkSupply(index=1, name="Black Ink Tank", color_key="black", color_hex="#1f2937", level=91, raw_level=91, max_capacity=100, status="ok"),
                    InkSupply(index=2, name="Cyan Ink Tank", color_key="cyan", color_hex="#06b6d4", level=88, raw_level=88, max_capacity=100, status="ok"),
                    InkSupply(index=3, name="Magenta Ink Tank", color_key="magenta", color_hex="#ec4899", level=79, raw_level=79, max_capacity=100, status="ok"),
                    InkSupply(index=4, name="Yellow Ink Tank", color_key="yellow", color_hex="#eab308", level=85, raw_level=85, max_capacity=100, status="ok"),
                    InkSupply(index=5, name="Maintenance Box", color_key="maintenance", color_hex="#a78bfa", level=62, raw_level=62, max_capacity=100, status="ok", is_waste_receptacle=True),
                ],
            ),
        ]
        results = [self.upsert_printer(rec, preserve_user_fields=False) for rec in demo_records]
        self.add_log(
            action="demo_load",
            status="success",
            message=f"Loaded {len(results)} simulated Epson printers for safe dashboard testing.",
        )
        return results
