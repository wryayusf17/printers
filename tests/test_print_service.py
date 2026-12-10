"""Unit & loopback protocol tests for the universal IPP / PWG-Raster / PCL print engine."""

from __future__ import annotations

import http.server
import io
import socketserver
import struct
import threading
import zipfile

import pytest
from PIL import Image, ImageDraw

from app.print_service import (
    IppCapabilities,
    _ipp_attr,
    _tiff_packbits,
    encode_pcl_raster,
    encode_pwg_raster,
    extract_docx_text,
    ipp_send_print_job,
    parse_page_range,
    probe_ipp_capabilities,
    render_image_to_pages,
    render_pdf_to_pages,
    render_text_to_pages,
)


def _decode_pwg_raster(stream: bytes) -> list[tuple[bytes, bytes]]:
    """Independent PWG-Raster 5102.4 decoder to verify lossless round-trip encoding."""
    assert stream[:4] == b"RaS2"
    pos = 4
    pages: list[tuple[bytes, bytes]] = []
    while pos < len(stream):
        hdr = stream[pos : pos + 1796]
        assert len(hdr) == 1796
        pos += 1796
        width = struct.unpack_from(">I", hdr, 372)[0]
        height = struct.unpack_from(">I", hdr, 376)[0]
        bpp = struct.unpack_from(">I", hdr, 388)[0] // 8

        raw_pixels = bytearray()
        lines_decoded = 0
        while lines_decoded < height:
            repeat = stream[pos] + 1
            pos += 1
            line = bytearray()
            while len(line) < width * bpp:
                ctrl = stream[pos]
                pos += 1
                if ctrl <= 127:
                    count = ctrl + 1
                    px = stream[pos : pos + bpp]
                    pos += bpp
                    line.extend(px * count)
                else:
                    count = 257 - ctrl
                    chunk = stream[pos : pos + count * bpp]
                    pos += count * bpp
                    line.extend(chunk)
            assert len(line) == width * bpp
            for _ in range(repeat):
                raw_pixels.extend(line)
            lines_decoded += repeat
        assert lines_decoded == height
        pages.append((hdr, bytes(raw_pixels)))
    return pages


def _decode_tiff_packbits(data: bytes) -> bytes:
    out = bytearray()
    i = 0
    while i < len(data):
        ctrl = data[i]
        i += 1
        if ctrl <= 127:
            count = ctrl + 1
            out.extend(data[i : i + count])
            i += count
        elif ctrl != 128:
            count = 257 - ctrl
            out.extend(bytes([data[i]]) * count)
            i += 1
    return bytes(out)


def _make_sample_pdf(num_pages: int = 2) -> bytes:
    pages = []
    for idx in range(num_pages):
        img = Image.new("RGB", (600, 840), (255, 255, 255))
        draw = ImageDraw.Draw(img)
        color = (220, 40, 40) if idx % 2 == 0 else (30, 120, 220)
        draw.rectangle([50, 50, 550, 200], fill=color)
        pages.append(img)
    buf = io.BytesIO()
    pages[0].save(buf, format="PDF", resolution=72.0, save_all=True, append_images=pages[1:])
    return buf.getvalue()


def _make_sample_docx(paragraphs: list[str]) -> bytes:
    body = "".join(
        f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs
    )
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body}</w:body></w:document>"
    ).encode("utf-8")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", xml)
    return buf.getvalue()


def test_parse_page_range():
    assert parse_page_range(None, 5) == [0, 1, 2, 3, 4]
    assert parse_page_range("", 5) == [0, 1, 2, 3, 4]
    assert parse_page_range("2", 5) == [1]
    assert parse_page_range("3-5, 1, 3", 5) == [0, 2, 3, 4]

    with pytest.raises(ValueError):
        parse_page_range("0-2", 5)
    with pytest.raises(ValueError):
        parse_page_range("4-2", 5)
    with pytest.raises(ValueError):
        parse_page_range("6", 5)
    with pytest.raises(ValueError):
        parse_page_range("abc", 5)


def test_render_pdf_to_pages_and_range():
    pdf_bytes = _make_sample_pdf(num_pages=3)
    all_pages = render_pdf_to_pages(pdf_bytes, paper_size="a4", dpi=150)
    assert len(all_pages) == 3
    assert all_pages[0].size == (round(595 * 150 / 72.0), round(842 * 150 / 72.0))

    subset = render_pdf_to_pages(pdf_bytes, paper_size="a4", dpi=300, page_range="2-3")
    assert len(subset) == 2
    assert subset[0].size == (2480, 3508)
    # Page 2 has the blue header bar (verify non-white color rendered)
    assert subset[0].getpixel((1240, 450)) != (255, 255, 255)


