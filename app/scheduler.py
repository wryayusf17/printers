"""Background scheduled head-cleaning automation for online network printers.

Supports multiple daily times, selectable days of the week, timezone offsets,
custom printer targeting, restart-safe per-slot deduplication, and live web editing.
"""

from __future__ import annotations

import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Literal

from app.models import (
    AutomationRunStatus,
    DailyHeadCleanSchedule,
    DailyHeadCleanState,
    DailyHeadCleanStatusResponse,
    PrinterResponse,
    ScheduledPrintJob,
    ScheduledPrintJobResponse,
)
from app.print_service import print_uploaded_file
from app.printer_service import refresh_all_printers, trigger_head_clean
from app.store import PrinterStore

INKJET_VENDORS = frozenset({"epson", "brother"})
CATCHUP_WINDOW_MINUTES = 10
DAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def format_utc_offset(offset_minutes: int) -> str:
    sign = "+" if offset_minutes >= 0 else "-"
    abs_mins = abs(offset_minutes)
    hours, mins = divmod(abs_mins, 60)
    return f"UTC{sign}{hours:02d}:{mins:02d}"


def format_days_summary(days_of_week: list[int]) -> str:
    days = sorted(set(days_of_week))
    if days == [0, 1, 2, 3, 4, 5, 6]:
        return "Every day"
    if days == [0, 1, 2, 3, 4]:
        return "Mon–Fri"
    if days == [0, 1, 2, 3, 6]:
        return "Sun–Thu"
    return ", ".join(DAY_NAMES[d] for d in days if 0 <= d <= 6)


def _parse_hhmm(time_str: str) -> tuple[int, int]:
    hh_s, mm_s = time_str.split(":", 1)
    return int(hh_s), int(mm_s)


def _schedule_tz(offset_minutes: int) -> timezone:
    return timezone(timedelta(minutes=offset_minutes))


def _effective_times(schedule: DailyHeadCleanSchedule) -> list[str]:
    return schedule.times if schedule.times else [schedule.time]


def _effective_slots(state: DailyHeadCleanState) -> set[str]:
    slots = set(state.last_run_slots)
    if state.last_run_date and not slots:
        slots.add(f"{state.last_run_date}@{state.schedule.time}")
    return slots


def compute_next_run(
    schedule: DailyHeadCleanSchedule,
    last_run_date: str | None,
    now_utc: datetime | None = None,
    last_run_slots: list[str] | None = None,
) -> tuple[str | None, str | None]:
    """Return (next_run_utc_iso, next_run_human_local) or (None, None) when disabled."""
    if not schedule.enabled:
        return None, None

    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)

    tz = _schedule_tz(schedule.utc_offset_minutes)
    local_now = now.astimezone(tz)
    times = _effective_times(schedule)
    active_days = set(schedule.days_of_week or [0, 1, 2, 3, 4, 5, 6])

    completed_slots: set[str] = set(last_run_slots or [])
    if last_run_date and not completed_slots:
        completed_slots.add(f"{last_run_date}@{schedule.time}")

    chosen: datetime | None = None
    for day_offset in range(0, 8):
        day_date = (local_now + timedelta(days=day_offset)).date()
        if day_date.weekday() not in active_days:
            continue
        day_str = day_date.strftime("%Y-%m-%d")
        for time_str in times:
            hh, mm = _parse_hhmm(time_str)
            candidate = datetime(day_date.year, day_date.month, day_date.day, hh, mm, 0, tzinfo=tz)
            slot_key = f"{day_str}@{time_str}"
            if candidate <= local_now or slot_key in completed_slots:
                continue
            if chosen is None or candidate < chosen:
                chosen = candidate
        if chosen is not None:
            break

    if chosen is None:
        return None, None

    day_diff = (chosen.date() - local_now.date()).days
    if day_diff == 0:
        day_label = "Today"
    elif day_diff == 1:
        day_label = "Tomorrow"
    else:
        day_label = f"{DAY_NAMES[chosen.weekday()]}, {chosen.strftime('%b %d')}"

    tz_label = format_utc_offset(schedule.utc_offset_minutes)
    local_label = f"{day_label} at {chosen.strftime('%H:%M')} ({tz_label})"
    return chosen.astimezone(timezone.utc).isoformat(), local_label


