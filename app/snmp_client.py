"""Pure-Python SNMPv1/v2c UDP client (ASN.1 BER) with zero OS binary dependencies.

Supports GET, multi-OID GET, GETNEXT walk, and INTEGER SET over UDP port 161.
Works identically across Windows, Linux, macOS, and Docker containers without
requiring net-snmp (`snmpget`/`snmpset`) or C extensions.
"""

from __future__ import annotations

import random
import socket
from dataclasses import dataclass
from typing import Any

# ASN.1 BER universal & SNMP application tags
TAG_INTEGER = 0x02
TAG_OCTET_STRING = 0x04
TAG_NULL = 0x05
TAG_OID = 0x06
TAG_SEQUENCE = 0x30

TAG_IP_ADDRESS = 0x40
TAG_COUNTER32 = 0x41
TAG_GAUGE32 = 0x42
TAG_TIMETICKS = 0x43
TAG_OPAQUE = 0x44
TAG_COUNTER64 = 0x46

# SNMPv2c varbind exception tags
TAG_NO_SUCH_OBJECT = 0x80
TAG_NO_SUCH_INSTANCE = 0x81
TAG_END_OF_MIB_VIEW = 0x82

# SNMP PDU tags
PDU_GET_REQUEST = 0xA0
PDU_GET_NEXT_REQUEST = 0xA1
PDU_GET_RESPONSE = 0xA2
PDU_SET_REQUEST = 0xA3

SNMP_V1 = 0
SNMP_V2C = 1

ERROR_STATUS_NAMES = {
    0: "noError",
    1: "tooBig",
    2: "noSuchName",
    3: "badValue",
    4: "readOnly",
    5: "genErr",
    6: "noAccess",
    7: "wrongType",
    8: "wrongLength",
    9: "wrongEncoding",
    10: "wrongValue",
    11: "noCreation",
    12: "inconsistentValue",
    13: "resourceUnavailable",
    14: "commitFailed",
    15: "undoFailed",
    16: "authorizationError",
    17: "notWritable",
    18: "inconsistentName",
}


class SnmpError(Exception):
    """Base exception for SNMP transport or protocol errors."""


class SnmpTimeoutError(SnmpError):
    """Raised when the target SNMP agent does not respond in time."""


class SnmpProtocolError(SnmpError):
    """Raised when an SNMP agent returns a non-zero error-status."""

    def __init__(self, error_status: int, error_index: int = 0, message: str | None = None):
        self.error_status = error_status
        self.error_index = error_index
        name = ERROR_STATUS_NAMES.get(error_status, f"error({error_status})")
        super().__init__(message or f"SNMP agent returned {name} (status={error_status}, index={error_index})")


@dataclass(frozen=True)
class SnmpExceptionValue:
    """Represents SNMPv2c noSuchObject / noSuchInstance / endOfMibView."""

    tag: int


# ---------------------------------------------------------------------------
# ASN.1 BER encoding helpers
# ---------------------------------------------------------------------------


def _encode_length(length: int) -> bytes:
    if length < 0x80:
        return bytes([length])
    length_bytes = length.to_bytes((length.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(length_bytes)]) + length_bytes


def _encode_tlv(tag: int, payload: bytes) -> bytes:
    return bytes([tag]) + _encode_length(len(payload)) + payload


def encode_integer(value: int) -> bytes:
    if value == 0:
        return _encode_tlv(TAG_INTEGER, b"\x00")
    if value > 0:
        num_bytes = (value.bit_length() + 8) // 8
        raw = value.to_bytes(num_bytes, "big", signed=False)
        # Ensure MSB is 0 for positive signed BER integer
        if raw[0] & 0x80:
            raw = b"\x00" + raw
        return _encode_tlv(TAG_INTEGER, raw)
    # Negative signed two's complement
    num_bytes = ((value + 1).bit_length() + 8) // 8
    raw = value.to_bytes(num_bytes, "big", signed=True)
    return _encode_tlv(TAG_INTEGER, raw)


def encode_octet_string(value: bytes | str) -> bytes:
    raw = value.encode("utf-8") if isinstance(value, str) else value
    return _encode_tlv(TAG_OCTET_STRING, raw)


def encode_null() -> bytes:
    return bytes([TAG_NULL, 0x00])


