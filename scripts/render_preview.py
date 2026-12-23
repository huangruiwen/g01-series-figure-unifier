#!/usr/bin/env python3
"""PNG preview renderer for unified SVG figures.

Backend priority:
  1. cairosvg (Python)
  2. rsvg-convert / inkscape / magick / convert (CLI)
  3. svglib + reportlab (Python)
  4. Pure-stdlib rasterizer (real geometry/colors from the SVG, no third-party deps)

The stdlib fallback is intentionally a *content-derived* preview: it parses the
actual SVG primitives and paints them into a PNG using zlib/struct. It never
writes a blank placeholder image.
"""

from __future__ import annotations

import math
import os
import re
import shutil
import struct
import subprocess
import zlib
from typing import Dict, List, Optional, Tuple

import xml.etree.ElementTree as ET

from svg_lib import (SVG_NS, attr, estimate_bbox, fmt_num, hex_to_rgb,
                     localname, normalize_color, parse_viewbox)


# ---------------------------------------------------------------------------
# Minimal 5x7 bitmap font for ASCII text previews (stdlib fallback only)
# ---------------------------------------------------------------------------

FONT_5X7: Dict[str, List[str]] = {
    "A": ["01110", "10001", "10001", "11111", "10001", "10001", "10001"],
    "B": ["11110", "10001", "10001", "11110", "10001", "10001", "11110"],
    "C": ["01111", "10000", "10000", "10000", "10000", "10000", "01111"],
    "D": ["11110", "10001", "10001", "10001", "10001", "10001", "11110"],
    "E": ["11111", "10000", "10000", "11110", "10000", "10000", "11111"],
    "F": ["11111", "10000", "10000", "11110", "10000", "10000", "10000"],
    "G": ["01111", "10000", "10000", "10111", "10001", "10001", "01110"],
    "H": ["10001", "10001", "10001", "11111", "10001", "10001", "10001"],
    "I": ["11111", "00100", "00100", "00100", "00100", "00100", "11111"],
    "J": ["00111", "00010", "00010", "00010", "10010", "10010", "01100"],
    "K": ["10001", "10010", "10100", "11000", "10100", "10010", "10001"],
    "L": ["10000", "10000", "10000", "10000", "10000", "10000", "11111"],
    "M": ["10001", "11011", "10101", "10101", "10001", "10001", "10001"],
    "N": ["10001", "11001", "10101", "10011", "10001", "10001", "10001"],
    "O": ["01110", "10001", "10001", "10001", "10001", "10001", "01110"],
    "P": ["11110", "10001", "10001", "11110", "10000", "10000", "10000"],
    "Q": ["01110", "10001", "10001", "10001", "10101", "10010", "01101"],
    "R": ["11110", "10001", "10001", "11110", "10100", "10010", "10001"],
    "S": ["01111", "10000", "10000", "01110", "00001", "00001", "11110"],
    "T": ["11111", "00100", "00100", "00100", "00100", "00100", "00100"],
    "U": ["10001", "10001", "10001", "10001", "10001", "10001", "01110"],
    "V": ["10001", "10001", "10001", "10001", "10001", "01010", "00100"],
    "W": ["10001", "10001", "10001", "10101", "10101", "11011", "10001"],
    "X": ["10001", "10001", "01010", "00100", "01010", "10001", "10001"],
    "Y": ["10001", "10001", "01010", "00100", "00100", "00100", "00100"],
    "Z": ["11111", "00001", "00010", "00100", "01000", "10000", "11111"],
    "0": ["01110", "10001", "10011", "10101", "11001", "10001", "01110"],
    "1": ["00100", "01100", "00100", "00100", "00100", "00100", "01110"],
    "2": ["01110", "10001", "00001", "00010", "00100", "01000", "11111"],
    "3": ["11110", "00001", "00001", "01110", "00001", "00001", "11110"],
    "4": ["00010", "00110", "01010", "10010", "11111", "00010", "00010"],
    "5": ["11111", "10000", "11110", "00001", "00001", "10001", "01110"],
    "6": ["00110", "01000", "10000", "11110", "10001", "10001", "01110"],
    "7": ["11111", "00001", "00010", "00100", "01000", "01000", "01000"],
    "8": ["01110", "10001", "10001", "01110", "10001", "10001", "01110"],
    "9": ["01110", "10001", "10001", "01111", "00001", "00010", "01100"],
    " ": ["00000"] * 7, ".": ["00000", "00000", "00000", "00000", "00000", "01100", "01100"],
    "-": ["00000", "00000", "00000", "11111", "00000", "00000", "00000"],
    "_": ["00000", "00000", "00000", "00000", "00000", "00000", "11111"],
    ":": ["00000", "01100", "01100", "00000", "01100", "01100", "00000"],
    "/": ["00001", "00010", "00010", "00100", "01000", "01000", "10000"],
    "%": ["11001", "11010", "00010", "00100", "01000", "01011", "10011"],
    "(": ["00010", "00100", "01000", "01000", "01000", "00100", "00010"],
    ")": ["01000", "00100", "00010", "00010", "00010", "00100", "01000"],
}


