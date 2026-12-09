"""Tests for printer telemetry (ink levels), ESC/P2 TCP 9100 payloads, SNMP reboot, and cooldowns."""

from __future__ import annotations

import socket
import threading
from pathlib import Path

from app.printer_service import (
    ESCP_ENTER_REMOTE,
    ESCP_EXIT_REMOTE,
    OID_PRT_GENERAL_RESET,
    RESET_NVRAM,
    RESET_POWER_CYCLE,
    build_brother_head_clean_payload,
    build_brother_nozzle_check_payload,
    build_head_clean_payload,
    build_nozzle_check_payload,
    build_pcl_cleaning_page_payload,
    build_pcl_color_test_page_payload,
    detect_vendor,
    fetch_ink_levels,
    parse_brother_device_model,
    parse_brother_maintenance_levels,
    parse_epson_st2_maintenance_box,
    probe_printer,
    trigger_head_clean,
    trigger_nozzle_check,
    trigger_snmp_reboot,
)
from app.models import PrinterRecord
from app.store import PrinterStore
from tests.test_snmp_client import MockSnmpAgent


class MockTcpPrinter:
    """Captures raw TCP 9100 command payloads locally."""

    def __init__(self):
        self.received: list[bytes] = []
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self.port = self._sock.getsockname()[1]
        self._sock.listen(5)
        self._sock.settimeout(0.1)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=2)
        self._sock.close()

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _addr = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                conn.settimeout(1.0)
                chunks = []
                while True:
                    try:
                        chunk = conn.recv(4096)
                        if not chunk:
                            break
                        chunks.append(chunk)
                    except socket.timeout:
                        break
                self.received.append(b"".join(chunks))


def test_escp2_remote_mode_payload_bytes():
    all_clean = build_head_clean_payload("all")
    assert b"@EJL 1284.4\n" in all_clean
    assert b"\x1b(R\x08\x00\x00REMOTE1" in all_clean
    assert b"CH\x02\x00\x00\x00" in all_clean
    assert b"JE\x01\x00\x00" in all_clean
    assert b"\x0c" not in all_clean  # Head clean must not feed a blank page

    black_clean = build_head_clean_payload("black")
    assert b"CH\x02\x00\x01\x00" in black_clean

    color_clean = build_head_clean_payload("color")
    assert b"CH\x02\x00\x02\x00" in color_clean

    nozzle = build_nozzle_check_payload()
    assert b"NC\x02\x00\x00\x00" in nozzle
    assert ESCP_EXIT_REMOTE + b"\x0c" in nozzle  # Form Feed ejects the nozzle check page immediately
    assert b"JE\x01\x00\x00" in nozzle