def _encode_vlq(arc: int) -> bytes:
    if arc < 0:
        raise ValueError(f"Negative OID arc: {arc}")
    if arc == 0:
        return b"\x00"
    chunks = []
    while arc > 0:
        chunks.append(arc & 0x7F)
        arc >>= 7
    chunks.reverse()
    out = bytearray()
    for idx, chunk in enumerate(chunks):
        if idx < len(chunks) - 1:
            out.append(chunk | 0x80)
        else:
            out.append(chunk)
    return bytes(out)


def encode_oid(oid: str) -> bytes:
    parts = [int(p) for p in oid.strip(".").split(".") if p]
    if len(parts) < 2:
        raise ValueError(f"Invalid OID: {oid!r}")
    out = bytearray()
    out.extend(_encode_vlq(40 * parts[0] + parts[1]))
    for arc in parts[2:]:
        out.extend(_encode_vlq(arc))
    return _encode_tlv(TAG_OID, bytes(out))


def encode_sequence(items: list[bytes]) -> bytes:
    return _encode_tlv(TAG_SEQUENCE, b"".join(items))


def build_snmp_packet(
    pdu_tag: int,
    community: str,
    request_id: int,
    varbinds: list[tuple[str, bytes]],
    version: int = SNMP_V1,
) -> bytes:
    encoded_varbinds = [encode_sequence([encode_oid(oid), val_bytes]) for oid, val_bytes in varbinds]
    pdu_body = b"".join(
        [
            encode_integer(request_id),
            encode_integer(0),  # error-status
            encode_integer(0),  # error-index
            encode_sequence(encoded_varbinds),
        ]
    )
    pdu = _encode_tlv(pdu_tag, pdu_body)
    return encode_sequence(
        [
            encode_integer(version),
            encode_octet_string(community),
            pdu,
        ]
    )


# ---------------------------------------------------------------------------
# ASN.1 BER decoding helpers
# ---------------------------------------------------------------------------


def _decode_length(data: bytes, offset: int) -> tuple[int, int]:
    if offset >= len(data):
        raise SnmpError("Truncated BER length")
    first = data[offset]
    offset += 1
    if first < 0x80:
        return first, offset
    num_octets = first & 0x7F
    if num_octets == 0 or offset + num_octets > len(data):
        raise SnmpError("Unsupported or truncated BER long length")
    length = int.from_bytes(data[offset : offset + num_octets], "big")
    return length, offset + num_octets


def _decode_tlv(data: bytes, offset: int) -> tuple[int, bytes, int]:
    if offset >= len(data):
        raise SnmpError("Truncated BER TLV")
    tag = data[offset]
    length, body_start = _decode_length(data, offset + 1)
    body_end = body_start + length
    if body_end > len(data):
        raise SnmpError("Truncated BER payload")
    return tag, data[body_start:body_end], body_end


def decode_oid(payload: bytes) -> str:
    if not payload:
        raise SnmpError("Empty OID payload")
    arcs: list[int] = []
    idx = 0

    def read_vlq() -> int:
        nonlocal idx
        val = 0
        while idx < len(payload):
            b = payload[idx]
            idx += 1
            val = (val << 7) | (b & 0x7F)
            if not (b & 0x80):
                return val
        raise SnmpError("Truncated OID VLQ")

    first = read_vlq()
    if first < 40:
        arcs.extend([0, first])
    elif first < 80:
        arcs.extend([1, first - 40])
    else:
        arcs.extend([2, first - 80])
    while idx < len(payload):
        arcs.append(read_vlq())
    return ".".join(str(a) for a in arcs)


def _decode_value(tag: int, payload: bytes) -> Any:
    if tag == TAG_INTEGER:
        return int.from_bytes(payload, "big", signed=True)
    if tag in (TAG_COUNTER32, TAG_GAUGE32, TAG_TIMETICKS, TAG_COUNTER64):
        return int.from_bytes(payload, "big", signed=False)
    if tag == TAG_OCTET_STRING:
        return payload
    if tag == TAG_NULL:
        return None
    if tag == TAG_OID:
        return decode_oid(payload)
    if tag == TAG_IP_ADDRESS and len(payload) == 4:
        return ".".join(str(b) for b in payload)
    if tag == TAG_OPAQUE:
        return payload
    if tag in (TAG_NO_SUCH_OBJECT, TAG_NO_SUCH_INSTANCE, TAG_END_OF_MIB_VIEW):
        return SnmpExceptionValue(tag)
    return payload