def find_due_slot(
    state: DailyHeadCleanState,
    now_utc: datetime | None = None,
    catchup_minutes: int = CATCHUP_WINDOW_MINUTES,
) -> str | None:
    """Return the due slot key (e.g. '2026-12-12@08:00') if a scheduled run should fire now.

    Uses a bounded catch-up window (default 10 min) plus persisted `last_run_slots` so:
      - Starting the server in the afternoon does NOT retroactively fire a missed morning slot.
      - Editing the time in the web UI to a new upcoming slot today WILL fire on schedule.
      - A brief container restart right around the scheduled time still catches the window.
      - Each `(date, HH:MM)` slot fires at most once even across restarts.
    """
    schedule = state.schedule
    if not schedule.enabled:
        return None

    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)

    tz = _schedule_tz(schedule.utc_offset_minutes)
    local_now = now.astimezone(tz)
    times = _effective_times(schedule)
    active_days = set(schedule.days_of_week or [0, 1, 2, 3, 4, 5, 6])
    completed_slots = _effective_slots(state)
    window = timedelta(minutes=catchup_minutes)

    # Check today (and yesterday if within the first `catchup_minutes` past midnight)
    day_offsets = [0, -1] if (local_now.hour == 0 and local_now.minute <= catchup_minutes) else [0]
    for offset in day_offsets:
        check_date = (local_now + timedelta(days=offset)).date()
        if check_date.weekday() not in active_days:
            continue
        date_str = check_date.strftime("%Y-%m-%d")
        for time_str in times:
            hh, mm = _parse_hhmm(time_str)
            target = datetime(check_date.year, check_date.month, check_date.day, hh, mm, 0, tzinfo=tz)
            slot_key = f"{date_str}@{time_str}"
            if slot_key in completed_slots:
                continue
            delta = local_now - target
            if timedelta(0) <= delta <= window:
                return slot_key

    return None


def should_trigger_now(
    state: DailyHeadCleanState,
    now_utc: datetime | None = None,
    catchup_minutes: int = CATCHUP_WINDOW_MINUTES,
) -> bool:
    """Return True if any configured scheduled head-clean slot is due right now."""
    return find_due_slot(state, now_utc=now_utc, catchup_minutes=catchup_minutes) is not None


def get_eligible_printers(
    store: PrinterStore,
    schedule: DailyHeadCleanSchedule,
) -> list[PrinterResponse]:
    """Return all currently online printers eligible for the scheduled clean."""
    target_set = set(schedule.target_ips)
    eligible: list[PrinterResponse] = []
    for printer in store.list_printers():
        if not printer.online or not printer.supports_head_clean:
            continue
        if target_set:
            if printer.ip not in target_set:
                continue
        elif schedule.inkjet_only and printer.vendor not in INKJET_VENDORS:
            continue
        eligible.append(printer)
    return eligible