def test_fetch_ink_levels_and_probe_printer_full_telemetry():
    mib = {
        "1.3.6.1.2.1.1.1.0": b"EPSON WF-C5890 Series",
        "1.3.6.1.2.1.1.3.0": 360000,  # 3600 seconds
        "1.3.6.1.2.1.1.5.0": b"EPSON-WFC5890",
        "1.3.6.1.2.1.25.3.2.1.5.1": 2,  # running
        "1.3.6.1.2.1.25.3.5.1.1.1": 3,  # idle
        "1.3.6.1.2.1.43.5.1.1.17.1": b"X8M9103341",
        "1.3.6.1.2.1.43.10.2.1.4.1.1": 24510,
        "1.3.6.1.2.1.43.16.5.1.2.1.1": b"Ready to print\x00",
        # Colorants
        "1.3.6.1.2.1.43.12.1.1.4.1.1": b"black",
        "1.3.6.1.2.1.43.12.1.1.4.1.2": b"cyan",
        "1.3.6.1.2.1.43.12.1.1.4.1.3": b"yellow",
        # Supplies descriptions
        "1.3.6.1.2.1.43.11.1.1.6.1.1": b"Black Ink Pack\x00",
        "1.3.6.1.2.1.43.11.1.1.6.1.2": b"Cyan Ink Pack\x00",
        "1.3.6.1.2.1.43.11.1.1.6.1.3": b"Yellow Ink Pack\x00",
        "1.3.6.1.2.1.43.11.1.1.6.1.4": b"Maintenance Box\x00",
        # Colorant indices
        "1.3.6.1.2.1.43.11.1.1.3.1.1": 1,
        "1.3.6.1.2.1.43.11.1.1.3.1.2": 2,
        "1.3.6.1.2.1.43.11.1.1.3.1.3": 3,
        "1.3.6.1.2.1.43.11.1.1.3.1.4": 0,
        # Supply classes (3=consumed, 4=receptacle)
        "1.3.6.1.2.1.43.11.1.1.4.1.1": 3,
        "1.3.6.1.2.1.43.11.1.1.4.1.2": 3,
        "1.3.6.1.2.1.43.11.1.1.4.1.3": 3,
        "1.3.6.1.2.1.43.11.1.1.4.1.4": 4,
        # Max capacities
        "1.3.6.1.2.1.43.11.1.1.8.1.1": 100,
        "1.3.6.1.2.1.43.11.1.1.8.1.2": 100,
        "1.3.6.1.2.1.43.11.1.1.8.1.3": 100,
        "1.3.6.1.2.1.43.11.1.1.8.1.4": 100,
        # Current levels
        "1.3.6.1.2.1.43.11.1.1.9.1.1": 75,
        "1.3.6.1.2.1.43.11.1.1.9.1.2": 8,
        "1.3.6.1.2.1.43.11.1.1.9.1.3": -3,  # some remaining
        "1.3.6.1.2.1.43.11.1.1.9.1.4": 15,
    }
    agent = MockSnmpAgent(mib)
    tcp_printer = MockTcpPrinter()
    agent.start()
    tcp_printer.start()
    try:
        supplies = fetch_ink_levels("127.0.0.1", low_ink_threshold=20, snmp_port=agent.port, timeout=1.0)
        assert len(supplies) == 4
        assert supplies[0].color_key == "black" and supplies[0].level == 75 and supplies[0].status == "ok"
        assert supplies[1].color_key == "cyan" and supplies[1].level == 8 and supplies[1].status == "critical"
        assert supplies[2].color_key == "yellow" and supplies[2].level is None and supplies[2].status == "ok_unknown_exact"
        assert supplies[3].is_waste_receptacle is True and supplies[3].level == 15 and supplies[3].status == "low"

        record = probe_printer("127.0.0.1", port=tcp_printer.port, snmp_port=agent.port, timeout=1.0)
        assert record.online is True
        assert record.name == "EPSON-WFC5890"
        assert record.model == "EPSON WF-C5890 Series"
        assert record.serial_number == "X8M9103341"
        assert record.page_count == 24510
        assert record.uptime_seconds == 3600
        assert record.health == "idle"
        assert record.status_message == "Ready to print"
        assert len(record.ink_levels) == 4
    finally:
        agent.stop()
        tcp_printer.stop()


def test_head_clean_nozzle_check_and_cooldown_persistence(tmp_path: Path):
    state_file = tmp_path / "state.json"
    store = PrinterStore(state_file=state_file)
    tcp_printer = MockTcpPrinter()
    tcp_printer.start()
    try:
        # First head clean succeeds and sends exact ESC/P2 bytes
        res1 = trigger_head_clean("127.0.0.1", store, mode="black", port=tcp_printer.port)
        assert res1.status == "success"
        assert res1.cooldown_remaining_seconds > 0
        assert tcp_printer.received[-1] == build_head_clean_payload("black")

        # Immediate second head clean is blocked by cooldown
        res2 = trigger_head_clean("127.0.0.1", store, mode="all", port=tcp_printer.port)
        assert res2.status == "cooldown"
        assert res2.cooldown_remaining_seconds > 0
        assert len(tcp_printer.received) == 1  # No duplicate packet sent!

        # Reload store from disk — cooldown MUST persist across restarts
        reloaded = PrinterStore(state_file=state_file)
        res3 = trigger_head_clean("127.0.0.1", reloaded, mode="all", port=tcp_printer.port)
        assert res3.status == "cooldown"
        printer_resp = reloaded.get_printer("127.0.0.1")
        assert printer_resp is not None
        assert printer_resp.head_clean_count_24h == 1

        # Nozzle check uses separate cooldown bucket and succeeds
        nc1 = trigger_nozzle_check("127.0.0.1", reloaded, port=tcp_printer.port)
        assert nc1.status == "success"
        assert tcp_printer.received[-1] == build_nozzle_check_payload()
        nc2 = trigger_nozzle_check("127.0.0.1", reloaded, port=tcp_printer.port)
        assert nc2.status == "cooldown"
    finally:
        tcp_printer.stop()


