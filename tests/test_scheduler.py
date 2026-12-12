"""Unit tests for the daily 08:00 head-cleaning scheduler & persistence."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.models import DailyHeadCleanSchedule, DailyHeadCleanState, PrinterRecord
from app.scheduler import (
    DailyHeadCleanScheduler,
    compute_next_run,
    find_due_slot,
    format_days_summary,
    format_utc_offset,
    should_trigger_now,
)
from app.store import PrinterStore


def test_schedule_time_validation_and_offset_format():
    s = DailyHeadCleanSchedule(enabled=True, time="8:5", utc_offset_minutes=180)
    assert s.time == "08:05"
    assert format_utc_offset(180) == "UTC+03:00"
    assert format_utc_offset(-300) == "UTC-05:00"
    assert format_utc_offset(330) == "UTC+05:30"

    with pytest.raises(ValueError):
        DailyHeadCleanSchedule(time="25:00")
    with pytest.raises(ValueError):
        DailyHeadCleanSchedule(time="08:60")
    with pytest.raises(ValueError):
        DailyHeadCleanSchedule(time="not-a-time")


def test_should_trigger_now_timezone_and_catchup_window():
    # Schedule: 08:00 UTC+03:00 (= 05:00 UTC)
    sched = DailyHeadCleanSchedule(enabled=True, time="08:00", utc_offset_minutes=180)
    state = DailyHeadCleanState(schedule=sched)

    # 07:59:59 local (04:59:59 UTC) -> too early
    assert not should_trigger_now(state, datetime(2026, 12, 10, 4, 59, 59, tzinfo=timezone.utc))
    # 08:00:00 local (05:00:00 UTC) -> triggers!
    assert should_trigger_now(state, datetime(2026, 12, 10, 5, 0, 0, tzinfo=timezone.utc))
    # 08:06:00 local (inside 10-min catch-up window) -> triggers!
    assert should_trigger_now(state, datetime(2026, 12, 10, 5, 6, 0, tzinfo=timezone.utc))
    # 08:11:00 local (past catch-up window, e.g. afternoon startup) -> does NOT trigger
    assert not should_trigger_now(state, datetime(2026, 12, 10, 5, 11, 0, tzinfo=timezone.utc))

    # Already ran today -> must NOT double-fire even inside catch-up window
    ran_state = DailyHeadCleanState(schedule=sched, last_run_date="2026-12-10")
    assert not should_trigger_now(ran_state, datetime(2026, 12, 10, 5, 2, 0, tzinfo=timezone.utc))
    # Next day at 08:00 local -> triggers!
    assert should_trigger_now(ran_state, datetime(2026, 12, 11, 5, 0, 0, tzinfo=timezone.utc))

    # Switched OFF -> never triggers
    off_state = DailyHeadCleanState(
        schedule=DailyHeadCleanSchedule(enabled=False, time="08:00", utc_offset_minutes=180)
    )
    assert not should_trigger_now(off_state, datetime(2026, 12, 10, 5, 0, 0, tzinfo=timezone.utc))


def test_compute_next_run_labels():
    sched = DailyHeadCleanSchedule(enabled=True, time="08:00", utc_offset_minutes=180)

    # Disabled -> None
    assert compute_next_run(DailyHeadCleanSchedule(enabled=False), None) == (None, None)

    # 07:30 local (04:30 UTC) -> Today at 08:00
    iso1, lbl1 = compute_next_run(sched, None, datetime(2026, 12, 10, 4, 30, tzinfo=timezone.utc))
    assert iso1 == "2026-12-10T05:00:00+00:00"
    assert lbl1 == "Today at 08:00 (UTC+03:00)"

    # 13:30 local (10:30 UTC) -> Tomorrow at 08:00
    iso2, lbl2 = compute_next_run(sched, None, datetime(2026, 12, 10, 10, 30, tzinfo=timezone.utc))
    assert iso2 == "2026-12-11T05:00:00+00:00"
    assert lbl2 == "Tomorrow at 08:00 (UTC+03:00)"

    # Already ran today at 08:00 -> Tomorrow at 08:00
    iso3, lbl3 = compute_next_run(
        sched, "2026-12-10", datetime(2026, 12, 10, 4, 30, tzinfo=timezone.utc)
    )
    assert iso3 == "2026-12-11T05:00:00+00:00"
    assert lbl3 == "Tomorrow at 08:00 (UTC+03:00)"


def test_execute_fleet_clean_filters_online_and_inkjet_and_persists(tmp_path: Path):
    state_file = tmp_path / "state.json"
    store = PrinterStore(state_file=state_file)
    store.load_demo_fleet()  # 2 online Epsons + 1 online Brother

    # Add an offline Epson and an online Canon laser (both demo so no network traffic)
    store.upsert_printer(
        PrinterRecord(
            ip="192.168.10.90",
            name="Offline Epson",
            model="EPSON WF-C5890",
            vendor="epson",
            online=False,
            is_demo=True,
        ),
        preserve_user_fields=False,
    )
    store.upsert_printer(
        PrinterRecord(
            ip="192.168.10.91",
            name="Canon Laser",
            model="Canon MF642C",
            vendor="canon",
            online=True,
            is_demo=True,
        ),
        preserve_user_fields=False,
    )

    store.update_daily_clean_schedule(
        DailyHeadCleanSchedule(
            enabled=True,
            time="08:00",
            utc_offset_minutes=180,
            mode="all",
            strength="normal",
            inkjet_only=True,
        )
    )

    scheduler = DailyHeadCleanScheduler()
    run_time = datetime(2026, 12, 10, 5, 0, 5, tzinfo=timezone.utc)  # 08:00:05 UTC+03:00
    res = scheduler.execute_fleet_clean(
        store, trigger="scheduled", refresh_first=False, now_utc=run_time
    )

    # Should have cleaned ONLY the 3 online inkjets (skipping offline Epson & Canon laser)
    assert res.last_run_status == "success"
    assert res.last_run_date == "2026-12-10"
    assert res.last_run_total == 3
    assert res.last_run_succeeded == 3
    assert res.last_run_failed == 0
    assert res.last_run_skipped == 0

    # Offline Epson and Canon laser were untouched
    assert store.get_printer("192.168.10.90").head_clean_count_24h == 0
    assert store.get_printer("192.168.10.91").head_clean_count_24h == 0

    # Persisted across store reload (survives container restart)
    reloaded = PrinterStore(state_file=state_file)
    reloaded_state = reloaded.get_automation_state()
    assert reloaded_state.schedule.enabled is True
    assert reloaded_state.schedule.time == "08:00"
    assert reloaded_state.last_run_date == "2026-12-10"
    assert not should_trigger_now(reloaded_state, run_time)

    # Switching inkjet_only=False includes the online Canon laser; inkjets already in cooldown -> skipped
    store.update_daily_clean_schedule(
        DailyHeadCleanSchedule(
            enabled=True,
            time="08:00",
            utc_offset_minutes=180,
            mode="all",
            strength="normal",
            inkjet_only=False,
        )
    )
    res2 = scheduler.execute_fleet_clean(store, trigger="manual", refresh_first=False, now_utc=run_time)
    assert res2.last_run_total == 4
    assert res2.last_run_succeeded == 1  # Canon laser cleaned
    assert res2.last_run_skipped == 3  # 3 inkjets protected by cooldown
    assert store.get_printer("192.168.10.91").head_clean_count_24h == 1


def test_multi_time_slots_days_of_week_and_custom_targets(tmp_path: Path):
    # Multiple times normalized & sorted
    sched = DailyHeadCleanSchedule(
        enabled=True,
        times=["14:30", "8:0", "14:30"],
        days_of_week=[0, 1, 2, 3, 6],  # Sun-Thu (skips Fri=4, Sat=5)
        utc_offset_minutes=180,
    )
    assert sched.times == ["08:00", "14:30"]
    assert sched.time == "08:00"
    assert format_days_summary(sched.days_of_week) == "Sun–Thu"

    # Saturday 2026-12-12 08:00 UTC+03:00 (05:00 UTC): Saturday (weekday=5) is NOT active
    sat_morning = datetime(2026, 12, 12, 5, 0, 0, tzinfo=timezone.utc)
    state = DailyHeadCleanState(schedule=sched)
    assert find_due_slot(state, sat_morning) is None
    next_iso, next_local = compute_next_run(sched, None, sat_morning)
    assert next_iso == "2026-12-13T05:00:00+00:00"  # Sunday 08:00 UTC+03:00
    assert next_local == "Tomorrow at 08:00 (UTC+03:00)"

    # Sunday 2026-12-13: 08:00 slot already ran, user changes/adds 14:30 -> MUST still fire at 14:30!
    sun_state = DailyHeadCleanState(
        schedule=sched,
        last_run_date="2026-12-13",
        last_run_slots=["2026-12-13@08:00"],
    )
    sun_midday = datetime(2026, 12, 13, 9, 0, 0, tzinfo=timezone.utc)  # 12:00 local
    next_iso2, next_local2 = compute_next_run(
        sched, sun_state.last_run_date, sun_midday, last_run_slots=sun_state.last_run_slots
    )
    assert next_iso2 == "2026-12-13T11:30:00+00:00"
    assert next_local2 == "Today at 14:30 (UTC+03:00)"

    sun_afternoon = datetime(2026, 12, 13, 11, 31, 0, tzinfo=timezone.utc)  # 14:31 local
    assert find_due_slot(sun_state, sun_afternoon) == "2026-12-13@14:30"

    # Custom target_ips selection only cleans chosen printer
    store = PrinterStore(state_file=tmp_path / "custom.json")
    printers = store.load_demo_fleet()
    chosen_ip = printers[0].ip
    store.update_daily_clean_schedule(
        DailyHeadCleanSchedule(
            enabled=True,
            times=["10:00"],
            days_of_week=[0, 1, 2, 3, 4, 5, 6],
            utc_offset_minutes=180,
            target_ips=[chosen_ip],
        )
    )
    scheduler = DailyHeadCleanScheduler()
    res = scheduler.execute_fleet_clean(store, trigger="manual", refresh_first=False)
    assert res.last_run_total == 1
    assert res.last_run_succeeded == 1
    assert store.get_printer(chosen_ip).head_clean_count_24h == 1
    assert store.get_printer(printers[1].ip).head_clean_count_24h == 0