def parse_snmp_response(data: bytes) -> tuple[int, int, int, list[tuple[str, Any]]]:
    """Return (request_id, error_status, error_index, [(oid, value), ...])."""
    top_tag, top_body, _ = _decode_tlv(data, 0)
    if top_tag != TAG_SEQUENCE:
        raise SnmpError(f"Expected SEQUENCE, got 0x{top_tag:02x}")

    pos = 0
    _ver_tag, _ver_body, pos = _decode_tlv(top_body, pos)
    _comm_tag, _comm_body, pos = _decode_tlv(top_body, pos)
    pdu_tag, pdu_body, _ = _decode_tlv(top_body, pos)
    if pdu_tag != PDU_GET_RESPONSE:
        raise SnmpError(f"Expected GetResponse PDU (0xA2), got 0x{pdu_tag:02x}")

    ppos = 0
    req_tag, req_body, ppos = _decode_tlv(pdu_body, ppos)
    err_tag, err_body, ppos = _decode_tlv(pdu_body, ppos)
    idx_tag, idx_body, ppos = _decode_tlv(pdu_body, ppos)
    vb_list_tag, vb_list_body, _ = _decode_tlv(pdu_body, ppos)

    if req_tag != TAG_INTEGER or err_tag != TAG_INTEGER or idx_tag != TAG_INTEGER:
        raise SnmpError("Malformed SNMP PDU header")
    if vb_list_tag != TAG_SEQUENCE:
        raise SnmpError("Malformed SNMP varbind list")

    request_id = int.from_bytes(req_body, "big", signed=True)
    error_status = int.from_bytes(err_body, "big", signed=True)
    error_index = int.from_bytes(idx_body, "big", signed=True)

    varbinds: list[tuple[str, Any]] = []
    vpos = 0
    while vpos < len(vb_list_body):
        vb_tag, vb_body, vpos = _decode_tlv(vb_list_body, vpos)
        if vb_tag != TAG_SEQUENCE:
            raise SnmpError("Malformed SNMP varbind entry")
        oid_tag, oid_body, inner_pos = _decode_tlv(vb_body, 0)
        if oid_tag != TAG_OID:
            raise SnmpError("Expected OID in varbind")
        val_tag, val_body, _ = _decode_tlv(vb_body, inner_pos)
        varbinds.append((decode_oid(oid_body), _decode_value(val_tag, val_body)))

    return request_id, error_status, error_index, varbinds


def decode_snmp_text(value: Any) -> str | None:
    """Convert an SNMP bytes/string value into clean text, stripping NUL padding."""
    if value is None or isinstance(value, SnmpExceptionValue):
        return None
    if isinstance(value, bytes):
        # Some Epson printers NUL-terminate OCTET STRING descriptions
        cleaned = value.split(b"\x00", 1)[0]
        try:
            text = cleaned.decode("utf-8")
        except UnicodeDecodeError:
            text = cleaned.decode("latin-1", errors="replace")
        return text.strip().strip('"')
    return str(value).strip().strip('"')


# ---------------------------------------------------------------------------
# High-level UDP transport API
# ---------------------------------------------------------------------------


def _udp_exchange(
    ip: str,
    packet: bytes,
    expected_request_id: int,
    port: int = 161,
    timeout: float = 1.5,
    retries: int = 1,
) -> tuple[int, int, list[tuple[str, Any]]]:
    last_exc: Exception | None = None
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(timeout)
        for _ in range(max(1, retries + 1)):
            try:
                sock.sendto(packet, (ip, port))
                while True:
                    raw, _addr = sock.recvfrom(65535)
                    req_id, err_status, err_index, varbinds = parse_snmp_response(raw)
                    if req_id == expected_request_id:
                        return err_status, err_index, varbinds
            except socket.timeout as exc:
                last_exc = exc
            except OSError as exc:
                raise SnmpError(f"SNMP socket error contacting {ip}:{port}: {exc}") from exc
    raise SnmpTimeoutError(f"SNMP request to {ip}:{port} timed out") from last_exc