# ---------------------------------------------------------------------------
# Tiny RGBA canvas -> PNG
# ---------------------------------------------------------------------------

class Canvas:
    def __init__(self, width: int, height: int, bg: Tuple[int, int, int] = (255, 255, 255)):
        self.w = max(1, int(width))
        self.h = max(1, int(height))
        self.buf = bytearray(self.w * self.h * 3)
        self.set_background(bg)

    def set_background(self, rgb: Tuple[int, int, int]) -> None:
        row = bytes(rgb) * self.w
        for y in range(self.h):
            self.buf[y * self.w * 3:(y + 1) * self.w * 3] = row

    def pixel(self, x: int, y: int, rgb: Tuple[int, int, int]) -> None:
        if 0 <= x < self.w and 0 <= y < self.h:
            i = (y * self.w + x) * 3
            self.buf[i:i + 3] = bytes(rgb)

    def rect(self, x0: float, y0: float, x1: float, y1: float,
             rgb: Tuple[int, int, int]) -> None:
        for y in range(max(0, int(math.floor(y0))), min(self.h, int(math.ceil(y1)) + 1)):
            for x in range(max(0, int(math.floor(x0))), min(self.w, int(math.ceil(x1)) + 1)):
                self.pixel(x, y, rgb)

    def line(self, x0: float, y0: float, x1: float, y1: float,
             rgb: Tuple[int, int, int], width: float = 1.0) -> None:
        dx, dy = x1 - x0, y1 - y0
        steps = max(1, int(max(abs(dx), abs(dy)) * 1.5))
        r = max(0.0, width / 2.0)
        for s in range(steps + 1):
            t = s / steps
            x, y = x0 + dx * t, y0 + dy * t
            if r <= 0.6:
                self.pixel(int(round(x)), int(round(y)), rgb)
            else:
                self.rect(x - r, y - r, x + r, y + r, rgb)

    def circle(self, cx: float, cy: float, rx: float, ry: float,
               fill: Optional[Tuple[int, int, int]],
               stroke: Optional[Tuple[int, int, int]], sw: float) -> None:
        rx, ry = max(0.5, rx), max(0.5, ry)
        x0, x1 = max(0, int(cx - rx - sw)), min(self.w - 1, int(cx + rx + sw))
        y0, y1 = max(0, int(cy - ry - sw)), min(self.h - 1, int(cy + ry + sw))
        for y in range(y0, y1 + 1):
            for x in range(x0, x1 + 1):
                d = ((x - cx) / rx) ** 2 + ((y - cy) / ry) ** 2
                if fill is not None and d <= 1.0:
                    self.pixel(x, y, fill)
                elif stroke is not None and abs(math.sqrt(d) - 1.0) * min(rx, ry) <= max(0.7, sw / 2):
                    self.pixel(x, y, stroke)

    def text(self, x: float, y: float, s: str, rgb: Tuple[int, int, int], scale: int = 2) -> None:
        cursor = int(x)
        for ch in s.upper()[:120]:
            glyph = FONT_5X7.get(ch, FONT_5X7[" "])
            for row, bits in enumerate(glyph):
                for col, bit in enumerate(bits):
                    if bit == "1":
                        self.rect(cursor + col * scale, int(y) + row * scale,
                                  cursor + (col + 1) * scale - 1, int(y) + (row + 1) * scale - 1, rgb)
            cursor += 6 * scale

    def png_bytes(self) -> bytes:
        raw = bytearray()
        stride = self.w * 3
        for y in range(self.h):
            raw.append(0)
            raw.extend(self.buf[y * stride:(y + 1) * stride])

        def chunk(tag: bytes, data: bytes) -> bytes:
            return (struct.pack(">I", len(data)) + tag + data +
                    struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

        ihdr = struct.pack(">IIBBBBB", self.w, self.h, 8, 2, 0, 0, 0)
        return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) +
                chunk(b"IDAT", zlib.compress(bytes(raw), 6)) + chunk(b"IEND", b""))