def test_failed_head_clean_rolls_back_cooldown(tmp_path: Path):
    store = PrinterStore(state_file=tmp_path / "state.json")
    # Pick an unbound local port so TCP connect fails immediately
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        closed_port = s.getsockname()[1]

    res = trigger_head_clean("127.0.0.1", store, mode="all", port=closed_port)
    assert res.status == "error"
    cd = store.check_cooldown("127.0.0.1", "head_clean")
    assert cd.active is False


def test_snmp_reboot_cold_and_warm(tmp_path: Path):
    store = PrinterStore(state_file=tmp_path / "state.json")
    agent = MockSnmpAgent({OID_PRT_GENERAL_RESET: 3}, write_comm="secret")
    agent.start()
    try:
        # Wrong community fails and rolls back cooldown
        bad = trigger_snmp_reboot("127.0.0.1", store, community="wrong", reset_type="cold", snmp_port=agent.port)
        assert bad.status == "error"
        assert store.check_cooldown("127.0.0.1", "reboot").active is False

        # Valid write community triggers cold reboot (4)
        ok = trigger_snmp_reboot("127.0.0.1", store, community="secret", reset_type="cold", snmp_port=agent.port)
        assert ok.status == "success"
        assert agent.writes == [(OID_PRT_GENERAL_RESET, RESET_POWER_CYCLE)]

        # Second immediate reboot blocked by cooldown
        blocked = trigger_snmp_reboot("127.0.0.1", store, community="secret", reset_type="warm", snmp_port=agent.port)
        assert blocked.status == "cooldown"
        assert RESET_NVRAM == 5
    finally:
        agent.stop()


