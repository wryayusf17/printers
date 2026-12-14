"""FastAPI backend & static React dashboard server for Epson Network Printer Manager."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Query, Request, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.config import config
from app.discovery import detect_local_subnets, detect_windows_printer_subnets, discover_lan, scan_subnet
from app.models import (
    ActionResponse,
    ActivityLogEntry,
    AuthStatusResponse,
    ColorMode,
    DailyHeadCleanSchedule,
    DailyHeadCleanStatusResponse,
    DailyHeadCleanToggleRequest,
    DiscoverRequest,
    DuplexMode,
    FitMode,
    HeadCleanRequest,
    LoginRequest,
    LoginResponse,
    PaperSize,
    PrinterCapabilitiesResponse,
    PrinterCreateRequest,
    PrinterResponse,
    PrinterUpdateRequest,
    PrintJobResponse,
    PrintTextRequest,
    RebootRequest,
    RuntimeSettings,
    ScheduledPrintJobResponse,
    ScheduledPrintJobUpsertRequest,
    SettingsResponse,
)
from app.print_service import (
    get_printer_capabilities,
    print_plain_text,
    print_uploaded_file,
    validate_printable_file,
)
from app.scheduler import (
    DailyHeadCleanScheduler,
    ScheduledPrintRunner,
    format_days_summary,
    format_utc_offset,
)
from app.printer_service import (
    probe_printer,
    refresh_all_printers,
    refresh_printer_in_store,
    trigger_head_clean,
    trigger_nozzle_check,
    trigger_snmp_reboot,
    validate_ipv4,
)
from app.store import PrinterStore

STATIC_DIR = Path(__file__).resolve().parent / "static"
TOKEN_TTL_SECONDS = 86400 * 7  # 7 days
_RUNTIME_SECRET = (config.auth_secret or secrets.token_hex(32)).encode("utf-8")


def _sign_token(expires_at: int) -> str:
    payload = f"epson-mgr:{expires_at}".encode("utf-8")
    sig = hmac.new(_RUNTIME_SECRET, payload, hashlib.sha256).hexdigest()
    return f"{expires_at}.{sig}"


def _verify_token(token: str | None) -> bool:
    if not token or "." not in token:
        return False
    exp_str, sig = token.split(".", 1)
    try:
        expires_at = int(exp_str)
    except ValueError:
        return False
    if expires_at < int(time.time()):
        return False
    expected = hmac.new(_RUNTIME_SECRET, f"epson-mgr:{expires_at}".encode("utf-8"), hashlib.sha256).hexdigest()
    return hmac.compare_digest(sig, expected)


def create_app(
    store: PrinterStore | None = None,
    *,
    discover_on_startup: bool | None = None,
    dashboard_password: str | None = None,
    enable_scheduler: bool = True,
) -> FastAPI:
    app_store = store or PrinterStore()
    scheduler = DailyHeadCleanScheduler()
    print_runner = ScheduledPrintRunner()
    auto_discover = config.discover_on_startup if discover_on_startup is None else discover_on_startup
    password = config.dashboard_password if dashboard_password is None else dashboard_password

    def require_auth(authorization: str | None = Header(default=None)) -> None:
        if not password:
            return
        token = None
        if authorization and authorization.lower().startswith("bearer "):
            token = authorization[7:].strip()
        if not _verify_token(token):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentication required",
            )

    def _run_startup_discovery() -> None:
        settings = app_store.get_settings()
        if not settings.saved_subnets:
            win_subnets = detect_windows_printer_subnets()
            if win_subnets:
                settings.saved_subnets = win_subnets
                app_store.update_settings(settings)
        try:
            discovered, label = discover_lan(
                timeout=config.mdns_timeout,
                read_community=settings.snmp_read_community,
                write_community=settings.snmp_write_community,
                low_ink_threshold=settings.low_ink_threshold,
                fallback_local_subnet=True,
                saved_subnets=settings.saved_subnets,
            )
            for rec in discovered:
                app_store.upsert_printer(rec)
            app_store.add_log(
                "startup_discovery",
                "success",
                f"Startup auto-discovery ({label}) found {len(discovered)} printer(s).",
            )
        except Exception as exc:
            app_store.add_log("startup_discovery", "error", f"Startup discovery error: {exc}")

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        bg_task: asyncio.Task[None] | None = None
        sched_stop = asyncio.Event()
        sched_task: asyncio.Task[None] | None = None
        if config.demo_mode and not app_store.list_printers():
            app_store.load_demo_fleet()
        elif auto_discover:
            # Run discovery asynchronously in a worker thread so the HTTP server is ready immediately
            bg_task = asyncio.create_task(asyncio.to_thread(_run_startup_discovery))
        if enable_scheduler:
            sched_task = asyncio.create_task(
                scheduler.run_loop(app_store, sched_stop, print_runner=print_runner)
            )
        yield
        sched_stop.set()
        if sched_task and not sched_task.done():
            sched_task.cancel()
        if bg_task and not bg_task.done():
            bg_task.cancel()

    app = FastAPI(title="Network Printer Fleet Manager", version="1.3.0", lifespan=lifespan)
    app.state.store = app_store
    app.state.scheduler = scheduler
    app.state.print_runner = print_runner

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # ------------------------------------------------------------------
    # Health & Authentication
    # ------------------------------------------------------------------

    @app.get("/api/health")
    def health() -> dict[str, object]:
        return {
            "status": "ok",
            "printers_count": len(app_store.list_printers()),
            "auth_enabled": bool(password),
        }

    @app.get("/api/auth/status", response_model=AuthStatusResponse)
    def auth_status(authorization: str | None = Header(default=None)) -> AuthStatusResponse:
        if not password:
            return AuthStatusResponse(auth_enabled=False, authenticated=True)
        token = authorization[7:].strip() if authorization and authorization.lower().startswith("bearer ") else None
        return AuthStatusResponse(auth_enabled=True, authenticated=_verify_token(token))

    @app.post("/api/auth/login", response_model=LoginResponse)
    def login(body: LoginRequest) -> LoginResponse:
        if not password:
            return LoginResponse(token="open", expires_in=TOKEN_TTL_SECONDS)
        if not hmac.compare_digest(body.password, password):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid password")
        expires_at = int(time.time()) + TOKEN_TTL_SECONDS
        return LoginResponse(token=_sign_token(expires_at), expires_in=TOKEN_TTL_SECONDS)

    # ------------------------------------------------------------------
    # Printers CRUD & Telemetry Refresh
    # ------------------------------------------------------------------

    @app.get("/api/printers", response_model=list[PrinterResponse], dependencies=[Depends(require_auth)])
    def list_printers() -> list[PrinterResponse]:
        return app_store.list_printers()

    @app.post("/api/printers/refresh-all", response_model=list[PrinterResponse], dependencies=[Depends(require_auth)])
    def refresh_all() -> list[PrinterResponse]:
        refresh_all_printers(app_store)
        return app_store.list_printers()

    @app.get("/api/network/subnets", dependencies=[Depends(require_auth)])
    def list_local_subnets() -> dict[str, list[str]]:
        return {"subnets": detect_local_subnets()}

    @app.get("/api/printers/{ip}", response_model=PrinterResponse, dependencies=[Depends(require_auth)])
    def get_printer(ip: str) -> PrinterResponse:
        try:
            clean_ip = validate_ipv4(ip)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        printer = app_store.get_printer(clean_ip)
        if not printer:
            raise HTTPException(status_code=404, detail=f"Printer {clean_ip} not found")
        return printer

    @app.post("/api/printers", response_model=PrinterResponse, status_code=201, dependencies=[Depends(require_auth)])
    def add_printer(body: PrinterCreateRequest) -> PrinterResponse:
        settings = app_store.get_settings()
        record = probe_printer(
            body.ip,
            name=body.name,
            port=body.port,
            read_community=body.read_community,
            write_community=body.write_community,
            discovery_source="manual",
            low_ink_threshold=settings.low_ink_threshold,
        )
        if body.name:
            record.pinned = True
        saved = app_store.upsert_printer(record, preserve_user_fields=False)
        app_store.add_log(
            "add_printer",
            "success",
            f"Added printer {saved.name} ({saved.ip}) — {'Online' if saved.online else 'Offline'}.",
            printer_ip=saved.ip,
            printer_name=saved.name,
        )
        return saved

    @app.patch("/api/printers/{ip}", response_model=PrinterResponse, dependencies=[Depends(require_auth)])
    def update_printer(ip: str, body: PrinterUpdateRequest) -> PrinterResponse:
        try:
            clean_ip = validate_ipv4(ip)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        updated = app_store.update_printer_fields(
            clean_ip,
            name=body.name,
            port=body.port,
            read_community=body.read_community,
            write_community=body.write_community,
            pinned=body.pinned,
        )
        if not updated:
            raise HTTPException(status_code=404, detail=f"Printer {clean_ip} not found")
        app_store.add_log(
            "update_printer",
            "success",
            f"Updated settings for {updated.name} ({clean_ip}).",
            printer_ip=clean_ip,
            printer_name=updated.name,
        )
        return updated

    @app.delete("/api/printers/{ip}", dependencies=[Depends(require_auth)])
    def remove_printer(ip: str) -> dict[str, str]:
        try:
            clean_ip = validate_ipv4(ip)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        existing = app_store.get_printer(clean_ip)
        if not app_store.delete_printer(clean_ip):
            raise HTTPException(status_code=404, detail=f"Printer {clean_ip} not found")
        app_store.add_log(
            "remove_printer",
            "success",
            f"Removed printer {existing.name if existing else clean_ip} ({clean_ip}).",
            printer_ip=clean_ip,
            printer_name=existing.name if existing else None,
        )
        return {"status": "deleted", "ip": clean_ip}

    @app.post("/api/printers/{ip}/refresh", response_model=PrinterResponse, dependencies=[Depends(require_auth)])
    def refresh_printer(ip: str) -> PrinterResponse:
        try:
            clean_ip = validate_ipv4(ip)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        refreshed = refresh_printer_in_store(app_store, clean_ip)
        if not refreshed:
            raise HTTPException(status_code=404, detail=f"Printer {clean_ip} not found")
        result = app_store.get_printer(clean_ip)
        assert result is not None
        return result

    # ------------------------------------------------------------------
    # Auto-Discovery (mDNS + Subnet Scanner)
    # ------------------------------------------------------------------

    @app.post("/api/discover", response_model=list[PrinterResponse], dependencies=[Depends(require_auth)])
    def run_discovery(
        subnet: str | None = Query(default=None),
        body: DiscoverRequest | None = None,
    ) -> list[PrinterResponse]:
        target_subnet = subnet or (body.subnet if body else None)
        settings = app_store.get_settings()
        read_comm = (body.read_community if body and body.read_community else None) or settings.snmp_read_community

        try:
            if target_subnet and target_subnet.strip():
                found = scan_subnet(
                    target_subnet.strip(),
                    read_community=read_comm,
                    write_community=settings.snmp_write_community,
                    low_ink_threshold=settings.low_ink_threshold,
                )
                source_label = f"subnet {target_subnet.strip()}"
            else:
                found, source_label = discover_lan(
                    timeout=config.mdns_timeout,
                    read_community=read_comm,
                    write_community=settings.snmp_write_community,
                    low_ink_threshold=settings.low_ink_threshold,
                    fallback_local_subnet=True,
                    saved_subnets=settings.saved_subnets,
                )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            app_store.add_log("discovery", "error", f"Discovery failed: {exc}")
            raise HTTPException(status_code=500, detail=f"Discovery failed: {exc}") from exc

        for rec in found:
            app_store.upsert_printer(rec)

        app_store.add_log(
            "discovery",
            "success",
            f"Discovery via {source_label} found {len(found)} printer(s).",
        )
        return app_store.list_printers()

    # ------------------------------------------------------------------
    # Maintenance Actions (with HTTP 429 Cooldown Protection)
    # ------------------------------------------------------------------

    @app.post("/api/printers/{ip}/head-clean", response_model=ActionResponse, dependencies=[Depends(require_auth)])
    def head_clean(ip: str, body: HeadCleanRequest | None = None):
        try:
            clean_ip = validate_ipv4(ip)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        mode = body.mode if body else "all"
        strength = body.strength if body else "normal"
        result = trigger_head_clean(clean_ip, app_store, mode=mode, strength=strength)
        if result.status == "cooldown":
            return JSONResponse(status_code=429, content=result.model_dump())
        return result

    @app.post("/api/printers/{ip}/nozzle-check", response_model=ActionResponse, dependencies=[Depends(require_auth)])
    def nozzle_check(ip: str):
        try:
            clean_ip = validate_ipv4(ip)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        result = trigger_nozzle_check(clean_ip, app_store)
        if result.status == "cooldown":
            return JSONResponse(status_code=429, content=result.model_dump())
        return result

    @app.post("/api/printers/{ip}/reboot", response_model=ActionResponse, dependencies=[Depends(require_auth)])
    def reboot(
        ip: str,
        community: str | None = Query(default=None),
        body: RebootRequest | None = None,
    ):
        try:
            clean_ip = validate_ipv4(ip)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        target_community = community or (body.community if body else None)
        reset_type = body.reset_type if body else "cold"
        result = trigger_snmp_reboot(
            clean_ip,
            app_store,
            community=target_community,
            reset_type=reset_type,
        )
        if result.status == "cooldown":
            return JSONResponse(status_code=429, content=result.model_dump())
        return result

    # ------------------------------------------------------------------
    # Universal Document Printing (PDF, Images, DOCX, Text, Raw PCL/PS)
    # ------------------------------------------------------------------

    @app.get(
        "/api/printers/{ip}/capabilities",
        response_model=PrinterCapabilitiesResponse,
        dependencies=[Depends(require_auth)],
    )
    def printer_capabilities(ip: str) -> PrinterCapabilitiesResponse:
        try:
            clean_ip = validate_ipv4(ip)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return get_printer_capabilities(clean_ip, store=app_store)

    @app.post(
        "/api/printers/{ip}/print",
        response_model=PrintJobResponse,
        dependencies=[Depends(require_auth)],
    )
    async def print_file_endpoint(
        ip: str,
        file: UploadFile = File(...),
        copies: int = Form(default=1, ge=1, le=50),
        color_mode: ColorMode = Form(default="color"),
        paper_size: PaperSize = Form(default="a4"),
        sides: DuplexMode = Form(default="one-sided"),
        page_range: str | None = Form(default=None),
        fit_mode: FitMode = Form(default="fit"),
    ) -> PrintJobResponse:
        try:
            clean_ip = validate_ipv4(ip)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        content = await file.read()
        filename = file.filename or "document"
        return await asyncio.to_thread(
            print_uploaded_file,
            clean_ip,
            app_store,
            filename=filename,
            content=content,
            copies=copies,
            color_mode=color_mode,
            paper_size=paper_size,
            sides=sides,
            page_range=page_range,
            fit_mode=fit_mode,
        )

    @app.post(
        "/api/printers/{ip}/print-text",
        response_model=PrintJobResponse,
        dependencies=[Depends(require_auth)],
    )
    async def print_text_endpoint(ip: str, body: PrintTextRequest) -> PrintJobResponse:
        try:
            clean_ip = validate_ipv4(ip)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return await asyncio.to_thread(
            print_plain_text,
            clean_ip,
            app_store,
            text=body.text,
            title=body.title,
            copies=body.copies,
            color_mode=body.color_mode,
            paper_size=body.paper_size,
            sides=body.sides,
        )

    # ------------------------------------------------------------------
    # Scheduled Daily Head Clean Automation
    # ------------------------------------------------------------------

    @app.get(
        "/api/automation/daily-clean",
        response_model=DailyHeadCleanStatusResponse,
        dependencies=[Depends(require_auth)],
    )
    def get_daily_clean_automation() -> DailyHeadCleanStatusResponse:
        return scheduler.get_status(app_store)

    @app.put(
        "/api/automation/daily-clean",
        response_model=DailyHeadCleanStatusResponse,
        dependencies=[Depends(require_auth)],
    )
    def update_daily_clean_automation(
        body: DailyHeadCleanSchedule,
    ) -> DailyHeadCleanStatusResponse:
        app_store.update_daily_clean_schedule(body)
        tz_label = format_utc_offset(body.utc_offset_minutes)
        times_label = ", ".join(body.times)
        days_label = format_days_summary(body.days_of_week)
        state_word = "ENABLED" if body.enabled else "DISABLED"
        if body.target_ips:
            scope_word = f"{len(body.target_ips)} selected printer(s)"
        elif body.inkjet_only:
            scope_word = "inkjets only"
        else:
            scope_word = "all online printers"
        app_store.add_log(
            "automation_config",
            "success",
            (
                f"Scheduled head clean {state_word}: {times_label} ({tz_label}), {days_label}, "
                f"{body.mode} / {body.strength}, {scope_word}."
            ),
        )
        return scheduler.get_status(app_store)

    @app.post(
        "/api/automation/daily-clean/toggle",
        response_model=DailyHeadCleanStatusResponse,
        dependencies=[Depends(require_auth)],
    )
    def toggle_daily_clean_automation(
        body: DailyHeadCleanToggleRequest,
    ) -> DailyHeadCleanStatusResponse:
        state = app_store.set_daily_clean_enabled(body.enabled)
        sched = state.schedule
        tz_label = format_utc_offset(sched.utc_offset_minutes)
        times_label = ", ".join(sched.times)
        app_store.add_log(
            "automation_config",
            "success",
            (
                f"Scheduled head clean ({times_label} {tz_label}) "
                f"{'enabled' if sched.enabled else 'turned OFF'}."
            ),
        )
        return scheduler.get_status(app_store)

    @app.post(
        "/api/automation/daily-clean/run-now",
        response_model=DailyHeadCleanStatusResponse,
        dependencies=[Depends(require_auth)],
    )
    async def run_daily_clean_now(
        refresh: bool = Query(default=False),
    ) -> DailyHeadCleanStatusResponse:
        return await asyncio.to_thread(
            scheduler.execute_fleet_clean,
            app_store,
            trigger="manual",
            refresh_first=refresh,
        )

    # ------------------------------------------------------------------
    # Scheduled File Printing Automation (1 or more files, Daily/Weekly)
    # ------------------------------------------------------------------

    @app.get(
        "/api/automation/print-jobs",
        response_model=list[ScheduledPrintJobResponse],
        dependencies=[Depends(require_auth)],
    )
    def list_scheduled_print_jobs() -> list[ScheduledPrintJobResponse]:
        return print_runner.list_responses(app_store)

    @app.post(
        "/api/automation/print-jobs",
        response_model=ScheduledPrintJobResponse,
        status_code=201,
        dependencies=[Depends(require_auth)],
    )
    def create_scheduled_print_job(
        body: ScheduledPrintJobUpsertRequest,
    ) -> ScheduledPrintJobResponse:
        created = app_store.create_print_job(body)
        app_store.add_log(
            "scheduled_print_config",
            "success",
            (
                f"Created {created.frequency} print schedule '{created.name}' "
                f"({', '.join(created.times)} {format_utc_offset(created.utc_offset_minutes)})."
            ),
        )
        return print_runner.to_response(created)

    @app.put(
        "/api/automation/print-jobs/{job_id}",
        response_model=ScheduledPrintJobResponse,
        dependencies=[Depends(require_auth)],
    )
    def update_scheduled_print_job(
        job_id: str,
        body: ScheduledPrintJobUpsertRequest,
    ) -> ScheduledPrintJobResponse:
        updated = app_store.update_print_job(job_id, body)
        if not updated:
            raise HTTPException(status_code=404, detail=f"Print schedule '{job_id}' not found")
        app_store.add_log(
            "scheduled_print_config",
            "success",
            (
                f"Updated {updated.frequency} print schedule '{updated.name}' "
                f"({', '.join(updated.times)} {format_utc_offset(updated.utc_offset_minutes)}, "
                f"{format_days_summary(updated.days_of_week)})."
            ),
        )
        return print_runner.to_response(updated)

    @app.post(
        "/api/automation/print-jobs/{job_id}/toggle",
        response_model=ScheduledPrintJobResponse,
        dependencies=[Depends(require_auth)],
    )
    def toggle_scheduled_print_job(
        job_id: str,
        body: DailyHeadCleanToggleRequest,
    ) -> ScheduledPrintJobResponse:
        updated = app_store.set_print_job_enabled(job_id, body.enabled)
        if not updated:
            raise HTTPException(status_code=404, detail=f"Print schedule '{job_id}' not found")
        app_store.add_log(
            "scheduled_print_config",
            "success",
            f"Print schedule '{updated.name}' {'enabled' if updated.enabled else 'turned OFF'}.",
        )
        return print_runner.to_response(updated)

    @app.delete(
        "/api/automation/print-jobs/{job_id}",
        dependencies=[Depends(require_auth)],
    )
    def delete_scheduled_print_job(job_id: str) -> dict[str, str]:
        existing = app_store.get_print_job(job_id)
        if not app_store.delete_print_job(job_id):
            raise HTTPException(status_code=404, detail=f"Print schedule '{job_id}' not found")
        app_store.add_log(
            "scheduled_print_config",
            "success",
            f"Deleted print schedule '{existing.name if existing else job_id}'.",
        )
        return {"status": "deleted", "id": job_id}

    @app.post(
        "/api/automation/print-jobs/{job_id}/files",
        response_model=ScheduledPrintJobResponse,
        dependencies=[Depends(require_auth)],
    )
    async def upload_scheduled_print_files(
        job_id: str,
        files: list[UploadFile] = File(...),
    ) -> ScheduledPrintJobResponse:
        if not app_store.get_print_job(job_id):
            raise HTTPException(status_code=404, detail=f"Print schedule '{job_id}' not found")
        if not files:
            raise HTTPException(status_code=400, detail="At least one file is required.")

        uploaded_names: list[str] = []
        updated_job = None
        for upload in files:
            content = await upload.read()
            fname = upload.filename or "document"
            try:
                await asyncio.to_thread(validate_printable_file, fname, content)
                updated_job, meta = app_store.add_print_job_file(job_id, fname, content)
                uploaded_names.append(meta.filename)
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

        assert updated_job is not None
        app_store.add_log(
            "scheduled_print_config",
            "success",
            f"Attached {len(uploaded_names)} file(s) to '{updated_job.name}': {', '.join(uploaded_names)}.",
        )
        return print_runner.to_response(updated_job)

    @app.delete(
        "/api/automation/print-jobs/{job_id}/files/{file_id}",
        response_model=ScheduledPrintJobResponse,
        dependencies=[Depends(require_auth)],
    )
    def remove_scheduled_print_file(job_id: str, file_id: str) -> ScheduledPrintJobResponse:
        updated = app_store.remove_print_job_file(job_id, file_id)
        if not updated:
            raise HTTPException(status_code=404, detail="Print schedule or attached file not found")
        return print_runner.to_response(updated)

    @app.post(
        "/api/automation/print-jobs/{job_id}/run-now",
        response_model=ScheduledPrintJobResponse,
        dependencies=[Depends(require_auth)],
    )
    async def run_scheduled_print_job_now(job_id: str) -> ScheduledPrintJobResponse:
        res = await asyncio.to_thread(
            print_runner.execute_job,
            app_store,
            job_id,
            trigger="manual",
        )
        if not res:
            raise HTTPException(status_code=404, detail=f"Print schedule '{job_id}' not found")
        return res

    # ------------------------------------------------------------------
    # Activity Logs, Settings & Demo Fleet
    # ------------------------------------------------------------------

    @app.get("/api/logs", response_model=list[ActivityLogEntry], dependencies=[Depends(require_auth)])
    def get_logs(limit: int = Query(default=50, ge=1, le=200)) -> list[ActivityLogEntry]:
        return app_store.get_logs(limit=limit)

    @app.delete("/api/logs", dependencies=[Depends(require_auth)])
    def clear_logs() -> dict[str, str]:
        app_store.clear_logs()
        return {"status": "cleared"}

    @app.get("/api/settings", response_model=SettingsResponse, dependencies=[Depends(require_auth)])
    def get_settings() -> SettingsResponse:
        s = app_store.get_settings()
        return SettingsResponse(**s.model_dump(), auth_enabled=bool(password))

    @app.put("/api/settings", response_model=SettingsResponse, dependencies=[Depends(require_auth)])
    def update_settings(body: RuntimeSettings) -> SettingsResponse:
        updated = app_store.update_settings(body)
        app_store.add_log(
            "settings",
            "success",
            (
                f"Updated cooldowns (Head Clean {updated.head_clean_cooldown_seconds}s, "
                f"Nozzle Check {updated.nozzle_check_cooldown_seconds}s, "
                f"Reboot {updated.reboot_cooldown_seconds}s)."
            ),
        )
        return SettingsResponse(**updated.model_dump(), auth_enabled=bool(password))

    @app.post("/api/demo/load", response_model=list[PrinterResponse], dependencies=[Depends(require_auth)])
    def load_demo() -> list[PrinterResponse]:
        app_store.load_demo_fleet()
        return app_store.list_printers()

    @app.delete("/api/demo", response_model=list[PrinterResponse], dependencies=[Depends(require_auth)])
    def clear_demo() -> list[PrinterResponse]:
        removed = app_store.clear_demo_printers()
        if removed:
            app_store.add_log("demo_clear", "success", f"Removed {removed} simulated printer(s).")
        return app_store.list_printers()

    # ------------------------------------------------------------------
    # React SPA Static Serving
    # ------------------------------------------------------------------

    assets_dir = STATIC_DIR / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def serve_spa(request: Request, full_path: str):
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="API endpoint not found")
        if full_path:
            candidate = (STATIC_DIR / full_path).resolve()
            try:
                candidate.relative_to(STATIC_DIR.resolve())
                if candidate.is_file():
                    return FileResponse(candidate)
            except ValueError:
                pass
        index_html = STATIC_DIR / "index.html"
        if index_html.is_file():
            return FileResponse(index_html)
        return HTMLResponse(
            content=(
                "<html><body style='font-family:sans-serif;background:#0b0f17;color:#e2e8f0;padding:2rem'>"
                "<h1>Epson Network Printer Manager API</h1>"
                "<p>Backend is running. Build the React frontend with <code>cd frontend && npm install && npm run build</code> "
                "(or run via Docker) to serve the web dashboard here.</p>"
                "<p>API docs: <a style='color:#38bdf8' href='/docs'>/docs</a></p>"
                "</body></html>"
            ),
            status_code=200,
        )

    return app


app = create_app()
