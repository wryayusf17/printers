"""Universal network print service supporting PDF, images, DOCX, text, and raw print streams.

Automatically negotiates the best native protocol for each printer:
  1. Native IPP/IPPS `application/pdf` when supported (e.g. modern Canon/HP)
  2. Pure-Python PWG-Raster 5102.4 (`image/pwg-raster` @ 300 DPI) over IPP/IPPS
     (universally supported by Epson WF-C5xxx/EcoTank, Brother DCP-T/MFC-J, Canon, etc.)
  3. Pure-Python PCL5c / PCL5e Raster over IPP (`application/vnd.hp-PCL`) or Raw TCP 9100
     (for Xerox DocuCentre SC2020 and legacy PCL laser printers)
  4. Direct TCP 9100 pass-through for raw `.pcl` / `.ps` / `.prn` files
"""

from __future__ import annotations

import io
import os
import socket
import ssl
import struct
import textwrap
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont, ImageOps
import pypdfium2 as pdfium

from app.config import config
from app.models import (
    ColorMode,
    DuplexMode,
    FitMode,
    PaperSize,
    PrinterCapabilitiesResponse,
    PrintJobResponse,
)
from app.printer_service import validate_ipv4
from app.store import PrinterStore, utc_now_iso

MAX_UPLOAD_BYTES = 50 * 1024 * 1024  # 50 MB
MAX_RENDER_PAGES = 100
DEFAULT_DPI = 300

PAPER_SPECS: dict[PaperSize, dict[str, Any]] = {
    "a4": {
        "width_pts": 595,
        "height_pts": 842,
        "width_px_300": 2480,
        "height_px_300": 3508,
        "ipp_media": "iso_a4_210x297mm",
        "pcl_code": 26,
    },
    "letter": {
        "width_pts": 612,
        "height_pts": 792,
        "width_px_300": 2550,
        "height_px_300": 3300,
        "ipp_media": "na_letter_8.5x11in",
        "pcl_code": 2,
    },
}

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff"}
TEXT_EXTENSIONS = {
    ".txt", ".md", ".csv", ".log", ".json", ".xml", ".yaml", ".yml",
    ".ini", ".cfg", ".conf", ".py", ".js", ".ts", ".html", ".htm", ".css", ".sql",
}
RAW_EXTENSIONS = {".pcl", ".ps", ".prn", ".eps"}


@dataclass
class IppCapabilities:
    ipp_url: str | None = None
    ipp_version: bytes = b"\x02\x00"
    document_formats: list[str] = field(default_factory=list)
    sides_supported: list[str] = field(default_factory=list)
    color_supported: bool = True
    default_media: str = "iso_a4_210x297mm"
    max_copies: int = 99
    sheet_back: str = "normal"  # 'normal', 'rotated', 'flipped', 'manual-tumble'
    pwg_resolutions: list[tuple[int, int]] = field(default_factory=list)
    pwg_types: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Pure-Python IPP 2.0 / 1.1 Client (RFC 8011)
# ---------------------------------------------------------------------------


def _ipp_attr(tag: int, name: str, value: bytes) -> bytes:
    nb = name.encode("ascii")
    return bytes([tag]) + struct.pack(">H", len(nb)) + nb + struct.pack(">H", len(value)) + value


def _parse_ipp_response(data: bytes) -> tuple[int, dict[str, list[Any]]]:
    if len(data) < 8:
        raise ValueError("Truncated IPP response")
    status_code = struct.unpack(">H", data[2:4])[0]
    pos = 8
    attrs: dict[str, list[Any]] = {}
    current_name: str | None = None

    while pos < len(data):
        tag = data[pos]
        pos += 1
        if tag == 0x03:  # end-of-attributes-tag
            break
        if tag < 0x10:  # delimiter tag (operation/job/printer/unsupported)
            continue
        if pos + 2 > len(data):
            break
        nlen = struct.unpack(">H", data[pos : pos + 2])[0]
        pos += 2
        if pos + nlen + 2 > len(data):
            break
        name = data[pos : pos + nlen].decode("ascii", errors="ignore")
        pos += nlen
        vlen = struct.unpack(">H", data[pos : pos + 2])[0]
        pos += 2
        if pos + vlen > len(data):
            break
        val = data[pos : pos + vlen]
        pos += vlen

        if name:
            current_name = name
        if not current_name:
            continue

        if tag in (0x21, 0x23) and len(val) == 4:  # integer / enum
            parsed: Any = struct.unpack(">i", val)[0]
        elif tag == 0x22 and len(val) >= 1:  # boolean
            parsed = bool(val[0])
        elif tag == 0x32 and len(val) == 9:  # resolution
            x, y, unit = struct.unpack(">IIB", val)
            if unit == 4:  # dpcm -> dpi
                x = round(x * 2.54)
                y = round(y * 2.54)
            parsed = (x, y)
        elif tag == 0x33 and len(val) == 8:  # rangeOfInteger
            parsed = struct.unpack(">ii", val)
        elif tag >= 0x30:
            parsed = val.decode("utf-8", errors="ignore")
        else:
            parsed = val

        attrs.setdefault(current_name, []).append(parsed)

    return status_code, attrs


