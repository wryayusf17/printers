"""Unit tests for pure-Python ASN.1 BER SNMPv1/v2c client against a live local UDP mock agent."""

from __future__ import annotations

import socket
import threading
from typing import Any

import pytest

from app.snmp_client import (
    PDU_GET_NEXT_REQUEST,
    PDU_GET_REQUEST,
    PDU_GET_RESPONSE,
    PDU_SET_REQUEST,
    SNMP_V1,
    TAG_INTEGER,
    TAG_OCTET_STRING,
    TAG_OID,
    TAG_SEQUENCE,
    SnmpProtocolError,
    SnmpTimeoutError,
    _decode_tlv,
    _encode_tlv,
    decode_oid,
    decode_snmp_text,
    encode_integer,
    encode_null,
    encode_octet_string,
    encode_oid,
    encode_sequence,
    snmp_get,
    snmp_get_many,
    snmp_set_int,
    snmp_walk,
)


def _oid_sort_key(oid: str) -> tuple[int, ...]:
    return tuple(int(p) for p in oid.strip(".").split("."))


def _encode_any(val: Any) -> bytes:
    if isinstance(val, int):
        return encode_integer(val)
    if isinstance(val, (bytes, str)):
        return encode_octet_string(val)
    return encode_null()


class MockSnmpAgent:
    """Minimal RFC 1157 SNMPv1 UDP responder for deterministic local testing."""

    def __init__(self, mib: dict[str, Any], read_comm: str = "public", write_comm: str = "private"):
        self.mib = dict(mib)
        self.read_comm = read_comm
        self.write_comm = write_comm
        self.writes: list[tuple[str, Any]] = []
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock.bind(("127.0.0.1", 0))
        self.port = self._sock.getsockname()[1]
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
                data, addr = self._sock.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                break
            resp = self._handle_packet(data)
            if resp:
                self._sock.sendto(resp, addr)

    def _handle_packet(self, data: bytes) -> bytes | None:
        _tag, body, _ = _decode_tlv(data, 0)
        pos = 0
        _vtag, vbody, pos = _decode_tlv(body, pos)
        _ctag, cbody, pos = _decode_tlv(body, pos)
        pdu_tag, pdu_body, _ = _decode_tlv(body, pos)

        version = int.from_bytes(vbody, "big", signed=True)
        community = cbody.decode("utf-8", errors="replace")

        ppos = 0
        _, req_body, ppos = _decode_tlv(pdu_body, ppos)
        _, _, ppos = _decode_tlv(pdu_body, ppos)
        _, _, ppos = _decode_tlv(pdu_body, ppos)
        _, vbs_body, _ = _decode_tlv(pdu_body, ppos)
        req_id = int.from_bytes(req_body, "big", signed=True)

        req_vbs: list[tuple[str, int, bytes]] = []
        vpos = 0
        while vpos < len(vbs_body):
            _, vb_body, vpos = _decode_tlv(vbs_body, vpos)
            _, oid_body, ipos = _decode_tlv(vb_body, 0)
            val_tag, val_body, _ = _decode_tlv(vb_body, ipos)
            req_vbs.append((decode_oid(oid_body), val_tag, val_body))

        error_status = 0
        error_index = 0
        resp_vbs: list[bytes] = []

        if pdu_tag == PDU_GET_REQUEST:
            if community != self.read_comm:
                return None
            for idx, (oid, _, _) in enumerate(req_vbs, start=1):
                if oid not in self.mib:
                    error_status = 2  # noSuchName
                    error_index = idx
                    resp_vbs.append(encode_sequence([encode_oid(oid), encode_null()]))
                else:
                    resp_vbs.append(encode_sequence([encode_oid(oid), _encode_any(self.mib[oid])]))

        elif pdu_tag == PDU_GET_NEXT_REQUEST:
            if community != self.read_comm:
                return None
            sorted_oids = sorted(self.mib.keys(), key=_oid_sort_key)
            for idx, (oid, _, _) in enumerate(req_vbs, start=1):
                req_key = _oid_sort_key(oid)
                nxt = next((k for k in sorted_oids if _oid_sort_key(k) > req_key), None)
                if nxt is None:
                    error_status = 2
                    error_index = idx
                    resp_vbs.append(encode_sequence([encode_oid(oid), encode_null()]))
                else:
                    resp_vbs.append(encode_sequence([encode_oid(nxt), _encode_any(self.mib[nxt])]))

        elif pdu_tag == PDU_SET_REQUEST:
            if community != self.write_comm:
                error_status = 6  # noAccess
                error_index = 1
                for oid, _, _ in req_vbs:
                    resp_vbs.append(encode_sequence([encode_oid(oid), encode_null()]))
            else:
                for oid, val_tag, val_body in req_vbs:
                    val = int.from_bytes(val_body, "big", signed=True) if val_tag == TAG_INTEGER else val_body
                    self.mib[oid] = val
                    self.writes.append((oid, val))
                    resp_vbs.append(encode_sequence([encode_oid(oid), _encode_any(val)]))
        else:
            return None

        pdu_resp = _encode_tlv(
            PDU_GET_RESPONSE,
            b"".join(
                [
                    encode_integer(req_id),
                    encode_integer(error_status),
                    encode_integer(error_index),
                    encode_sequence(resp_vbs),
                ]
            ),
        )
        return encode_sequence([encode_integer(version), encode_octet_string(community), pdu_resp])


