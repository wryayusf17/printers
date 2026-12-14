"""FastAPI integration tests covering discovery, ink telemetry, cooldown 429, settings, and auth."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app
from app.store import PrinterStore


def _make_client(tmp_path: Path, password: str = "") -> TestClient:
    store = PrinterStore(state_file=tmp_path / "state.json")
    app = create_app(
        store=store,
        discover_on_startup=False,
        dashboard_password=password,
        enable_scheduler=False,
    )
    return TestClient(app)


def test_health_and_demo_fleet_lifecycle(tmp_path: Path):
    with _make_client(tmp_path) as client:
        r = client.get("/api/health")
        assert r.status_code == 200
        assert r.json()["status"] == "ok"
        assert r.json()["printers_count"] == 0

        # Load demo fleet
        loaded = client.post("/api/demo/load")
        assert loaded.status_code == 200
        printers = loaded.json()
        assert len(printers) == 3
        assert any(p["has_low_ink"] for p in printers)
        assert all(len(p["ink_levels"]) == 5 for p in printers)

        target_ip = printers[0]["ip"]

        # Head clean succeeds first time
        clean1 = client.post(f"/api/printers/{target_ip}/head-clean", json={"mode": "all"})
        assert clean1.status_code == 200
        body1 = clean1.json()
        assert body1["status"] == "success"
        assert body1["cooldown_remaining_seconds"] > 0
        assert body1["printer"]["head_clean_count_24h"] == 1

        # Second immediate head clean returns HTTP 429 Too Many Requests
        clean2 = client.post(f"/api/printers/{target_ip}/head-clean", json={"mode": "black"})
        assert clean2.status_code == 429
        body2 = clean2.json()
        assert body2["status"] == "cooldown"
        assert body2["cooldown_remaining_seconds"] > 0

        # Nozzle check succeeds then enters cooldown
        nc1 = client.post(f"/api/printers/{target_ip}/nozzle-check")
        assert nc1.status_code == 200
        nc2 = client.post(f"/api/printers/{target_ip}/nozzle-check")
        assert nc2.status_code == 429

        # Reboot succeeds then enters cooldown
        rb1 = client.post(f"/api/printers/{target_ip}/reboot", json={"reset_type": "warm"})
        assert rb1.status_code == 200
        rb2 = client.post(f"/api/printers/{target_ip}/reboot", json={"reset_type": "cold"})
        assert rb2.status_code == 429

        # Activity logs captured everything
        logs = client.get("/api/logs").json()
        assert len(logs) >= 6
        assert any(entry["status"] == "cooldown" for entry in logs)

        # Clear demo fleet
        cleared = client.delete("/api/demo")
        assert cleared.status_code == 200
        assert cleared.json() == []


def test_validation_settings_and_printer_update(tmp_path: Path):
    with _make_client(tmp_path) as client:
        # Invalid IP rejected
        bad_ip = client.post("/api/printers/not-an-ip/head-clean")
        assert bad_ip.status_code == 400

        # Oversized subnet rejected cleanly
        huge_subnet = client.post("/api/discover?subnet=10.0.0.0/8")
        assert huge_subnet.status_code == 400

        # Update runtime settings
        put_res = client.put(
            "/api/settings",
            json={
                "head_clean_cooldown_seconds": 900,
                "nozzle_check_cooldown_seconds": 45,
                "reboot_cooldown_seconds": 180,
                "low_ink_threshold": 25,
                "snmp_read_community": "public",
                "snmp_write_community": "private",
                "auto_refresh_seconds": 30,
            },
        )
        assert put_res.status_code == 200
        assert put_res.json()["head_clean_cooldown_seconds"] == 900

        # Load demo, rename printer, delete printer
        printers = client.post("/api/demo/load").json()
        ip = printers[0]["ip"]
        patched = client.patch(f"/api/printers/{ip}", json={"name": "Lobby Main Epson"})
        assert patched.status_code == 200
        assert patched.json()["name"] == "Lobby Main Epson"

        deleted = client.delete(f"/api/printers/{ip}")
        assert deleted.status_code == 200
        assert client.get(f"/api/printers/{ip}").status_code == 404


def test_optional_password_authentication(tmp_path: Path):
    with _make_client(tmp_path, password="super-secret-password") as client:
        status_unauth = client.get("/api/auth/status").json()
        assert status_unauth == {"auth_enabled": True, "authenticated": False}

        # Protected endpoints require token
        assert client.get("/api/printers").status_code == 401

        # Wrong password rejected
        bad_login = client.post("/api/auth/login", json={"password": "wrong"})
        assert bad_login.status_code == 401

        # Correct password issues bearer token
        ok_login = client.post("/api/auth/login", json={"password": "super-secret-password"})
        assert ok_login.status_code == 200
        token = ok_login.json()["token"]
        headers = {"Authorization": f"Bearer {token}"}

        assert client.get("/api/auth/status", headers=headers).json()["authenticated"] is True
        assert client.get("/api/printers", headers=headers).status_code == 200


def test_spa_static_assets_served(tmp_path: Path):
    import re
    from app.main import STATIC_DIR

    index_file = STATIC_DIR / "index.html"
    if not index_file.is_file():
        return

    with _make_client(tmp_path) as client:
        root = client.get("/")
        assert root.status_code == 200
        assert 'id="root"' in root.text
        assets = re.findall(r'/assets/[^"]+', root.text)
        assert len(assets) >= 2
        for asset_path in assets:
            res = client.get(asset_path)
            assert res.status_code == 200
            assert len(res.content) > 0


def test_print_file_and_text_endpoints(tmp_path: Path):
    import io
    from PIL import Image

    with _make_client(tmp_path) as client:
        printers = client.post("/api/demo/load").json()
        ip = printers[0]["ip"]
        initial_pages = printers[0]["page_count"]

        # Capabilities endpoint on demo printer
        caps = client.get(f"/api/printers/{ip}/capabilities")
        assert caps.status_code == 200
        assert caps.json()["supports_pwg_raster"] is True
        assert caps.json()["color_supported"] is True

        # Invalid IP rejected
        assert client.get("/api/printers/bad-ip/capabilities").status_code == 400
        assert client.post("/api/printers/bad-ip/print-text", json={"text": "hi"}).status_code == 400

        # Upload 2-page PDF with page_range="2"
        p1 = Image.new("RGB", (200, 280), (255, 255, 255))
        p2 = Image.new("RGB", (200, 280), (200, 220, 255))
        pdf_buf = io.BytesIO()
        p1.save(pdf_buf, format="PDF", save_all=True, append_images=[p2])
        pdf_res = client.post(
            f"/api/printers/{ip}/print",
            files={"file": ("report.pdf", pdf_buf.getvalue(), "application/pdf")},
            data={"copies": "2", "color_mode": "color", "paper_size": "a4", "page_range": "2"},
        )
        assert pdf_res.status_code == 200
        body = pdf_res.json()
        assert body["status"] == "success"
        assert body["pages"] == 1
        assert body["copies"] == 2
        assert body["printer"]["page_count"] == initial_pages + 2

        # Upload PNG image
        png_buf = io.BytesIO()
        p2.save(png_buf, format="PNG")
        png_res = client.post(
            f"/api/printers/{ip}/print",
            files={"file": ("chart.png", png_buf.getvalue(), "image/png")},
            data={"copies": "1", "fit_mode": "fill"},
        )
        assert png_res.status_code == 200
        assert png_res.json()["status"] == "success"

        # Empty file returns error payload cleanly
        empty_res = client.post(
            f"/api/printers/{ip}/print",
            files={"file": ("empty.txt", b"", "text/plain")},
        )
        assert empty_res.status_code == 200
        assert empty_res.json()["status"] == "error"

        # Unsupported binary file rejected cleanly
        bin_res = client.post(
            f"/api/printers/{ip}/print",
            files={"file": ("archive.bin", b"\x00\x01\x02\x03binary", "application/octet-stream")},
        )
        assert bin_res.status_code == 200
        assert bin_res.json()["status"] == "error"

        # Quick Print Text endpoint
        txt_res = client.post(
            f"/api/printers/{ip}/print-text",
            json={
                "title": "Lab Label",
                "text": "Sample #1042\nStatus: Ready for pickup",
                "copies": 1,
                "color_mode": "monochrome",
                "paper_size": "a4",
                "sides": "one-sided",
            },
        )
        assert txt_res.status_code == 200
        assert txt_res.json()["status"] == "success"
        assert txt_res.json()["pages"] == 1

        # Activity logs record print_job entries
        logs = client.get("/api/logs").json()
        assert any(entry["action"] == "print_job" and entry["status"] == "success" for entry in logs)


def test_daily_head_clean_automation_endpoints(tmp_path: Path):
    with _make_client(tmp_path) as client:
        client.post("/api/demo/load")

        # Initial status
        r0 = client.get("/api/automation/daily-clean")
        assert r0.status_code == 200
        d0 = r0.json()
        assert d0["schedule"]["time"] == "08:00"
        assert d0["schedule"]["mode"] == "all"
        assert d0["schedule"]["strength"] == "normal"
        assert d0["eligible_printers"] == 3

        # Configure multi-time schedule + specific days & check server clock
        r1 = client.put(
            "/api/automation/daily-clean",
            json={
                "enabled": True,
                "time": "08:00",
                "times": ["14:00", "08:00"],
                "days_of_week": [0, 1, 2, 3, 4, 5, 6],
                "utc_offset_minutes": 180,
                "mode": "all",
                "strength": "normal",
                "inkjet_only": True,
                "target_ips": [],
            },
        )
        assert r1.status_code == 200
        d1 = r1.json()
        assert d1["schedule"]["enabled"] is True
        assert d1["schedule"]["times"] == ["08:00", "14:00"]
        assert d1["next_run_at"] is not None
        assert d1["server_time_local"] is not None
        assert "(UTC+03:00)" in d1["next_run_local"]

        # Toggle switch OFF
        r_off = client.post("/api/automation/daily-clean/toggle", json={"enabled": False})
        assert r_off.status_code == 200
        assert r_off.json()["schedule"]["enabled"] is False
        assert r_off.json()["next_run_at"] is None

        # Toggle switch ON again
        r_on = client.post("/api/automation/daily-clean/toggle", json={"enabled": True})
        assert r_on.status_code == 200
        assert r_on.json()["schedule"]["enabled"] is True
        assert r_on.json()["next_run_at"] is not None

        # Manual Run Now across all 3 online demo inkjets
        r_run = client.post("/api/automation/daily-clean/run-now")
        assert r_run.status_code == 200
        run_data = r_run.json()
        assert run_data["last_run_status"] == "success"
        assert run_data["last_run_succeeded"] == 3
        assert run_data["last_run_total"] == 3

        logs = client.get("/api/logs").json()
        assert any(entry["action"] == "scheduled_head_clean" for entry in logs)


def test_scheduled_print_jobs_crud_files_and_run_now(tmp_path: Path):
    import io
    from PIL import Image

    with _make_client(tmp_path) as client:
        printers = client.post("/api/demo/load").json()
        ip = printers[0]["ip"]

        # Create a daily print schedule
        create_res = client.post(
            "/api/automation/print-jobs",
            json={
                "name": "Morning 2-File Pack",
                "enabled": True,
                "frequency": "daily",
                "times": ["08:00", "14:00"],
                "days_of_week": [0, 1, 2, 3, 4, 5, 6],
                "utc_offset_minutes": 180,
                "target_ips": [ip],
                "copies": 1,
                "color_mode": "color",
                "paper_size": "a4",
                "sides": "one-sided",
            },
        )
        assert create_res.status_code == 201
        job = create_res.json()
        job_id = job["id"]
        assert job["times"] == ["08:00", "14:00"]
        assert job["files"] == []

        # Upload 2 files at once (PDF + PNG)
        pdf_buf = io.BytesIO()
        Image.new("RGB", (200, 280), (255, 255, 255)).save(pdf_buf, format="PDF")
        png_buf = io.BytesIO()
        Image.new("RGB", (200, 200), (40, 140, 220)).save(png_buf, format="PNG")

        up_res = client.post(
            f"/api/automation/print-jobs/{job_id}/files",
            files=[
                ("files", ("sheet1.pdf", pdf_buf.getvalue(), "application/pdf")),
                ("files", ("sheet2.png", png_buf.getvalue(), "image/png")),
            ],
        )
        assert up_res.status_code == 200
        job_with_files = up_res.json()
        assert len(job_with_files["files"]) == 2
        assert job_with_files["next_run_at"] is not None

        # Unsupported binary file rejected with 400
        bad_up = client.post(
            f"/api/automation/print-jobs/{job_id}/files",
            files=[("files", ("bad.bin", b"\x00\x01\x02\x03", "application/octet-stream"))],
        )
        assert bad_up.status_code == 400

        # Switch to Weekly (Mon & Thu) via PUT
        upd_res = client.put(
            f"/api/automation/print-jobs/{job_id}",
            json={
                "name": "Weekly 2-File Pack",
                "enabled": True,
                "frequency": "weekly",
                "times": ["09:00"],
                "days_of_week": [0, 3],
                "utc_offset_minutes": 180,
                "target_ips": [ip],
                "copies": 2,
                "color_mode": "monochrome",
                "paper_size": "a4",
                "sides": "one-sided",
            },
        )
        assert upd_res.status_code == 200
        assert upd_res.json()["frequency"] == "weekly"
        assert upd_res.json()["days_of_week"] == [0, 3]
        assert len(upd_res.json()["files"]) == 2

        # Toggle OFF & back ON
        off_res = client.post(f"/api/automation/print-jobs/{job_id}/toggle", json={"enabled": False})
        assert off_res.status_code == 200
        assert off_res.json()["enabled"] is False
        assert off_res.json()["next_run_at"] is None

        on_res = client.post(f"/api/automation/print-jobs/{job_id}/toggle", json={"enabled": True})
        assert on_res.status_code == 200
        assert on_res.json()["enabled"] is True

        # Run Now prints both attached files
        run_res = client.post(f"/api/automation/print-jobs/{job_id}/run-now")
        assert run_res.status_code == 200
        assert run_res.json()["last_run_status"] == "success"
        assert "2 file(s)" in run_res.json()["last_run_summary"]

        # Remove one file, then delete schedule
        f1_id = job_with_files["files"][0]["id"]
        rm_file = client.delete(f"/api/automation/print-jobs/{job_id}/files/{f1_id}")
        assert rm_file.status_code == 200
        assert len(rm_file.json()["files"]) == 1

        del_res = client.delete(f"/api/automation/print-jobs/{job_id}")
        assert del_res.status_code == 200
        assert client.get("/api/automation/print-jobs").json() == []