def test_render_image_transparency_and_landscape():
    # Landscape RGBA image with transparent background and green center
    src = Image.new("RGBA", (400, 200), (0, 0, 0, 0))
    draw = ImageDraw.Draw(src)
    draw.rectangle([100, 50, 300, 150], fill=(10, 180, 90, 255))
    buf = io.BytesIO()
    src.save(buf, format="PNG")

    pages = render_image_to_pages(buf.getvalue(), paper_size="letter", dpi=150, fit_mode="fit")
    assert len(pages) == 1
    page = pages[0]
    assert page.mode == "RGB"
    # Corner must be pure white (transparency flattened)
    assert page.getpixel((5, 5)) == (255, 255, 255)
    # Center should contain green pixels
    center = page.getpixel((page.width // 2, page.height // 2))
    assert center[1] > 150 and center[0] < 50


def test_render_text_and_extract_docx():
    docx_bytes = _make_sample_docx(["Quarterly Printer Report", "All 46 printers online."])
    extracted = extract_docx_text(docx_bytes)
    assert "Quarterly Printer Report" in extracted
    assert "All 46 printers online." in extracted

    # Multi-page text pagination
    long_text = "\n".join(f"Line {i}: Printer status OK" for i in range(120))
    pages = render_text_to_pages(long_text, title="Fleet Log", paper_size="a4", dpi=150)
    assert len(pages) >= 2
    assert pages[0].mode == "RGB"


def test_encode_pwg_raster_color_and_duplex_roundtrip():
    # Build 2 varied test pages with solid white bands, long runs (>128px), and literal gradients
    w, h = 300, 40
    p1 = Image.new("RGB", (w, h), (255, 255, 255))
    d1 = ImageDraw.Draw(p1)
    d1.rectangle([0, 5, 299, 10], fill=(20, 120, 240))  # 300-px repeating run (>128)
    for x in range(w):
        p1.putpixel((x, 20), (x % 256, (x * 3) % 256, (255 - x) % 256))  # literal non-repeating row

    p2 = Image.new("RGB", (w, h), (255, 255, 255))
    d2 = ImageDraw.Draw(p2)
    d2.rectangle([10, 2, 60, 12], fill=(200, 30, 80))

    stream = encode_pwg_raster(
        [p1, p2],
        dpi=300,
        paper_size="a4",
        color_mode="color",
        sides="two-sided-long-edge",
        sheet_back="rotated",
    )
    decoded = _decode_pwg_raster(stream)
    assert len(decoded) == 2

    hdr1, px1 = decoded[0]
    assert hdr1[:9] == b"PwgRaster"
    assert struct.unpack_from(">I", hdr1, 272)[0] == 1  # Duplex
    assert struct.unpack_from(">II", hdr1, 276) == (300, 300)
    assert struct.unpack_from(">I", hdr1, 388)[0] == 24  # BitsPerPixel
    assert struct.unpack_from(">I", hdr1, 400)[0] == 19  # sRGB
    assert struct.unpack_from(">I", hdr1, 452)[0] == 2  # TotalPageCount
    assert struct.unpack_from(">i", hdr1, 456)[0] == 1  # CrossFeedTransform page 1
    assert px1 == p1.tobytes()

    hdr2, px2 = decoded[1]
    # Back side rotated 180° for sheet_back="rotated" + long-edge duplex
    assert struct.unpack_from(">i", hdr2, 456)[0] == -1
    assert struct.unpack_from(">i", hdr2, 460)[0] == -1
    assert px2 == p2.rotate(180).tobytes()


def test_encode_pwg_raster_monochrome_roundtrip():
    img = Image.new("RGB", (180, 20), (255, 255, 255))
    for x in range(180):
        v = (x * 7) % 256
        img.putpixel((x, 10), (v, v, v))
    stream = encode_pwg_raster([img], dpi=300, paper_size="letter", color_mode="monochrome")
    decoded = _decode_pwg_raster(stream)
    assert len(decoded) == 1
    hdr, px = decoded[0]
    assert struct.unpack_from(">I", hdr, 388)[0] == 8  # BitsPerPixel
    assert struct.unpack_from(">I", hdr, 400)[0] == 18  # sGray
    assert px == img.convert("L").tobytes()


def test_encode_pcl_raster_and_tiff_packbits():
    sample = b"\x00" * 50 + bytes(range(10, 40)) + b"\xaa" * 140 + b"\x01\x02\x03"
    assert _decode_tiff_packbits(_tiff_packbits(sample)) == sample

    img = Image.new("RGB", (64, 16), (255, 255, 255))
    ImageDraw.Draw(img).rectangle([8, 4, 40, 12], fill=(0, 90, 200))

    pcl_color = encode_pcl_raster([img], dpi=300, paper_size="a4", color_mode="color", copies=2)
    assert b"@PJL SET COPIES=2" in pcl_color
    assert b"@PJL ENTER LANGUAGE=PCL" in pcl_color
    assert b"\x1b*v6W\x00\x03\x00\x08\x08\x08" in pcl_color
    assert b"\x1b*b2M" in pcl_color
    assert b"\x0c" in pcl_color
    assert b"@PJL EOJ" in pcl_color

    pcl_mono = encode_pcl_raster([img], dpi=300, paper_size="letter", color_mode="monochrome", sides="two-sided-short-edge")
    assert b"@PJL SET DUPLEX=ON" in pcl_mono
    assert b"@PJL SET BINDING=SHORTEDGE" in pcl_mono
    assert b"\x1b*v6W" not in pcl_mono
    assert b"\x0c" in pcl_mono


def test_ipp_print_job_against_local_mock_server():
    received: dict[str, bytes] = {}

    class MockIppHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            pass

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length)
            received["path"] = self.path.encode("ascii")
            received["body"] = body
            op = struct.unpack(">H", body[2:4])[0]
            if op == 0x0002:  # Print-Job
                resp = (
                    b"\x02\x00\x00\x00"
                    + body[4:8]
                    + b"\x01"
                    + _ipp_attr(0x47, "attributes-charset", b"utf-8")
                    + _ipp_attr(0x48, "attributes-natural-language", b"en")
                    + _ipp_attr(0x41, "status-message", b"successful-ok")
                    + b"\x02"
                    + _ipp_attr(0x21, "job-id", struct.pack(">i", 42))
                    + b"\x03"
                )
            else:
                resp = (
                    b"\x02\x00\x00\x00"
                    + body[4:8]
                    + b"\x01"
                    + _ipp_attr(0x47, "attributes-charset", b"utf-8")
                    + _ipp_attr(0x48, "attributes-natural-language", b"en")
                    + b"\x04"
                    + _ipp_attr(0x49, "document-format-supported", b"image/pwg-raster")
                    + _ipp_attr(0x49, "", b"application/pdf")
                    + _ipp_attr(0x44, "sides-supported", b"one-sided")
                    + _ipp_attr(0x44, "", b"two-sided-long-edge")
                    + _ipp_attr(0x22, "color-supported", b"\x01")
                    + _ipp_attr(0x33, "copies-supported", struct.pack(">ii", 1, 99))
                    + b"\x03"
                )
            self.send_response(200)
            self.send_header("Content-Type", "application/ipp")
            self.send_header("Content-Length", str(len(resp)))
            self.end_headers()
            self.wfile.write(resp)

    with socketserver.TCPServer(("127.0.0.1", 0), MockIppHandler) as server:
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            caps = IppCapabilities(
                ipp_url=f"http://127.0.0.1:{port}/ipp/print",
                ipp_version=b"\x02\x00",
                document_formats=["image/pwg-raster"],
                sides_supported=["one-sided", "two-sided-long-edge"],
                color_supported=True,
                max_copies=99,
            )
            status_code, job_id, status_msg = ipp_send_print_job(
                caps,
                b"RaS2DUMMYRASTER",
                document_format="image/pwg-raster",
                job_name="invoice.pdf",
                copies=3,
                sides="two-sided-long-edge",
                color_mode="color",
                paper_size="a4",
            )
            assert status_code == 0x0000
            assert job_id == 42
            assert status_msg == "successful-ok"
            assert received["body"].endswith(b"RaS2DUMMYRASTER")
            assert b"image/pwg-raster" in received["body"]
            assert b"invoice.pdf" in received["body"]
            assert b"two-sided-long-edge" in received["body"]
            assert b"iso_a4_210x297mm" in received["body"]
        finally:
            server.shutdown()