def test_vendor_detection_brother_parsing_and_head_clean_guard(tmp_path: Path):
    assert detect_vendor(sys_object_id="1.3.6.1.4.1.2435.2.3.9.1") == "brother"
    assert detect_vendor(sys_object_id="1.3.6.1.4.1.1248.1.1.3.1") == "epson"
    assert detect_vendor(model="Canon MF642C/643C/644C /P") == "canon"
    assert detect_vendor(model="Xerox DocuCentre SC2020") == "xerox"

    assert (
        parse_brother_device_model("MFG:Brother;CMD:HBP,PJL,URF;MDL:DCP-T720DW;CLS:PRINTER;")
        == "Brother DCP-T720DW"
    )

    real_brother_bytes = (
        b"1\x01\x04\x00\x00\x00\x012\x01\x04\x00\x00\x00\x01"
        b"o\x01\x04\x00\x00#("
        b"p\x01\x04\x00\x00\"\xc4"
        b"q\x01\x04\x00\x00#\xf0"
        b"r\x01\x04\x00\x00$\xb8"
        b"\x81\x01\x04\x00\x00\x00Z"
        b"\x82\x01\x04\x00\x00\x00Y"
        b"\x83\x01\x04\x00\x00\x00\\"
        b"\x84\x01\x04\x00\x00\x00^\xff"
    )
    assert parse_brother_maintenance_levels(real_brother_bytes) == {
        "black": 90,
        "cyan": 89,
        "magenta": 92,
        "yellow": 94,
    }

    # Brother raw TCP 9100 PJL commands work natively with cooldowns
    assert (
        build_brother_head_clean_payload("all", "normal")
        == b"\x1b%-12345X@PJL EXECUTE NORMALPURGE=ALL\r\n\x1b%-12345X"
    )
    assert (
        build_brother_head_clean_payload("black", "strong")
        == b"\x1b%-12345X@PJL EXECUTE POWERPURGE=BLACK\r\n\x1b%-12345X"
    )
    assert (
        build_brother_head_clean_payload("color", "strongest")
        == b"\x1b%-12345X@PJL EXECUTE SUPERPOWERPURGE=COLOR\r\n\x1b%-12345X"
    )
    assert (
        build_brother_nozzle_check_payload()
        == b"\x1b%-12345X@PJL EXECUTE PINCHKPRINT\r\n\x1b%-12345X"
    )

    store = PrinterStore(state_file=tmp_path / "state.json")
    tcp_printer = MockTcpPrinter()
    tcp_printer.start()
    try:
        store.upsert_printer(
            PrinterRecord(
                ip="127.0.0.1",
                name="BRW38D57A17A791",
                model="Brother DCP-T720DW",
                vendor="brother",
                port=tcp_printer.port,
            )
        )
        res = trigger_head_clean("127.0.0.1", store, mode="black", strength="strong")
        assert res.status == "success"
        assert tcp_printer.received[-1] == b"\x1b%-12345X@PJL EXECUTE POWERPURGE=BLACK\r\n\x1b%-12345X"

        # Cooldown blocks immediate second clean
        blocked = trigger_head_clean("127.0.0.1", store, mode="all", strength="normal")
        assert blocked.status == "cooldown"

        # Nozzle check sends PINCHKPRINT
        nc = trigger_nozzle_check("127.0.0.1", store)
        assert nc.status == "success"
        assert tcp_printer.received[-1] == b"\x1b%-12345X@PJL EXECUTE PINCHKPRINT\r\n\x1b%-12345X"
    finally:
        tcp_printer.stop()

    # Canon / PCL5c color laser direct actions work over raw TCP 9100
    canon_test = build_pcl_color_test_page_payload(
        printer_name="clinic printer", model="Canon MF642C/643C/644C /P", ip="10.2.10.196"
    )
    assert b"@PJL ENTER LANGUAGE=PCL" in canon_test
    assert b"\x1b*r-4U" in canon_test
    assert b"\x0c" in canon_test

    canon_clean = build_pcl_cleaning_page_payload("all", printer_name="clinic printer", ip="10.2.10.196")
    assert b"LASER DRUM & FUSER CLEANING SHEET" in canon_clean
    assert b"\x0c" in canon_clean

    canon_reset = build_pcl_cleaning_page_payload("color", printer_name="clinic printer", ip="10.2.10.196")
    assert b"@PJL RESET\r\n" in canon_reset
    assert b"\x0c" not in canon_reset

    tcp_canon = MockTcpPrinter()
    tcp_canon.start()
    try:
        store.upsert_printer(
            PrinterRecord(
                ip="127.0.0.1",
                name="clinic printer",
                model="Canon MF642C/643C/644C /P",
                vendor="canon",
                port=tcp_canon.port,
            ),
            preserve_user_fields=False,
        )
        c_test = trigger_nozzle_check("127.0.0.1", store)
        assert c_test.status == "success"
        assert b"CMYK COLOR DIAGNOSTIC TEST PAGE" in tcp_canon.received[-1]
    finally:
        tcp_canon.stop()

    # Epson @BDC ST2 maintenance box remaining % parser
    epson_st2_wfc5890 = b"\x00@BDC ST2\r\ni\x00\x01\x01\x04\x06\x02\x01\x01\n\x03\x11\x00\x04\r\x019\x0f\r\x03\x01\x00d"
    epson_st2_wfc5710 = b"\x00@BDC ST2\r\nd\x00\x01\x01\x04\x06\x02\x01\x01\r\x01\\\x0f\r\x03\x01\x00d"
    assert parse_epson_st2_maintenance_box(epson_st2_wfc5890) == 57
    assert parse_epson_st2_maintenance_box(epson_st2_wfc5710) == 92