class DailyHeadCleanScheduler:
    """Coordinates scheduled head-cleaning execution across online printers."""

    def __init__(self) -> None:
        self._run_lock = threading.Lock()
        self._running = False

    @property
    def is_running(self) -> bool:
        return self._running

    def get_status(
        self,
        store: PrinterStore,
        now_utc: datetime | None = None,
    ) -> DailyHeadCleanStatusResponse:
        state = store.get_automation_state()
        now = now_utc or datetime.now(timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        tz = _schedule_tz(state.schedule.utc_offset_minutes)
        local_now = now.astimezone(tz)
        server_local = f"{local_now.strftime('%Y-%m-%d %H:%M')} ({format_utc_offset(state.schedule.utc_offset_minutes)})"

        next_iso, next_local = compute_next_run(
            state.schedule,
            state.last_run_date,
            now_utc=now,
            last_run_slots=state.last_run_slots,
        )
        eligible_count = len(get_eligible_printers(store, state.schedule))
        return DailyHeadCleanStatusResponse(
            schedule=state.schedule,
            running=self._running,
            last_run_date=state.last_run_date,
            last_run_at=state.last_run_at,
            last_run_status=state.last_run_status,
            last_run_summary=state.last_run_summary,
            last_run_total=state.last_run_total,
            last_run_succeeded=state.last_run_succeeded,
            last_run_failed=state.last_run_failed,
            last_run_skipped=state.last_run_skipped,
            next_run_at=next_iso,
            next_run_local=next_local,
            server_time_local=server_local,
            eligible_printers=eligible_count,
        )

    def execute_fleet_clean(
        self,
        store: PrinterStore,
        *,
        trigger: Literal["scheduled", "manual"] = "scheduled",
        refresh_first: bool = True,
        now_utc: datetime | None = None,
        run_slot: str | None = None,
    ) -> DailyHeadCleanStatusResponse:
        """Run head clean (configured mode + strength) across all online eligible printers."""
        if not self._run_lock.acquire(blocking=False):
            return self.get_status(store, now_utc=now_utc)

        self._running = True
        try:
            state = store.get_automation_state()
            schedule = state.schedule
            now = now_utc or datetime.now(timezone.utc)
            if now.tzinfo is None:
                now = now.replace(tzinfo=timezone.utc)
            local_now = now.astimezone(_schedule_tz(schedule.utc_offset_minutes))
            local_today = local_now.strftime("%Y-%m-%d")

            effective_slot = run_slot
            if trigger == "scheduled" and effective_slot is None:
                effective_slot = find_due_slot(state, now_utc=now) or f"{local_today}@{schedule.time}"

            if refresh_first:
                try:
                    refresh_all_printers(store)
                except Exception:
                    pass

            targets = get_eligible_printers(store, schedule)
            total = len(targets)
            succeeded = 0
            failed = 0
            skipped = 0

            if total > 0:
                def _clean_one(printer: PrinterResponse):
                    return trigger_head_clean(
                        printer.ip,
                        store,
                        mode=schedule.mode,
                        strength=schedule.strength,
                    )

                with ThreadPoolExecutor(max_workers=min(8, total)) as pool:
                    for result in pool.map(_clean_one, targets):
                        if result.status == "success":
                            succeeded += 1
                        elif result.status == "cooldown":
                            skipped += 1
                        else:
                            failed += 1

            label = "Scheduled" if trigger == "scheduled" else "Manual fleet"
            if schedule.target_ips:
                scope = "selected online"
            elif schedule.inkjet_only:
                scope = "online inkjet"
            else:
                scope = "online"

            if total == 0:
                run_status: AutomationRunStatus = "skipped"
                summary = f"{label} head clean ({schedule.mode}/{schedule.strength}): no {scope} printers found."
                log_status: Literal["success", "error", "cooldown"] = "success"
            elif failed == 0 and succeeded > 0:
                run_status = "success"
                extra = f", {skipped} cooling down" if skipped else ""
                summary = (
                    f"{label} head clean ({schedule.mode}/{schedule.strength}): "
                    f"cleaned {succeeded}/{total} {scope} printer(s){extra}."
                )
                log_status = "success"
            elif succeeded == 0 and skipped == total:
                run_status = "skipped"
                summary = (
                    f"{label} head clean ({schedule.mode}/{schedule.strength}): "
                    f"all {total} {scope} printer(s) already in cooldown."
                )
                log_status = "cooldown"
            elif succeeded > 0:
                run_status = "partial"
                summary = (
                    f"{label} head clean ({schedule.mode}/{schedule.strength}): "
                    f"{succeeded} succeeded, {failed} failed, {skipped} skipped out of {total}."
                )
                log_status = "error"
            else:
                run_status = "error"
                summary = (
                    f"{label} head clean ({schedule.mode}/{schedule.strength}): "
                    f"failed on {failed}/{total} {scope} printer(s)."
                )
                log_status = "error"

            store.record_daily_clean_run(
                run_date=local_today if trigger == "scheduled" else None,
                run_slot=effective_slot if trigger == "scheduled" else None,
                status=run_status,
                summary=summary,
                total=total,
                succeeded=succeeded,
                failed=failed,
                skipped=skipped,
                run_at=now.isoformat(),
            )
            store.add_log("scheduled_head_clean", log_status, summary)
        finally:
            self._running = False
            self._run_lock.release()

        return self.get_status(store, now_utc=now_utc)

    async def run_loop(
        self,
        store: PrinterStore,
        stop_event: asyncio.Event,
        *,
        poll_seconds: float = 15.0,
        print_runner: "ScheduledPrintRunner | None" = None,
    ) -> None:
        """Asyncio background loop checking both head-clean & scheduled print jobs."""
        while not stop_event.is_set():
            try:
                state = store.get_automation_state()
                due_slot = find_due_slot(state)
                if due_slot is not None:
                    await asyncio.to_thread(
                        self.execute_fleet_clean,
                        store,
                        trigger="scheduled",
                        refresh_first=True,
                        run_slot=due_slot,
                    )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                try:
                    store.add_log("scheduled_head_clean", "error", f"Scheduler tick error: {exc}")
                except Exception:
                    pass

            if print_runner is not None:
                try:
                    for job in store.list_print_jobs():
                        due_print_slot = find_due_print_job_slot(job)
                        if due_print_slot is not None:
                            await asyncio.to_thread(
                                print_runner.execute_job,
                                store,
                                job.id,
                                trigger="scheduled",
                                run_slot=due_print_slot,
                            )
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    try:
                        store.add_log("scheduled_print", "error", f"Print scheduler tick error: {exc}")
                    except Exception:
                        pass

            try:
                await asyncio.wait_for(stop_event.wait(), timeout=poll_seconds)
            except asyncio.TimeoutError:
                continue


# ---------------------------------------------------------------------------
# Scheduled File Printing Runner (1 or multiple files, Daily or Weekly)
# ---------------------------------------------------------------------------


def _job_as_schedule(job: ScheduledPrintJob) -> DailyHeadCleanSchedule:
    days = [0, 1, 2, 3, 4, 5, 6] if job.frequency == "daily" else job.days_of_week
    return DailyHeadCleanSchedule(
        enabled=job.enabled,
        time=job.times[0],
        times=list(job.times),
        days_of_week=list(days),
        utc_offset_minutes=job.utc_offset_minutes,
    )


def compute_print_job_next_run(
    job: ScheduledPrintJob,
    now_utc: datetime | None = None,
) -> tuple[str | None, str | None]:
    if not job.enabled or not job.files or not job.target_ips:
        return None, None
    return compute_next_run(
        _job_as_schedule(job),
        None,
        now_utc=now_utc,
        last_run_slots=job.last_run_slots,
    )


def find_due_print_job_slot(
    job: ScheduledPrintJob,
    now_utc: datetime | None = None,
    catchup_minutes: int = CATCHUP_WINDOW_MINUTES,
) -> str | None:
    if not job.enabled or not job.files or not job.target_ips:
        return None
    temp_state = DailyHeadCleanState(
        schedule=_job_as_schedule(job),
        last_run_slots=list(job.last_run_slots),
    )
    return find_due_slot(temp_state, now_utc=now_utc, catchup_minutes=catchup_minutes)


class ScheduledPrintRunner:
    """Executes scheduled multi-file print jobs across one or more target printers."""

    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._running_ids: set[str] = set()

    def is_job_running(self, job_id: str) -> bool:
        with self._guard:
            return job_id in self._running_ids

    def to_response(
        self,
        job: ScheduledPrintJob,
        now_utc: datetime | None = None,
    ) -> ScheduledPrintJobResponse:
        now = now_utc or datetime.now(timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        tz = _schedule_tz(job.utc_offset_minutes)
        local_now = now.astimezone(tz)
        server_local = f"{local_now.strftime('%Y-%m-%d %H:%M')} ({format_utc_offset(job.utc_offset_minutes)})"
        next_iso, next_local = compute_print_job_next_run(job, now_utc=now)
        return ScheduledPrintJobResponse(
            id=job.id,
            name=job.name,
            enabled=job.enabled,
            frequency=job.frequency,
            times=job.times,
            days_of_week=job.days_of_week,
            utc_offset_minutes=job.utc_offset_minutes,
            target_ips=job.target_ips,
            copies=job.copies,
            color_mode=job.color_mode,
            paper_size=job.paper_size,
            sides=job.sides,
            page_range=job.page_range,
            fit_mode=job.fit_mode,
            files=job.files,
            created_at=job.created_at,
            updated_at=job.updated_at,
            running=self.is_job_running(job.id),
            last_run_at=job.last_run_at,
            last_run_status=job.last_run_status,
            last_run_summary=job.last_run_summary,
            next_run_at=next_iso,
            next_run_local=next_local,
            server_time_local=server_local,
        )

    def list_responses(
        self, store: PrinterStore, now_utc: datetime | None = None
    ) -> list[ScheduledPrintJobResponse]:
        return [self.to_response(job, now_utc=now_utc) for job in store.list_print_jobs()]

    def execute_job(
        self,
        store: PrinterStore,
        job_id: str,
        *,
        trigger: Literal["scheduled", "manual"] = "scheduled",
        now_utc: datetime | None = None,
        run_slot: str | None = None,
    ) -> ScheduledPrintJobResponse | None:
        job = store.get_print_job(job_id)
        if not job:
            return None

        with self._guard:
            if job_id in self._running_ids:
                return self.to_response(job, now_utc=now_utc)
            self._running_ids.add(job_id)

        try:
            now = now_utc or datetime.now(timezone.utc)
            if now.tzinfo is None:
                now = now.replace(tzinfo=timezone.utc)
            local_today = now.astimezone(_schedule_tz(job.utc_offset_minutes)).strftime("%Y-%m-%d")

            effective_slot = run_slot
            if trigger == "scheduled" and effective_slot is None:
                effective_slot = find_due_print_job_slot(job, now_utc=now) or f"{local_today}@{job.times[0]}"

            label = "Scheduled" if trigger == "scheduled" else "Manual"
            if not job.files:
                summary = f"{label} print '{job.name}': skipped (no files attached)."
                updated = store.record_print_job_run(
                    job.id,
                    run_slot=effective_slot if trigger == "scheduled" else None,
                    status="skipped",
                    summary=summary,
                    run_at=now.isoformat(),
                )
                store.add_log("scheduled_print", "error", summary)
                return self.to_response(updated or job, now_utc=now)

            if not job.target_ips:
                summary = f"{label} print '{job.name}': skipped (no target printers selected)."
                updated = store.record_print_job_run(
                    job.id,
                    run_slot=effective_slot if trigger == "scheduled" else None,
                    status="skipped",
                    summary=summary,
                    run_at=now.isoformat(),
                )
                store.add_log("scheduled_print", "error", summary)
                return self.to_response(updated or job, now_utc=now)

            # Read attached file bytes from disk once before fanning out to printers
            loaded_files: list[tuple[str, bytes]] = []
            missing_files: list[str] = []
            for meta in job.files:
                fpath = store.get_print_job_file_path(job.id, meta.stored_name)
                if fpath.is_file():
                    loaded_files.append((meta.filename, fpath.read_bytes()))
                else:
                    missing_files.append(meta.filename)

            if not loaded_files:
                summary = (
                    f"{label} print '{job.name}': attached file(s) missing on disk "
                    f"({', '.join(missing_files)})."
                )
                updated = store.record_print_job_run(
                    job.id,
                    run_slot=effective_slot if trigger == "scheduled" else None,
                    status="error",
                    summary=summary,
                    run_at=now.isoformat(),
                )
                store.add_log("scheduled_print", "error", summary)
                return self.to_response(updated or job, now_utc=now)

            # Print files sequentially per printer (preserving file #1 -> #2 order), concurrent across printers
            def _print_for_printer(target_ip: str) -> tuple[int, int]:
                ok = 0
                fail = 0
                for fname, fbytes in loaded_files:
                    res = print_uploaded_file(
                        target_ip,
                        store,
                        filename=fname,
                        content=fbytes,
                        copies=job.copies,
                        color_mode=job.color_mode,
                        paper_size=job.paper_size,
                        sides=job.sides,
                        page_range=job.page_range,
                        fit_mode=job.fit_mode,
                    )
                    if res.status == "success":
                        ok += 1
                    else:
                        fail += 1
                return ok, fail

            total_ok = 0
            total_fail = len(missing_files) * len(job.target_ips)
            with ThreadPoolExecutor(max_workers=min(4, len(job.target_ips))) as pool:
                for ok_c, fail_c in pool.map(_print_for_printer, job.target_ips):
                    total_ok += ok_c
                    total_fail += fail_c

            total_dispatches = total_ok + total_fail
            if total_fail == 0 and total_ok > 0:
                run_status: AutomationRunStatus = "success"
                log_status: Literal["success", "error", "cooldown"] = "success"
                summary = (
                    f"{label} print '{job.name}': printed {len(loaded_files)} file(s) "
                    f"x{job.copies} on {len(job.target_ips)} printer(s) ({total_ok}/{total_dispatches} OK)."
                )
            elif total_ok > 0:
                run_status = "partial"
                log_status = "error"
                summary = (
                    f"{label} print '{job.name}': {total_ok} succeeded, {total_fail} failed "
                    f"across {len(job.target_ips)} printer(s)."
                )
            else:
                run_status = "error"
                log_status = "error"
                summary = (
                    f"{label} print '{job.name}': failed on all {total_fail} print dispatch(es)."
                )

            updated = store.record_print_job_run(
                job.id,
                run_slot=effective_slot if trigger == "scheduled" else None,
                status=run_status,
                summary=summary,
                run_at=now.isoformat(),
            )
            store.add_log("scheduled_print", log_status, summary)
            return self.to_response(updated or job, now_utc=now)
        finally:
            with self._guard:
                self._running_ids.discard(job_id)