@pytest.mark.parametrize("val", [0, 1, 127, 128, 255, 256, 65535, 1_000_000, -1, -2, -3, -128, -129, -32768])
def test_ber_integer_round_trip(val: int):
    encoded = encode_integer(val)
    tag, payload, end = _decode_tlv(encoded, 0)
    assert tag == TAG_INTEGER
    assert end == len(encoded)
    assert int.from_bytes(payload, "big", signed=True) == val


def test_ber_oid_round_trip_with_enterprise_arc():
    oid = "1.3.6.1.4.1.1248.1.2.2.1.1.1.1"
    encoded = encode_oid(oid)
    tag, payload, _ = _decode_tlv(encoded, 0)
    assert tag == TAG_OID
    assert decode_oid(payload) == oid


def test_decode_snmp_text_strips_nul_and_quotes():
    assert decode_snmp_text(b'Black Ink Cartridge\x00\x00') == "Black Ink Cartridge"
    assert decode_snmp_text(b'"EPSON ET-5850 Series"') == "EPSON ET-5850 Series"


def test_snmp_get_many_walk_and_set_against_mock_agent():
    agent = MockSnmpAgent(
        {
            "1.3.6.1.2.1.1.1.0": b"EPSON ET-5850 Series\x00",
            "1.3.6.1.2.1.43.11.1.1.9.1.1": 85,
            "1.3.6.1.2.1.43.11.1.1.9.1.2": -3,
            "1.3.6.1.2.1.43.11.1.1.9.1.3": 12,
            "1.3.6.1.2.1.43.5.1.1.3.1": 3,
        }
    )
    agent.start()
    try:
        # Single GET
        descr = snmp_get("127.0.0.1", "1.3.6.1.2.1.1.1.0", port=agent.port, timeout=1.0)
        assert decode_snmp_text(descr) == "EPSON ET-5850 Series"

        # Multi-OID GET with a missing OID triggers SNMPv1 per-OID fallback cleanly
        many = snmp_get_many(
            "127.0.0.1",
            ["1.3.6.1.2.1.1.1.0", "1.3.6.1.2.1.1.99.0", "1.3.6.1.2.1.43.11.1.1.9.1.2"],
            port=agent.port,
            timeout=1.0,
        )
        assert decode_snmp_text(many["1.3.6.1.2.1.1.1.0"]) == "EPSON ET-5850 Series"
        assert many["1.3.6.1.2.1.1.99.0"] is None
        assert many["1.3.6.1.2.1.43.11.1.1.9.1.2"] == -3

        # WALK subtree
        rows = snmp_walk("127.0.0.1", "1.3.6.1.2.1.43.11.1.1.9", port=agent.port, timeout=1.0)
        assert rows == [
            ("1.3.6.1.2.1.43.11.1.1.9.1.1", 85),
            ("1.3.6.1.2.1.43.11.1.1.9.1.2", -3),
            ("1.3.6.1.2.1.43.11.1.1.9.1.3", 12),
        ]

        # SET with wrong community raises SnmpProtocolError
        with pytest.raises(SnmpProtocolError):
            snmp_set_int(
                "127.0.0.1",
                "1.3.6.1.2.1.43.5.1.1.3.1",
                4,
                community="wrong",
                port=agent.port,
                timeout=1.0,
                retries=0,
            )

        # SET with write community succeeds
        res = snmp_set_int(
            "127.0.0.1",
            "1.3.6.1.2.1.43.5.1.1.3.1",
            4,
            community="private",
            port=agent.port,
            timeout=1.0,
            retries=0,
            version=SNMP_V1,
        )
        assert res == 4
        assert agent.writes == [("1.3.6.1.2.1.43.5.1.1.3.1", 4)]

        # Timeout when community ignored
        with pytest.raises(SnmpTimeoutError):
            snmp_get("127.0.0.1", "1.3.6.1.2.1.1.1.0", community="bad", port=agent.port, timeout=0.15, retries=0)
    finally:
        agent.stop()