def snmp_get(
    ip: str,
    oid: str,
    community: str = "public",
    *,
    port: int = 161,
    timeout: float = 1.5,
    retries: int = 0,
    version: int = SNMP_V1,
) -> Any:
    """Fetch a single OID value. Returns None if OID does not exist on agent."""
    req_id = random.randint(1, 0x7FFFFFFF)
    pkt = build_snmp_packet(PDU_GET_REQUEST, community, req_id, [(oid, encode_null())], version=version)
    err_status, err_index, varbinds = _udp_exchange(ip, pkt, req_id, port=port, timeout=timeout, retries=retries)
    if err_status == 2:  # noSuchName (SNMPv1)
        return None
    if err_status != 0:
        raise SnmpProtocolError(err_status, err_index)
    if not varbinds:
        return None
    val = varbinds[0][1]
    return None if isinstance(val, SnmpExceptionValue) else val


def snmp_get_many(
    ip: str,
    oids: list[str],
    community: str = "public",
    *,
    port: int = 161,
    timeout: float = 1.5,
    retries: int = 0,
    version: int = SNMP_V1,
) -> dict[str, Any]:
    """Fetch multiple OIDs. Falls back to individual requests if SNMPv1 reports noSuchName."""
    if not oids:
        return {}
    req_id = random.randint(1, 0x7FFFFFFF)
    varbinds = [(oid, encode_null()) for oid in oids]
    pkt = build_snmp_packet(PDU_GET_REQUEST, community, req_id, varbinds, version=version)
    err_status, err_index, resp_vbs = _udp_exchange(ip, pkt, req_id, port=port, timeout=timeout, retries=retries)

    if err_status == 0:
        result: dict[str, Any] = {}
        for oid, val in resp_vbs:
            result[oid] = None if isinstance(val, SnmpExceptionValue) else val
        return result

    # In SNMPv1, if one OID in a batch doesn't exist, the entire PDU gets noSuchName (2).
    # Retry remaining OIDs individually so missing optional OIDs don't lose valid ones.
    if err_status == 2 and len(oids) > 1:
        result = {}
        for oid in oids:
            try:
                result[oid] = snmp_get(
                    ip, oid, community=community, port=port, timeout=timeout, retries=0, version=version
                )
            except SnmpError:
                result[oid] = None
        return result

    if err_status == 2:
        return {oid: None for oid in oids}

    raise SnmpProtocolError(err_status, err_index)


def snmp_walk(
    ip: str,
    base_oid: str,
    community: str = "public",
    *,
    port: int = 161,
    timeout: float = 1.5,
    retries: int = 0,
    version: int = SNMP_V1,
    max_items: int = 256,
) -> list[tuple[str, Any]]:
    """Walk an SNMP subtree using iterative GETNEXT requests."""
    prefix = base_oid.strip(".")
    prefix_dot = prefix + "."
    current_oid = prefix
    results: list[tuple[str, Any]] = []
    seen_oids: set[str] = set()

    for _ in range(max_items):
        req_id = random.randint(1, 0x7FFFFFFF)
        pkt = build_snmp_packet(
            PDU_GET_NEXT_REQUEST, community, req_id, [(current_oid, encode_null())], version=version
        )
        err_status, _err_index, varbinds = _udp_exchange(
            ip, pkt, req_id, port=port, timeout=timeout, retries=retries
        )
        if err_status == 2 or not varbinds:
            break
        if err_status != 0:
            raise SnmpProtocolError(err_status)

        next_oid, val = varbinds[0]
        if isinstance(val, SnmpExceptionValue):
            break
        if next_oid != prefix and not next_oid.startswith(prefix_dot):
            break
        if next_oid in seen_oids:
            break
        seen_oids.add(next_oid)
        results.append((next_oid, val))
        current_oid = next_oid

    return results


def snmp_set_int(
    ip: str,
    oid: str,
    value: int,
    community: str = "private",
    *,
    port: int = 161,
    timeout: float = 2.0,
    retries: int = 1,
    version: int = SNMP_V1,
) -> Any:
    """Send an SNMP SET request with an INTEGER value."""
    req_id = random.randint(1, 0x7FFFFFFF)
    pkt = build_snmp_packet(
        PDU_SET_REQUEST, community, req_id, [(oid, encode_integer(value))], version=version
    )
    err_status, err_index, varbinds = _udp_exchange(
        ip, pkt, req_id, port=port, timeout=timeout, retries=retries
    )
    if err_status != 0:
        raise SnmpProtocolError(err_status, err_index)
    return varbinds[0][1] if varbinds else None