def _rgb(val: Optional[str], default: Optional[Tuple[int, int, int]] = None) -> Optional[Tuple[int, int, int]]:
    c = normalize_color(val)
    if not c or c == "none":
        return default
    return hex_to_rgb(c)


def _parse_points(s: str) -> List[Tuple[float, float]]:
    nums = [float(n) for n in re.findall(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", s)]
    return list(zip(nums[0::2], nums[1::2]))


def _path_segments(d: str) -> List[Tuple[str, List[float]]]:
    tokens = re.findall(r"[A-Za-z]|[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", d)
    out: List[Tuple[str, List[float]]] = []
    cmd = ""
    buf: List[float] = []
    for t in tokens:
        if t.isalpha():
            if cmd:
                out.append((cmd, buf))
            cmd, buf = t, []
        else:
            buf.append(float(t))
    if cmd:
        out.append((cmd, buf))
    return out


def stdlib_render(svg_path: str, png_path: str, max_dim: int = 1400) -> str:
    """Render a real content-derived PNG preview using only the Python stdlib."""
    root = ET.parse(svg_path).getroot()
    vx, vy, vw, vh = parse_viewbox(root, root)
    vw, vh = max(1.0, vw), max(1.0, vh)
    scale = min(max_dim / max(vw, vh), 1.6)
    W, H = max(64, int(math.ceil(vw * scale))), max(64, int(math.ceil(vh * scale)))

    def tx(x: float) -> float:
        return (x - vx) * scale

    def ty(y: float) -> float:
        return (y - vy) * scale

    bg = _rgb(attr(root, "style") or "#ffffff", (255, 255, 255))
    m = re.search(r"background(?:-color)?\s*:\s*([^;]+)", attr(root, "style"))
    if m:
        bg = _rgb(m.group(1), bg)
    canvas = Canvas(W, H, bg or (255, 255, 255))

    def paint(elem: ET.Element) -> None:
        name = localname(elem.tag)
        if name in ("defs", "clippath", "mask", "metadata", "style", "script", "symbol"):
            return
        style = attr(elem, "style")
        def prop(k: str) -> str:
            v = attr(elem, k)
            if v:
                return v
            if style:
                mm = re.search(r"(?:^|;)\s*" + re.escape(k) + r"\s*:\s*([^;]+)", style)
                if mm:
                    return mm.group(1).strip()
            return ""
        fill = _rgb(prop("fill"), None)
        stroke = _rgb(prop("stroke"), None)
        sw = max(1.0, float(re.findall(r"[-+]?\d*\.?\d+", prop("stroke-width"))[0])
                 * scale) if re.search(r"\d", prop("stroke-width")) else 1.2
        if name == "rect":
            x, y = tx(float(attr(elem, "x", "0"))), ty(float(attr(elem, "y", "0")))
            w, h = float(attr(elem, "width", "0")) * scale, float(attr(elem, "height", "0")) * scale
            if fill:
                canvas.rect(x, y, x + w, y + h, fill)
            if stroke:
                canvas.line(x, y, x + w, y, stroke, sw)
                canvas.line(x + w, y, x + w, y + h, stroke, sw)
                canvas.line(x + w, y + h, x, y + h, stroke, sw)
                canvas.line(x, y + h, x, y, stroke, sw)
        elif name == "circle":
            cx = tx(float(attr(elem, "cx", "0")))
            cy = ty(float(attr(elem, "cy", "0")))
            r = float(attr(elem, "r", "0")) * scale
            canvas.circle(cx, cy, r, r, fill, stroke, sw)
        elif name == "ellipse":
            cx, cy = tx(float(attr(elem, "cx", "0"))), ty(float(attr(elem, "cy", "0")))
            rx, ry = float(attr(elem, "rx", "0")) * scale, float(attr(elem, "ry", "0")) * scale
            canvas.circle(cx, cy, rx, ry, fill, stroke, sw)
        elif name == "line":
            x1, y1 = tx(float(attr(elem, "x1", "0"))), ty(float(attr(elem, "y1", "0")))
            x2, y2 = tx(float(attr(elem, "x2", "0"))), ty(float(attr(elem, "y2", "0")))
            canvas.line(x1, y1, x2, y2, stroke or fill or (60, 60, 60), sw)
        elif name in ("polyline", "polygon"):
            pts = [(tx(x), ty(y)) for x, y in _parse_points(attr(elem, "points"))]
            col = stroke or fill or (60, 60, 60)
            for a, b in zip(pts, pts[1:]):
                canvas.line(a[0], a[1], b[0], b[1], col, sw)
            if name == "polygon" and len(pts) > 2:
                canvas.line(pts[-1][0], pts[-1][1], pts[0][0], pts[0][1], col, sw)
        elif name == "path":
            col = stroke or fill or (60, 60, 60)
            cur = (0.0, 0.0)
            start = (0.0, 0.0)
            for cmd, nums in _path_segments(attr(elem, "d")):
                u = cmd.upper()
                i = 0
                while i < len(nums):
                    if u in ("M", "L", "T"):
                        x, y = tx(nums[i]), ty(nums[i + 1])
                        if u == "M":
                            start = (x, y)
                        elif cmd == u.upper():
                            canvas.line(cur[0], cur[1], x, y, col, sw)
                        cur = (x, y)
                        i += 2
                    elif u == "H":
                        x = tx(nums[i])
                        canvas.line(cur[0], cur[1], x, cur[1], col, sw)
                        cur = (x, cur[1])
                        i += 1
                    elif u == "V":
                        y = ty(nums[i])
                        canvas.line(cur[0], cur[1], cur[0], y, col, sw)
                        cur = (cur[0], y)
                        i += 1
                    elif u == "C" and i + 5 < len(nums):
                        p1, p2, p3 = (tx(nums[i]), ty(nums[i + 1])), (tx(nums[i + 2]), ty(nums[i + 3])), (tx(nums[i + 4]), ty(nums[i + 5]))
                        for k in range(1, 13):
                            t = k / 12.0
                            mt = 1 - t
                            x = mt**3 * cur[0] + 3 * mt**2 * t * p1[0] + 3 * mt * t**2 * p2[0] + t**3 * p3[0]
                            y = mt**3 * cur[1] + 3 * mt**2 * t * p1[1] + 3 * mt * t**2 * p2[1] + t**3 * p3[1]
                            canvas.line(cur[0], cur[1], x, y, col, sw)
                            cur = (x, y)
                        i += 6
                    elif u == "Z":
                        canvas.line(cur[0], cur[1], start[0], start[1], col, sw)
                        cur = start
                        i += 0
                        break
                    else:
                        i += 2
        elif name in ("text", "tspan"):
            txt = "".join(elem.itertext()).strip()
            fs = re.search(r"[-+]?\d*\.?\d+", prop("font-size"))
            scale_font = max(1, int(round((float(fs.group(0)) if fs else 12.0) * scale / 7.0)))
            canvas.text(tx(float(attr(elem, "x", "0"))), ty(float(attr(elem, "y", "0"))) - scale_font * 6,
                        txt, fill or stroke or (30, 41, 59), scale_font)
        for child in elem:
            paint(child)

    for child in root:
        paint(child)
    with open(png_path, "wb") as f:
        f.write(canvas.png_bytes())
    return "stdlib"


def render_svg(svg_path: str, png_path: str) -> str:
    """Try the best available renderer; always return the backend name used."""
    try:
        import cairosvg  # type: ignore
        cairosvg.svg2png(url=svg_path, write_to=png_path)
        return "cairosvg"
    except Exception:
        pass

    for cmd, args in (
        ("rsvg-convert", ["-o", png_path, svg_path]),
        ("inkscape", ["--export-type=png", "--export-filename=" + png_path, svg_path]),
        ("magick", [svg_path, png_path]),
        ("convert", [svg_path, png_path]),
    ):
        exe = shutil.which(cmd)
        if exe:
            try:
                r = subprocess.run([exe] + args, capture_output=True, timeout=30)
                if r.returncode == 0 and os.path.exists(png_path) and os.path.getsize(png_path) > 0:
                    return cmd
            except Exception:
                pass

    try:
        from svglib.svglib import svg2rlg  # type: ignore
        from reportlab.graphics import renderPM  # type: ignore
        drawing = svg2rlg(svg_path)
        if drawing is not None:
            renderPM.drawToFile(drawing, png_path, fmt="PNG")
            return "svglib"
    except Exception:
        pass

    return stdlib_render(svg_path, png_path)


if __name__ == "__main__":
    import sys
    if len(sys.argv) != 3:
        raise SystemExit("usage: render_preview.py <in.svg> <out.png>")
    print(render_svg(sys.argv[1], sys.argv[2]))