def _ipp_http_post(url: str, payload: bytes, timeout: float = 10.0) -> tuple[int, dict[str, list[Any]]]:
    ctx = ssl._create_unverified_context()
    req = urllib.request.Request(
        url,
        data=payload,
        headers={
            "Content-Type": "application/ipp",
            "User-Agent": "PrinterFleetManager/1.0",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
        raw = resp.read()
    return _parse_ipp_response(raw)


def probe_ipp_capabilities(ip: str, timeout: float = 2.5) -> IppCapabilities:
    """Query printer over IPP/IPPS to discover supported formats, duplex, color, and PWG resolution."""
    clean_ip = validate_ipv4(ip)
    candidates = [
        ("https", 631, "/ipp/print", b"\x02\x00"),
        ("http", 631, "/ipp/print", b"\x02\x00"),
        ("http", 631, "/ipp/print", b"\x01\x01"),
        ("https", 443, "/ipp/print", b"\x02\x00"),
        ("http", 631, "/ipp", b"\x01\x01"),
        ("http", 631, "/", b"\x01\x01"),
    ]

    requested = [
        b"document-format-supported",
        b"sides-supported",
        b"color-supported",
        b"media-default",
        b"copies-supported",
        b"pwg-raster-document-resolution-supported",
        b"pwg-raster-document-type-supported",
        b"pwg-raster-document-sheet-back",
    ]

    for scheme, port, path, ver in candidates:
        url = f"{scheme}://{clean_ip}:{port}{path}"
        uri = f"{'ipps' if scheme == 'https' else 'ipp'}://{clean_ip}:{port}{path}".encode("ascii")
        req_attrs = _ipp_attr(0x44, "requested-attributes", requested[0]) + b"".join(
            _ipp_attr(0x44, "", r) for r in requested[1:]
        )
        body = (
            ver
            + b"\x00\x0b"  # Get-Printer-Attributes
            + struct.pack(">I", 1)
            + b"\x01"
            + _ipp_attr(0x47, "attributes-charset", b"utf-8")
            + _ipp_attr(0x48, "attributes-natural-language", b"en")
            + _ipp_attr(0x45, "printer-uri", uri)
            + req_attrs
            + b"\x03"
        )
        try:
            status_code, attrs = _ipp_http_post(url, body, timeout=timeout)
        except Exception:
            continue

        formats = [str(f) for f in attrs.get("document-format-supported", []) if isinstance(f, str)]
        if status_code <= 0x0002 and formats:
            max_copies = 99
            copies_sup = attrs.get("copies-supported", [])
            if copies_sup and isinstance(copies_sup[0], tuple) and len(copies_sup[0]) == 2:
                max_copies = max(1, int(copies_sup[0][1]))
            elif copies_sup and isinstance(copies_sup[0], int):
                max_copies = max(1, copies_sup[0])

            resolutions = [
                r for r in attrs.get("pwg-raster-document-resolution-supported", []) if isinstance(r, tuple)
            ]
            color_vals = attrs.get("color-supported", [])
            color_supported = bool(color_vals[0]) if color_vals else True
            media_vals = attrs.get("media-default", [])
            default_media = str(media_vals[0]) if media_vals else "iso_a4_210x297mm"
            sheet_back_vals = attrs.get("pwg-raster-document-sheet-back", [])
            sheet_back = str(sheet_back_vals[0]) if sheet_back_vals else "normal"

            return IppCapabilities(
                ipp_url=url,
                ipp_version=ver,
                document_formats=formats,
                sides_supported=[str(s) for s in attrs.get("sides-supported", [])],
                color_supported=color_supported,
                default_media=default_media,
                max_copies=max_copies,
                sheet_back=sheet_back,
                pwg_resolutions=resolutions,
                pwg_types=[str(t) for t in attrs.get("pwg-raster-document-type-supported", [])],
            )

    return IppCapabilities()


def ipp_send_print_job(
    caps: IppCapabilities,
    document_bytes: bytes,
    *,
    document_format: str,
    job_name: str = "Fleet Print Job",
    copies: int = 1,
    sides: DuplexMode = "one-sided",
    color_mode: ColorMode = "color",
    paper_size: PaperSize = "a4",
    timeout: float = 60.0,
) -> tuple[int, int | None, str]:
    """Send an IPP Print-Job (0x0002) request and return (status_code, job_id, status_message)."""
    if not caps.ipp_url:
        raise ValueError("No IPP endpoint available")

    uri = caps.ipp_url.replace("https://", "ipps://").replace("http://", "ipp://").encode("ascii")
    safe_name = (job_name or "Document").encode("utf-8", errors="ignore")[:120]
    media_kw = PAPER_SPECS[paper_size]["ipp_media"].encode("ascii")

    op_attrs = (
        b"\x01"  # operation-attributes-tag
        + _ipp_attr(0x47, "attributes-charset", b"utf-8")
        + _ipp_attr(0x48, "attributes-natural-language", b"en")
        + _ipp_attr(0x45, "printer-uri", uri)
        + _ipp_attr(0x42, "requesting-user-name", b"fleet-manager")
        + _ipp_attr(0x42, "job-name", safe_name)
        + _ipp_attr(0x49, "document-format", document_format.encode("ascii"))
    )

    job_attrs_parts = [
        _ipp_attr(0x21, "copies", struct.pack(">i", max(1, min(copies, caps.max_copies)))),
        _ipp_attr(0x44, "media", media_kw),
    ]
    if caps.sides_supported and sides in caps.sides_supported:
        job_attrs_parts.append(_ipp_attr(0x44, "sides", sides.encode("ascii")))
    elif not caps.sides_supported and sides != "one-sided":
        job_attrs_parts.append(_ipp_attr(0x44, "sides", sides.encode("ascii")))

    if color_mode == "monochrome":
        job_attrs_parts.append(_ipp_attr(0x44, "print-color-mode", b"monochrome"))
    elif caps.color_supported:
        job_attrs_parts.append(_ipp_attr(0x44, "print-color-mode", b"color"))

    job_attrs = b"\x02" + b"".join(job_attrs_parts)  # job-attributes-tag

    header = caps.ipp_version + b"\x00\x02" + struct.pack(">I", 2) + op_attrs + job_attrs + b"\x03"
    status_code, attrs = _ipp_http_post(caps.ipp_url, header + document_bytes, timeout=timeout)

    job_ids = attrs.get("job-id", [])
    job_id = int(job_ids[0]) if job_ids and isinstance(job_ids[0], int) else None
    msgs = attrs.get("status-message", [])
    status_msg = str(msgs[0]) if msgs else f"IPP status 0x{status_code:04x}"
    return status_code, job_id, status_msg


# ---------------------------------------------------------------------------
# Pure-Python PWG-Raster 5102.4 Encoder (`image/pwg-raster`)
# ---------------------------------------------------------------------------


def _pwg_packbits_row(row: bytes, bpp: int, width: int) -> bytes:
    """Compress one raster scanline using PWG 5102.4 PackBits (pixel-aligned)."""
    out = bytearray()
    i = 0
    if bpp == 1:
        while i < width:
            val = row[i]
            # Check for repeating run (at least 2 identical pixels)
            if i + 1 < width and row[i + 1] == val:
                run = 2
                limit = min(128, width - i)
                while run < limit and row[i + run] == val:
                    run += 1
                out.append(run - 1)
                out.append(val)
                i += run
            else:
                start = i
                i += 1
                limit = min(width, start + 128)
                while i < limit:
                    if i + 1 < width and row[i] == row[i + 1]:
                        break
                    i += 1
                count = i - start
                if count == 1:
                    out.append(0)
                    out.append(row[start])
                else:
                    out.append(257 - count)
                    out.extend(row[start:i])
        return bytes(out)

    # bpp == 3 (sRGB 24-bit)
    total_bytes = width * 3
    pos = 0
    while pos < total_bytes:
        px = row[pos : pos + 3]
        if pos + 3 < total_bytes and row[pos + 3 : pos + 6] == px:
            run = 2
            max_run = min(128, (total_bytes - pos) // 3)
            while run < max_run and row[pos + run * 3 : pos + (run + 1) * 3] == px:
                run += 1
            out.append(run - 1)
            out.extend(px)
            pos += run * 3
        else:
            start = pos
            pos += 3
            limit = min(total_bytes, start + 128 * 3)
            while pos < limit:
                if pos + 3 < total_bytes and row[pos : pos + 3] == row[pos + 3 : pos + 6]:
                    break
                pos += 3
            count = (pos - start) // 3
            if count == 1:
                out.append(0)
                out.extend(row[start : start + 3])
            else:
                out.append(257 - count)
                out.extend(row[start:pos])
    return bytes(out)


def _pwg_solid_row(pixel: bytes, width: int) -> bytes:
    """Fast-path PackBits encoding for a solid-color (e.g. all-white) scanline."""
    out = bytearray()
    rem = width
    while rem > 0:
        chunk = min(128, rem)
        out.append(chunk - 1)
        out.extend(pixel)
        rem -= chunk
    return bytes(out)


def _build_pwg_page_header(
    *,
    width_px: int,
    height_px: int,
    dpi: int,
    paper_size: PaperSize,
    color_mode: ColorMode,
    total_pages: int,
    duplex: bool,
    tumble: bool,
    cross_feed_transform: int = 1,
    feed_transform: int = 1,
) -> bytes:
    """Build a 1796-byte PWG 5102.4 Table 1 page header (big-endian network byte order)."""
    hdr = bytearray(1796)
    hdr[0:9] = b"PwgRaster"

    spec = PAPER_SPECS[paper_size]
    is_color = color_mode == "color"
    bits_per_color = 8
    bits_per_pixel = 24 if is_color else 8
    bytes_per_line = width_px * (3 if is_color else 1)
    color_space = 19 if is_color else 18  # 19 = sRGB, 18 = sGray
    num_colors = 3 if is_color else 1

    struct.pack_into(">I", hdr, 272, 1 if duplex else 0)  # Duplex
    struct.pack_into(">II", hdr, 276, dpi, dpi)  # HWResolution
    struct.pack_into(">I", hdr, 340, 1)  # NumCopies (copies sent in IPP job attrs)
    struct.pack_into(">II", hdr, 352, spec["width_pts"], spec["height_pts"])  # PageSize
    struct.pack_into(">I", hdr, 368, 1 if tumble else 0)  # Tumble
    struct.pack_into(">I", hdr, 372, width_px)  # cupsWidth
    struct.pack_into(">I", hdr, 376, height_px)  # cupsHeight
    struct.pack_into(">I", hdr, 384, bits_per_color)  # BitsPerColor
    struct.pack_into(">I", hdr, 388, bits_per_pixel)  # BitsPerPixel
    struct.pack_into(">I", hdr, 392, bytes_per_line)  # BytesPerLine
    struct.pack_into(">I", hdr, 396, 0)  # ColorOrder = 0 (Chunky)
    struct.pack_into(">I", hdr, 400, color_space)  # ColorSpace
    struct.pack_into(">I", hdr, 420, num_colors)  # NumColors
    struct.pack_into(">I", hdr, 452, total_pages)  # TotalPageCount
    struct.pack_into(">i", hdr, 456, cross_feed_transform)  # CrossFeedTransform
    struct.pack_into(">i", hdr, 460, feed_transform)  # FeedTransform
    struct.pack_into(">I", hdr, 480, 0x00FFFFFF)  # AlternatePrimary (White)
    struct.pack_into(">I", hdr, 484, 4)  # PrintQuality = Normal (4)
    return bytes(hdr)


def encode_pwg_raster(
    pages: list[Image.Image],
    *,
    dpi: int = DEFAULT_DPI,
    paper_size: PaperSize = "a4",
    color_mode: ColorMode = "color",
    sides: DuplexMode = "one-sided",
    sheet_back: str = "normal",
) -> bytes:
    """Encode PIL pages into a valid PWG-Raster 5102.4 (`RaS2`) byte stream."""
    out = bytearray(b"RaS2")
    duplex = sides != "one-sided"
    tumble = sides == "two-sided-short-edge"
    is_color = color_mode == "color"
    bpp = 3 if is_color else 1
    white_px = b"\xff\xff\xff" if is_color else b"\xff"
    total_pages = len(pages)

    for page_idx, page_img in enumerate(pages):
        img = page_img.convert("RGB" if is_color else "L")
        cross_xform = 1
        feed_xform = 1

        # Transform back sides of duplex sheets when printer expects rotated/flipped back pages
        if duplex and (page_idx % 2 == 1):
            if sides == "two-sided-long-edge" and sheet_back == "rotated":
                img = img.rotate(180)
                cross_xform = -1
                feed_xform = -1
            elif sides == "two-sided-short-edge" and sheet_back == "manual-tumble":
                img = img.rotate(180)
                cross_xform = -1
                feed_xform = -1
            elif sheet_back == "flipped":
                img = ImageOps.flip(img)
                feed_xform = -1

        width, height = img.size
        out.extend(
            _build_pwg_page_header(
                width_px=width,
                height_px=height,
                dpi=dpi,
                paper_size=paper_size,
                color_mode=color_mode,
                total_pages=total_pages,
                duplex=duplex,
                tumble=tumble,
                cross_feed_transform=cross_xform,
                feed_transform=feed_xform,
            )
        )

        raw = img.tobytes()
        stride = width * bpp
        white_row = white_px * width
        white_encoded = _pwg_solid_row(white_px, width)

        y = 0
        while y < height:
            row = raw[y * stride : (y + 1) * stride]
            # Count consecutive identical scanlines (up to 256 per PWG 5102.4)
            repeat = 1
            max_rep = min(256, height - y)
            while repeat < max_rep and raw[(y + repeat) * stride : (y + repeat + 1) * stride] == row:
                repeat += 1
            out.append(repeat - 1)
            if row == white_row:
                out.extend(white_encoded)
            else:
                out.extend(_pwg_packbits_row(row, bpp, width))
            y += repeat

    return bytes(out)


# ---------------------------------------------------------------------------
# Pure-Python PCL5c / PCL5e Raster Encoder (for Xerox SC2020 & PCL lasers)
# ---------------------------------------------------------------------------


def _tiff_packbits(data: bytes) -> bytes:
    """TIFF PackBits (PCL Compression Mode 2) encoder."""
    out = bytearray()
    n = len(data)
    i = 0
    while i < n:
        if i + 1 < n and data[i] == data[i + 1]:
            val = data[i]
            run = 2
            limit = min(128, n - i)
            while run < limit and data[i + run] == val:
                run += 1
            out.append((257 - run) & 0xFF)
            out.append(val)
            i += run
        else:
            start = i
            i += 1
            limit = min(n, start + 128)
            while i < limit:
                if i + 2 < n and data[i] == data[i + 1] == data[i + 2]:
                    break
                i += 1
            out.append(i - start - 1)
            out.extend(data[start:i])
    return bytes(out)


def encode_pcl_raster(
    pages: list[Image.Image],
    *,
    dpi: int = DEFAULT_DPI,
    paper_size: PaperSize = "a4",
    color_mode: ColorMode = "color",
    copies: int = 1,
    sides: DuplexMode = "one-sided",
    job_name: str = "Fleet Print Job",
) -> bytes:
    """Encode PIL pages into PJL + PCL5c (24-bit RGB) or PCL5e (1-bit mono) raster."""
    spec = PAPER_SPECS[paper_size]
    safe_title = "".join(ch if 32 <= ord(ch) < 127 and ch != '"' else " " for ch in job_name)[:80]
    duplex_pcl = 0 if sides == "one-sided" else (1 if sides == "two-sided-long-edge" else 2)

    out = bytearray()
    out.extend(f'\x1b%-12345X@PJL JOB NAME="{safe_title}"\r\n'.encode("ascii"))
    out.extend(f"@PJL SET COPIES={max(1, copies)}\r\n".encode("ascii"))
    if sides != "one-sided":
        out.extend(b"@PJL SET DUPLEX=ON\r\n")
        out.extend(
            b"@PJL SET BINDING=SHORTEDGE\r\n"
            if sides == "two-sided-short-edge"
            else b"@PJL SET BINDING=LONGEDGE\r\n"
        )
    out.extend(b"@PJL ENTER LANGUAGE=PCL\r\n")
    out.extend(b"\x1bE")  # Reset
    out.extend(f"\x1b&l{spec['pcl_code']}A".encode("ascii"))  # Paper size
    out.extend(f"\x1b&l{max(1, copies)}X".encode("ascii"))  # Copies
    out.extend(f"\x1b&l{duplex_pcl}S".encode("ascii"))  # Simplex/Duplex
    out.extend(b"\x1b&l0E")  # Top margin 0
    out.extend(f"\x1b*t{dpi}R".encode("ascii"))  # Raster resolution

    is_color = color_mode == "color"
    if is_color:
        # Configure Image Data: Device RGB (0), Direct by Pixel (3), 8-8-8 bits
        out.extend(b"\x1b*v6W\x00\x03\x00\x08\x08\x08")

    for page_img in pages:
        if is_color:
            img = page_img.convert("RGB")
            width, height = img.size
            raw = img.tobytes()
            stride = width * 3
            blank_row = b"\xff" * stride
        else:
            # 1-bit monochrome (invert because PCL bit 1 = black ink, 0 = white)
            gray = page_img.convert("L")
            mono = ImageOps.invert(gray).convert("1")
            width, height = mono.size
            raw = mono.tobytes()
            stride = (width + 7) // 8
            blank_row = b"\x00" * stride

        out.extend(b"\x1b*p0x0Y")  # Origin top-left
        out.extend(f"\x1b*r{width}S".encode("ascii"))
        out.extend(f"\x1b*r{height}T".encode("ascii"))
        out.extend(b"\x1b*r1A")  # Start raster graphics at current cursor
        out.extend(b"\x1b*b2M")  # Mode 2 TIFF PackBits compression

        pending_blank = 0
        for y in range(height):
            row = raw[y * stride : (y + 1) * stride]
            if row == blank_row:
                pending_blank += 1
                continue
            if pending_blank > 0:
                out.extend(f"\x1b*b{pending_blank}Y".encode("ascii"))
                pending_blank = 0
            comp = _tiff_packbits(row)
            out.extend(f"\x1b*b{len(comp)}W".encode("ascii"))
            out.extend(comp)

        out.extend(b"\x1b*rC")  # End raster graphics
        out.extend(b"\x0c")  # Form Feed

    out.extend(b"\x1bE")
    out.extend(f'\x1b%-12345X@PJL EOJ NAME="{safe_title}"\r\n\x1b%-12345X'.encode("ascii"))
    return bytes(out)


# ---------------------------------------------------------------------------
# Document-to-Pages Renderers (PDF, Images, DOCX, Plain Text)
# ---------------------------------------------------------------------------


def parse_page_range(spec: str | None, total_pages: int) -> list[int]:
    """Parse human page range (e.g. '1-3, 5') into sorted 0-based page indices."""
    if not spec or not spec.strip():
        return list(range(total_pages))
    selected: set[int] = set()
    for part in spec.replace(";", ",").split(","):
        token = part.strip()
        if not token:
            continue
        if "-" in token:
            pieces = token.split("-", 1)
            try:
                start = int(pieces[0].strip())
                end = int(pieces[1].strip())
            except ValueError as exc:
                raise ValueError(f"Invalid page range {token!r}. Example: 1-3, 5") from exc
            if start < 1 or end < start or end > total_pages:
                raise ValueError(f"Page range {token!r} out of bounds (document has {total_pages} pages).")
            for p in range(start, end + 1):
                selected.add(p - 1)
        else:
            try:
                p = int(token)
            except ValueError as exc:
                raise ValueError(f"Invalid page number {token!r}.") from exc
            if p < 1 or p > total_pages:
                raise ValueError(f"Page {p} out of bounds (document has {total_pages} pages).")
            selected.add(p - 1)
    if not selected:
        raise ValueError("Page range did not select any pages.")
    return sorted(selected)


def _page_canvas_size(paper_size: PaperSize, dpi: int = DEFAULT_DPI) -> tuple[int, int]:
    spec = PAPER_SPECS[paper_size]
    if dpi == 300:
        return spec["width_px_300"], spec["height_px_300"]
    w = round(spec["width_pts"] * dpi / 72.0)
    h = round(spec["height_pts"] * dpi / 72.0)
    return w, h


def _place_on_canvas(
    img: Image.Image,
    *,
    paper_size: PaperSize,
    dpi: int = DEFAULT_DPI,
    fit_mode: FitMode = "fit",
    margin_ratio: float = 0.04,
    auto_rotate_landscape: bool = True,
) -> Image.Image:
    """Scale and center an image onto a white portrait page canvas."""
    canvas_w, canvas_h = _page_canvas_size(paper_size, dpi)

    # Flatten transparency onto white background
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.split()[3])
        src = bg
    else:
        src = img.convert("RGB")

    if auto_rotate_landscape and src.width > src.height * 1.05:
        src = src.rotate(-90, expand=True)

    margin_x = int(canvas_w * margin_ratio) if fit_mode == "fit" else 0
    margin_y = int(canvas_h * margin_ratio) if fit_mode == "fit" else 0
    avail_w = max(1, canvas_w - 2 * margin_x)
    avail_h = max(1, canvas_h - 2 * margin_y)

    scale_w = avail_w / src.width
    scale_h = avail_h / src.height
    scale = max(scale_w, scale_h) if fit_mode == "fill" else min(scale_w, scale_h)

    new_w = max(1, round(src.width * scale))
    new_h = max(1, round(src.height * scale))
    resized = src.resize((new_w, new_h), Image.Resampling.LANCZOS)

    canvas = Image.new("RGB", (canvas_w, canvas_h), (255, 255, 255))
    offset_x = (canvas_w - new_w) // 2
    offset_y = (canvas_h - new_h) // 2
    canvas.paste(resized, (offset_x, offset_y))
    return canvas


def _load_font(size: int, monospace: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        [
            "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
            r"C:\Windows\Fonts\consola.ttf",
            r"C:\Windows\Fonts\cour.ttf",
        ]
        if monospace
        else [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            r"C:\Windows\Fonts\segoeui.ttf",
            r"C:\Windows\Fonts\arial.ttf",
        ]
    )
    for path in candidates:
        if os.path.isfile(path):
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def render_text_to_pages(
    text: str,
    *,
    title: str | None = None,
    paper_size: PaperSize = "a4",
    dpi: int = DEFAULT_DPI,
    monospace: bool = False,
) -> list[Image.Image]:
    """Render plain text cleanly onto paginated 300 DPI PIL pages."""
    canvas_w, canvas_h = _page_canvas_size(paper_size, dpi)
    margin_x = int(canvas_w * 0.07)
    margin_top = int(canvas_h * 0.06)
    margin_bottom = int(canvas_h * 0.06)

    body_size = max(14, round(dpi * 10.5 / 72.0))  # ~44px at 300 DPI (10.5pt)
    title_size = max(18, round(dpi * 14.0 / 72.0))
    footer_size = max(12, round(dpi * 8.5 / 72.0))

    body_font = _load_font(body_size, monospace=monospace)
    title_font = _load_font(title_size, monospace=False)
    footer_font = _load_font(footer_size, monospace=False)

    line_height = int(body_size * 1.42)
    usable_w = canvas_w - 2 * margin_x
    avg_char_w = max(8, int(body_size * (0.60 if monospace else 0.54)))
    wrap_cols = max(30, usable_w // avg_char_w)

    wrapped_lines: list[str] = []
    for raw_line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if not raw_line:
            wrapped_lines.append("")
        else:
            wrapped_lines.extend(
                textwrap.wrap(
                    raw_line,
                    width=wrap_cols,
                    replace_whitespace=False,
                    drop_whitespace=False,
                    break_long_words=True,
                )
            )
    if not wrapped_lines:
        wrapped_lines = [" "]

    header_space = int(title_size * 2.1) if title else 0
    footer_space = int(footer_size * 2.0)

    pages_lines: list[list[str]] = []
    idx = 0
    while idx < len(wrapped_lines) and len(pages_lines) < MAX_RENDER_PAGES:
        avail_h = canvas_h - margin_top - margin_bottom - footer_space - (header_space if not pages_lines else 0)
        lines_per_page = max(1, avail_h // line_height)
        pages_lines.append(wrapped_lines[idx : idx + lines_per_page])
        idx += lines_per_page

    total_pages = len(pages_lines)
    rendered: list[Image.Image] = []
    for page_num, lines in enumerate(pages_lines, start=1):
        img = Image.new("RGB", (canvas_w, canvas_h), (255, 255, 255))
        draw = ImageDraw.Draw(img)
        y = margin_top

        if page_num == 1 and title:
            draw.text((margin_x, y), title, fill=(15, 23, 42), font=title_font)
            y += int(title_size * 1.45)
            draw.line([(margin_x, y), (canvas_w - margin_x, y)], fill=(180, 188, 200), width=3)
            y += int(title_size * 0.65)

        for line in lines:
            if line:
                draw.text((margin_x, y), line, fill=(15, 23, 42), font=body_font)
            y += line_height

        footer_text = f"Page {page_num} of {total_pages}"
        draw.text(
            (canvas_w - margin_x - int(len(footer_text) * footer_size * 0.55), canvas_h - margin_bottom),
            footer_text,
            fill=(100, 116, 139),
            font=footer_font,
        )
        rendered.append(img)

    return rendered


def extract_docx_text(data: bytes) -> str:
    """Extract readable paragraphs and table rows from a .docx ZIP archive with stdlib only."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            xml_bytes = zf.read("word/document.xml")
    except Exception as exc:
        raise ValueError(f"Could not read .docx file: {exc}") from exc

    root = ET.fromstring(xml_bytes)
    ns_w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    paragraphs: list[str] = []
    for para in root.iter(f"{ns_w}p"):
        texts = [node.text for node in para.iter(f"{ns_w}t") if node.text]
        line = "".join(texts).strip()
        if line:
            paragraphs.append(line)
        else:
            paragraphs.append("")
    content = "\n".join(paragraphs).strip()
    return content or "(Empty document)"


def render_pdf_to_pages(
    data: bytes,
    *,
    paper_size: PaperSize = "a4",
    dpi: int = DEFAULT_DPI,
    page_range: str | None = None,
) -> list[Image.Image]:
    """Render PDF bytes into 300 DPI PIL pages using PDFium (pypdfium2)."""
    try:
        pdf = pdfium.PdfDocument(data)
    except Exception as exc:
        raise ValueError(f"Invalid or encrypted PDF file: {exc}") from exc

    try:
        total = len(pdf)
        if total == 0:
            raise ValueError("PDF file contains no pages.")
        indices = parse_page_range(page_range, total)
        if len(indices) > MAX_RENDER_PAGES:
            raise ValueError(f"Selection exceeds maximum of {MAX_RENDER_PAGES} pages per job.")

        scale = dpi / 72.0
        pages: list[Image.Image] = []
        for idx in indices:
            page = pdf[idx]
            try:
                bitmap = page.render(scale=scale)
                pil_img = bitmap.to_pil()
            finally:
                page.close()
            # PDFs already contain their own margins, so use zero extra margin (margin_ratio=0.0)
            pages.append(
                _place_on_canvas(
                    pil_img,
                    paper_size=paper_size,
                    dpi=dpi,
                    fit_mode="fit",
                    margin_ratio=0.0,
                    auto_rotate_landscape=True,
                )
            )
        return pages
    finally:
        pdf.close()


def render_image_to_pages(
    data: bytes,
    *,
    paper_size: PaperSize = "a4",
    dpi: int = DEFAULT_DPI,
    fit_mode: FitMode = "fit",
) -> list[Image.Image]:
    """Render single or multi-frame image bytes onto portrait print pages."""
    try:
        im = Image.open(io.BytesIO(data))
    except Exception as exc:
        raise ValueError(f"Unsupported or corrupted image file: {exc}") from exc

    pages: list[Image.Image] = []
    n_frames = min(getattr(im, "n_frames", 1), MAX_RENDER_PAGES)
    for frame_idx in range(n_frames):
        if n_frames > 1:
            im.seek(frame_idx)
        oriented = ImageOps.exif_transpose(im.copy())
        pages.append(
            _place_on_canvas(
                oriented,
                paper_size=paper_size,
                dpi=dpi,
                fit_mode=fit_mode,
                margin_ratio=0.035 if fit_mode == "fit" else 0.0,
                auto_rotate_landscape=True,
            )
        )
    return pages


# ---------------------------------------------------------------------------
# High-Level Print Job Execution
# ---------------------------------------------------------------------------


def _send_raw_tcp_9100(ip: str, payload: bytes, port: int = 9100, timeout: float = 30.0) -> None:
    with socket.create_connection((ip, port), timeout=timeout) as sock:
        sock.settimeout(timeout)
        sock.sendall(payload)


def get_printer_capabilities(ip: str, store: PrinterStore | None = None) -> PrinterCapabilitiesResponse:
    clean_ip = validate_ipv4(ip)
    existing = store.get_record(clean_ip) if store else None
    if existing and existing.is_demo:
        return PrinterCapabilitiesResponse(
            ip=clean_ip,
            ipp_url=f"https://{clean_ip}:631/ipp/print",
            document_formats=["image/pwg-raster", "image/jpeg", "application/pdf"],
            sides_supported=["one-sided", "two-sided-long-edge", "two-sided-short-edge"],
            color_supported=True,
            default_media="iso_a4_210x297mm",
            max_copies=99,
            supports_direct_pdf=True,
            supports_pwg_raster=True,
            supports_pcl=False,
        )
    caps = probe_ipp_capabilities(clean_ip, timeout=2.5)
    fmts = set(caps.document_formats)
    return PrinterCapabilitiesResponse(
        ip=clean_ip,
        ipp_url=caps.ipp_url,
        document_formats=caps.document_formats,
        sides_supported=caps.sides_supported,
        color_supported=caps.color_supported,
        default_media=caps.default_media,
        max_copies=caps.max_copies,
        supports_direct_pdf="application/pdf" in fmts,
        supports_pwg_raster="image/pwg-raster" in fmts,
        supports_pcl=("application/vnd.hp-PCL" in fmts or "application/vnd.hp-PCLXL" in fmts),
    )


def _dispatch_pages_to_printer(
    ip: str,
    pages: list[Image.Image],
    *,
    filename: str,
    raw_pdf_bytes: bytes | None,
    has_page_subset: bool,
    port: int,
    copies: int,
    color_mode: ColorMode,
    paper_size: PaperSize,
    sides: DuplexMode,
) -> tuple[str, str, int | None]:
    """Negotiate the best supported protocol & format and transmit the job.

    Returns (transport_label, document_format, job_id).
    """
    caps = probe_ipp_capabilities(ip, timeout=2.5)
    fmts = set(caps.document_formats)

    # 1. Native PDF over IPP when printer natively supports application/pdf and full PDF is requested
    if caps.ipp_url and raw_pdf_bytes and not has_page_subset and "application/pdf" in fmts:
        status_code, job_id, status_msg = ipp_send_print_job(
            caps,
            raw_pdf_bytes,
            document_format="application/pdf",
            job_name=filename,
            copies=copies,
            sides=sides,
            color_mode=color_mode,
            paper_size=paper_size,
        )
        if status_code <= 0x0002:
            return f"IPP ({caps.ipp_url})", "application/pdf", job_id
        # Fall through to PWG-Raster if printer rejected native PDF
        _ = status_msg

    # 2. PWG-Raster 5102.4 over IPP/IPPS (universal across Epson, Brother, Canon, HP, AirPrint)
    if caps.ipp_url and "image/pwg-raster" in fmts:
        dpi = DEFAULT_DPI
        if caps.pwg_resolutions and (300, 300) not in caps.pwg_resolutions:
            # Pick lowest supported resolution >= 300 dpi, else first available
            sorted_res = sorted(caps.pwg_resolutions, key=lambda r: r[0])
            dpi = sorted_res[0][0]
            if dpi != DEFAULT_DPI:
                target_size = _page_canvas_size(paper_size, dpi)
                pages = [p.resize(target_size, Image.Resampling.LANCZOS) for p in pages]

        pwg_color_mode: ColorMode = color_mode
        pwg_pages = pages
        if color_mode == "monochrome" and caps.pwg_types and "sgray_8" not in caps.pwg_types and "srgb_8" in caps.pwg_types:
            pwg_pages = [p.convert("L").convert("RGB") for p in pages]
            pwg_color_mode = "color"

        pwg_bytes = encode_pwg_raster(
            pwg_pages,
            dpi=dpi,
            paper_size=paper_size,
            color_mode=pwg_color_mode,
            sides=sides,
            sheet_back=caps.sheet_back,
        )
        status_code, job_id, status_msg = ipp_send_print_job(
            caps,
            pwg_bytes,
            document_format="image/pwg-raster",
            job_name=filename,
            copies=copies,
            sides=sides,
            color_mode=color_mode,
            paper_size=paper_size,
        )
        if status_code <= 0x0002:
            return f"IPP ({caps.ipp_url})", f"image/pwg-raster ({dpi} DPI)", job_id
        raise RuntimeError(f"Printer rejected PWG-Raster IPP job: {status_msg} (0x{status_code:04x})")

    # 3. Single-page JPEG over IPP if printer only advertises image/jpeg
    if caps.ipp_url and "image/jpeg" in fmts and len(pages) == 1:
        buf = io.BytesIO()
        pages[0].convert("RGB").save(buf, format="JPEG", quality=92, dpi=(DEFAULT_DPI, DEFAULT_DPI))
        status_code, job_id, status_msg = ipp_send_print_job(
            caps,
            buf.getvalue(),
            document_format="image/jpeg",
            job_name=filename,
            copies=copies,
            sides=sides,
            color_mode=color_mode,
            paper_size=paper_size,
        )
        if status_code <= 0x0002:
            return f"IPP ({caps.ipp_url})", "image/jpeg", job_id

    # 4. Fallback: PCL5c/PCL5e Raster (Xerox SC2020 and PCL laser printers over IPP or raw TCP 9100)
    pcl_bytes = encode_pcl_raster(
        pages,
        dpi=DEFAULT_DPI,
        paper_size=paper_size,
        color_mode=color_mode,
        copies=copies,
        sides=sides,
        job_name=filename,
    )
    if caps.ipp_url and "application/vnd.hp-PCL" in fmts:
        status_code, job_id, status_msg = ipp_send_print_job(
            caps,
            pcl_bytes,
            document_format="application/vnd.hp-PCL",
            job_name=filename,
            copies=1,  # Copies embedded in PJL/PCL
            sides="one-sided",
            color_mode=color_mode,
            paper_size=paper_size,
        )
        if status_code <= 0x0002:
            return f"IPP ({caps.ipp_url})", "application/vnd.hp-PCL (PCL5c)", job_id

    _send_raw_tcp_9100(ip, pcl_bytes, port=port)
    return f"Raw TCP {port}", "PCL5c Raster (300 DPI)", None


def validate_printable_file(filename: str, content: bytes) -> None:
    """Validate that uploaded bytes are a non-empty supported printable file."""
    safe_name = Path(filename or "document").name
    if not content:
        raise ValueError(f"File '{safe_name}' is empty.")
    if len(content) > MAX_UPLOAD_BYTES:
        raise ValueError(f"File '{safe_name}' exceeds {MAX_UPLOAD_BYTES // (1024 * 1024)} MB limit.")

    ext = Path(safe_name).suffix.lower()
    is_pdf = ext == ".pdf" or content[:5] == b"%PDF-"
    if is_pdf:
        try:
            doc = pdfium.PdfDocument(content)
            if len(doc) == 0:
                doc.close()
                raise ValueError(f"PDF '{safe_name}' contains no pages.")
            doc.close()
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError(f"Invalid or encrypted PDF '{safe_name}': {exc}") from exc
        return
    if ext in IMAGE_EXTENSIONS:
        try:
            im = Image.open(io.BytesIO(content))
            im.verify()
        except Exception as exc:
            raise ValueError(f"Corrupted image '{safe_name}': {exc}") from exc
        return
    if ext == ".docx":
        extract_docx_text(content)
        return
    if ext in TEXT_EXTENSIONS or ext in RAW_EXTENSIONS:
        return
    # Unknown extension: try image, else allow UTF-8 text if no null bytes
    try:
        im = Image.open(io.BytesIO(content))
        im.verify()
        return
    except Exception:
        pass
    if b"\x00" in content[:1024]:
        raise ValueError(
            f"Unsupported binary file '{safe_name}'. "
            "Supported formats: PDF, PNG, JPG, WebP, BMP, TIFF, DOCX, TXT/CSV/MD/LOG, PCL/PS."
        )


def print_uploaded_file(
    ip: str,
    store: PrinterStore,
    *,
    filename: str,
    content: bytes,
    copies: int = 1,
    color_mode: ColorMode = "color",
    paper_size: PaperSize = "a4",
    sides: DuplexMode = "one-sided",
    page_range: str | None = None,
    fit_mode: FitMode = "fit",
) -> PrintJobResponse:
    """Validate, convert, and transmit an uploaded PDF, image, DOCX, text, or raw file to a printer."""
    clean_ip = validate_ipv4(ip)
    existing = store.get_record(clean_ip)
    target_port = existing.port if existing else 9100
    safe_name = Path(filename or "document").name

    if not content:
        return PrintJobResponse(status="error", ip=clean_ip, filename=safe_name, message="Uploaded file is empty.")
    if len(content) > MAX_UPLOAD_BYTES:
        return PrintJobResponse(
            status="error",
            ip=clean_ip,
            filename=safe_name,
            message=f"File exceeds {MAX_UPLOAD_BYTES // (1024 * 1024)} MB upload limit.",
        )

    ext = Path(safe_name).suffix.lower()
    is_pdf = ext == ".pdf" or content[:5] == b"%PDF-"

    # Simulated demo printer
    if existing and existing.is_demo:
        est_pages = 1
        if is_pdf:
            try:
                doc = pdfium.PdfDocument(content)
                est_pages = len(parse_page_range(page_range, len(doc)))
                doc.close()
            except Exception as exc:
                return PrintJobResponse(status="error", ip=clean_ip, filename=safe_name, message=str(exc))
        elif ext in IMAGE_EXTENSIONS:
            try:
                im = Image.open(io.BytesIO(content))
                est_pages = min(getattr(im, "n_frames", 1), MAX_RENDER_PAGES)
            except Exception as exc:
                return PrintJobResponse(status="error", ip=clean_ip, filename=safe_name, message=f"Corrupted image: {exc}")
        elif ext == ".docx":
            try:
                doc_text = extract_docx_text(content)
                est_pages = len(render_text_to_pages(doc_text, title=Path(safe_name).stem, paper_size=paper_size, dpi=150))
            except ValueError as exc:
                return PrintJobResponse(status="error", ip=clean_ip, filename=safe_name, message=str(exc))
        elif ext in TEXT_EXTENSIONS:
            text_str = content.decode("utf-8", errors="replace")
            est_pages = len(render_text_to_pages(text_str, title=safe_name, paper_size=paper_size, dpi=150))
        elif ext not in RAW_EXTENSIONS:
            if b"\x00" in content[:1024]:
                return PrintJobResponse(
                    status="error",
                    ip=clean_ip,
                    filename=safe_name,
                    message=(
                        f"Unsupported binary file type '{ext or 'unknown'}'. "
                        "Supported formats: PDF, PNG, JPG, WebP, BMP, TIFF, DOCX, TXT/CSV/MD/LOG, PCL/PS."
                    ),
                )
        updated = store.get_record(clean_ip)
        if updated:
            if updated.page_count is not None:
                updated.page_count += est_pages * copies
            updated.status_message = f"Printed {safe_name} ({est_pages}p x{copies})"
            updated.last_polled_at = utc_now_iso()
            store.upsert_printer(updated, preserve_user_fields=False)
        msg = f"[Simulated] Sent '{safe_name}' ({est_pages} page(s) x {copies}) to {clean_ip}."
        store.add_log("print_job", "success", msg, printer_ip=clean_ip)
        return PrintJobResponse(
            status="success",
            ip=clean_ip,
            filename=safe_name,
            pages=est_pages,
            copies=copies,
            transport="Simulated",
            document_format="demo",
            message=msg,
            printer=store.get_printer(clean_ip),
        )

    # Direct raw pass-through for .pcl / .ps / .prn
    if ext in RAW_EXTENSIONS:
        try:
            for _ in range(copies):
                _send_raw_tcp_9100(clean_ip, content, port=target_port)
        except OSError as exc:
            msg = f"Failed to send raw file '{safe_name}' to {clean_ip}:{target_port}: {exc}"
            store.add_log("print_job", "error", msg, printer_ip=clean_ip)
            return PrintJobResponse(status="error", ip=clean_ip, filename=safe_name, message=msg)

        msg = f"Sent raw stream '{safe_name}' ({len(content):,} bytes x {copies}) to {clean_ip}:{target_port}."
        store.add_log("print_job", "success", msg, printer_ip=clean_ip)
        return PrintJobResponse(
            status="success",
            ip=clean_ip,
            filename=safe_name,
            pages=1,
            copies=copies,
            transport=f"Raw TCP {target_port}",
            document_format="application/octet-stream",
            message=msg,
            printer=store.get_printer(clean_ip),
        )

    # Convert input into 300 DPI PIL pages
    try:
        raw_pdf_bytes: bytes | None = None
        if is_pdf:
            raw_pdf_bytes = content
            pages = render_pdf_to_pages(content, paper_size=paper_size, dpi=DEFAULT_DPI, page_range=page_range)
        elif ext in IMAGE_EXTENSIONS:
            pages = render_image_to_pages(content, paper_size=paper_size, dpi=DEFAULT_DPI, fit_mode=fit_mode)
        elif ext == ".docx":
            doc_text = extract_docx_text(content)
            pages = render_text_to_pages(doc_text, title=Path(safe_name).stem, paper_size=paper_size, dpi=DEFAULT_DPI)
        elif ext in TEXT_EXTENSIONS:
            text_str = content.decode("utf-8", errors="replace")
            pages = render_text_to_pages(
                text_str,
                title=safe_name,
                paper_size=paper_size,
                dpi=DEFAULT_DPI,
                monospace=(ext not in {".txt", ".md"}),
            )
        else:
            # Try opening as image first, then fallback to UTF-8 text if readable
            try:
                pages = render_image_to_pages(content, paper_size=paper_size, dpi=DEFAULT_DPI, fit_mode=fit_mode)
            except ValueError:
                if b"\x00" in content[:1024]:
                    raise ValueError(
                        f"Unsupported binary file type '{ext or 'unknown'}'. "
                        "Supported formats: PDF, PNG, JPG, WebP, BMP, TIFF, DOCX, TXT/CSV/MD/LOG, PCL/PS."
                    )
                text_str = content.decode("utf-8", errors="replace")
                pages = render_text_to_pages(text_str, title=safe_name, paper_size=paper_size, dpi=DEFAULT_DPI)
    except ValueError as exc:
        msg = f"Cannot print '{safe_name}': {exc}"
        store.add_log("print_job", "error", msg, printer_ip=clean_ip)
        return PrintJobResponse(status="error", ip=clean_ip, filename=safe_name, message=msg)

    try:
        transport, doc_fmt, job_id = _dispatch_pages_to_printer(
            clean_ip,
            pages,
            filename=safe_name,
            raw_pdf_bytes=raw_pdf_bytes,
            has_page_subset=bool(page_range and page_range.strip()),
            port=target_port,
            copies=copies,
            color_mode=color_mode,
            paper_size=paper_size,
            sides=sides,
        )
    except Exception as exc:
        msg = f"Failed to print '{safe_name}' on {clean_ip}: {exc}"
        store.add_log("print_job", "error", msg, printer_ip=clean_ip)
        return PrintJobResponse(status="error", ip=clean_ip, filename=safe_name, message=msg)

    job_suffix = f" (Job #{job_id})" if job_id is not None else ""
    msg = (
        f"Printed '{safe_name}' — {len(pages)} page(s) x {copies} copy/copies via {doc_fmt} "
        f"over {transport}{job_suffix}."
    )
    store.add_log("print_job", "success", msg, printer_ip=clean_ip)
    return PrintJobResponse(
        status="success",
        ip=clean_ip,
        filename=safe_name,
        pages=len(pages),
        copies=copies,
        transport=transport,
        document_format=doc_fmt,
        job_id=job_id,
        message=msg,
        printer=store.get_printer(clean_ip),
    )


def print_plain_text(
    ip: str,
    store: PrinterStore,
    *,
    text: str,
    title: str = "Quick Note",
    copies: int = 1,
    color_mode: ColorMode = "monochrome",
    paper_size: PaperSize = "a4",
    sides: DuplexMode = "one-sided",
) -> PrintJobResponse:
    """Render arbitrary typed/pasted text and send it directly to a network printer."""
    clean_ip = validate_ipv4(ip)
    existing = store.get_record(clean_ip)
    target_port = existing.port if existing else 9100
    safe_title = (title or "Quick Note").strip()[:120]

    pages = render_text_to_pages(text, title=safe_title, paper_size=paper_size, dpi=DEFAULT_DPI)

    if existing and existing.is_demo:
        updated = store.get_record(clean_ip)
        if updated:
            if updated.page_count is not None:
                updated.page_count += len(pages) * copies
            updated.status_message = f"Printed {safe_title} ({len(pages)}p x{copies})"
            updated.last_polled_at = utc_now_iso()
            store.upsert_printer(updated, preserve_user_fields=False)
        msg = f"[Simulated] Printed text '{safe_title}' ({len(pages)} page(s) x {copies}) to {clean_ip}."
        store.add_log("print_job", "success", msg, printer_ip=clean_ip)
        return PrintJobResponse(
            status="success",
            ip=clean_ip,
            filename=safe_title,
            pages=len(pages),
            copies=copies,
            transport="Simulated",
            document_format="demo",
            message=msg,
            printer=store.get_printer(clean_ip),
        )

    try:
        transport, doc_fmt, job_id = _dispatch_pages_to_printer(
            clean_ip,
            pages,
            filename=safe_title,
            raw_pdf_bytes=None,
            has_page_subset=False,
            port=target_port,
            copies=copies,
            color_mode=color_mode,
            paper_size=paper_size,
            sides=sides,
        )
    except Exception as exc:
        msg = f"Failed to print text '{safe_title}' on {clean_ip}: {exc}"
        store.add_log("print_job", "error", msg, printer_ip=clean_ip)
        return PrintJobResponse(status="error", ip=clean_ip, filename=safe_title, message=msg)

    job_suffix = f" (Job #{job_id})" if job_id is not None else ""
    msg = f"Printed '{safe_title}' — {len(pages)} page(s) x {copies} via {doc_fmt} over {transport}{job_suffix}."
    store.add_log("print_job", "success", msg, printer_ip=clean_ip)
    return PrintJobResponse(
        status="success",
        ip=clean_ip,
        filename=safe_title,
        pages=len(pages),
        copies=copies,
        transport=transport,
        document_format=doc_fmt,
        job_id=job_id,
        message=msg,
        printer=store.get_printer(clean_ip),
    )
