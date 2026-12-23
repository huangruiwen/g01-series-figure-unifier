#!/usr/bin/env python3
"""Deterministic, structure-preserving SVG style unification helpers.

Design contract:
  * NEVER add, remove or reorder scientific content elements (text, numbers, paths
    that encode data, layout coordinates, viewBox, transforms).
  * ONLY normalize presentation attributes (fill, stroke, font, stroke-width, ...)
    and, when an explicit asset mapping requests it, inject reusable <symbol>/<use>
    asset instances.
  * All rules are driven by a parsed StyleSpec extracted from the case style.json,
    with a documented fallback palette when keys are missing.
"""

from __future__ import annotations

import colorsys
import copy
import json
import math
import re
from collections import Counter, OrderedDict
from typing import Any, Dict, Iterable, List, Optional, Tuple

import xml.etree.ElementTree as ET

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
ET.register_namespace("", SVG_NS)
ET.register_namespace("xlink", XLINK_NS)


def localname(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def q(name: str) -> str:
    """Qualified SVG attribute name for presentation attributes (no namespace)."""
    return name


def attr(elem: ET.Element, name: str, default: str = "") -> str:
    for k, v in elem.attrib.items():
        if localname(k) == name:
            return v
    return default


def set_attr(elem: ET.Element, name: str, value: str) -> None:
    for k in list(elem.attrib.keys()):
        if localname(k) == name:
            del elem.attrib[k]
    elem.attrib[name] = value


def del_attr(elem: ET.Element, name: str) -> None:
    for k in list(elem.attrib.keys()):
        if localname(k) == name:
            del elem.attrib[k]


def style_attr(elem: ET.Element) -> str:
    return attr(elem, "style")


def get_prop(elem: ET.Element, name: str, default: str = "") -> str:
    """Read a presentation property from either an XML attribute or inline CSS."""
    v = attr(elem, name)
    if v:
        return v
    style = style_attr(elem)
    if style:
        m = re.search(r"(?:^|;)\s*" + re.escape(name) + r"\s*:\s*([^;]+)", style, re.I)
        if m:
            return m.group(1).strip()
    return default


def set_prop(elem: ET.Element, name: str, value: str) -> None:
    """Update a presentation property in place, preserving inline-CSS location."""
    style = style_attr(elem)
    if style and re.search(r"(?:^|;)\s*" + re.escape(name) + r"\s*:", style, re.I):
        parts = [p for p in style.split(";")]
        out = []
        replaced = False
        for p in parts:
            if re.match(r"\s*" + re.escape(name) + r"\s*:", p, re.I):
                out.append(name + ":" + value)
                replaced = True
            elif p.strip():
                out.append(p.strip())
        if not replaced:
            out.append(name + ":" + value)
        set_attr(elem, "style", ";".join(out))
    else:
        set_attr(elem, name, value)


# ---------------------------------------------------------------------------
# Color utilities
# ---------------------------------------------------------------------------

NAMED_COLORS: Dict[str, str] = {
    "black": "#000000", "white": "#ffffff", "gray": "#808080", "grey": "#808080",
    "lightgray": "#d3d3d3", "lightgrey": "#d3d3d3", "darkgray": "#a9a9a9",
    "silver": "#c0c0c0", "red": "#d62728", "green": "#2ca02c", "blue": "#1f77b4",
    "orange": "#ff7f0e", "purple": "#9467bd", "brown": "#8c564b", "pink": "#e377c2",
    "yellow": "#bcbd22", "cyan": "#17becf", "navy": "#1a365d", "teal": "#0f766e",
    "indigo": "#4f46e5", "slate": "#475569", "gold": "#d97706", "transparent": "none",
}

HEX_RE = re.compile(r"^#([0-9a-fA-F]{3}|[0-9a-fA-F]{4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")
RGB_RE = re.compile(r"^rgba?\(\s*([^)]*)\)$", re.I)
HSL_RE = re.compile(r"^hsla?\(\s*([^)]*)\)$", re.I)


def normalize_color(value: Optional[str]) -> Optional[str]:
    """Return lowercase #rrggbb (or 'none') for a CSS color, else None."""
    if value is None:
        return None
    s = str(value).strip().lower()
    if not s or s in ("none", "transparent", "currentcolor", "inherit", "url(none)"):
        return "none" if s in ("none", "transparent") else None
    if s in NAMED_COLORS:
        return NAMED_COLORS[s]
    m = HEX_RE.match(s)
    if m:
        h = m.group(1)
        if len(h) in (3, 4):
            return "#" + "".join(ch * 2 for ch in h[:3])
        return "#" + h[:6]
    m = RGB_RE.match(s)
    if m:
        parts = [p.strip().rstrip("%") for p in m.group(1).replace("/", ",").split(",")]
        nums: List[float] = []
        for p in parts[:3]:
            try:
                v = float(p)
                if "%" in m.group(1):
                    v = v * 255.0 / 100.0
                nums.append(max(0.0, min(255.0, v)))
            except ValueError:
                return None
        if len(nums) == 3:
            return "#%02x%02x%02x" % tuple(int(round(n)) for n in nums)
    m = HSL_RE.match(s)
    if m:
        parts = [p.strip().rstrip("%") for p in m.group(1).replace("/", ",").split(",")]
        try:
            h = float(parts[0]) % 360.0 / 360.0
            s_ = max(0.0, min(1.0, float(parts[1].rstrip("%")) / (100.0 if "%" in m.group(1) else 1.0)))
            l_ = max(0.0, min(1.0, float(parts[2].rstrip("%")) / (100.0 if "%" in m.group(1) else 1.0)))
            r, g, b = colorsys.hls_to_rgb(h, l_, s_)
            return "#%02x%02x%02x" % (int(r * 255), int(g * 255), int(b * 255))
        except (ValueError, IndexError):
            return None
    return None


def luminance(hex_color: str) -> float:
    c = normalize_color(hex_color) or "#808080"
    if c == "none":
        return 1.0
    r, g, b = (int(c[i:i + 2], 16) / 255.0 for i in (1, 3, 5))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def is_dark(hex_color: str) -> bool:
    return luminance(hex_color) < 0.45


def hex_to_rgb(hex_color: str) -> Tuple[int, int, int]:
    c = normalize_color(hex_color) or "#808080"
    if c == "none":
        c = "#ffffff"
    return (int(c[1:3], 16), int(c[3:5], 16), int(c[5:7], 16))


# ---------------------------------------------------------------------------
# StyleSpec: extract a canonical visual spec from arbitrary style.json
# ---------------------------------------------------------------------------

DEFAULT_STYLE: Dict[str, Any] = {
    "palette": {
        "background": "#ffffff",
        "surface": "#f4f7fb",
        "border": "#cbd5e1",
        "text": "#1e293b",
        "muted": "#64748b",
        "grid": "#e2e8f0",
        "primary": "#2563eb",
        "secondary": "#0d9488",
        "accent": "#f59e0b",
        "danger": "#dc2626",
        "success": "#16a34a",
        "icon": "#334155",
    },
    "typography": {
        "family": "Arial, Helvetica, sans-serif",
        "title_size": 18.0,
        "body_size": 13.0,
        "small_size": 10.0,
        "title_weight": "700",
        "body_weight": "400",
    },
    "line": {
        "width": 2.4,
        "thin_width": 1.2,
        "cap": "round",
        "join": "round",
        "dash": "",
    },
    "shape": {
        "radius": 8.0,
        "fill_opacity": 1.0,
        "stroke_opacity": 1.0,
    },
    "icon": {
        "stroke": "#334155",
        "fill": "#f4f7fb",
        "stroke_width": 1.8,
    },
}

# Semantic key aliases (lowercased, punctuation stripped)
KEY_ALIASES: Dict[str, Tuple[str, str]] = {
    # palette key -> (group, slot)
    "background": ("palette", "background"), "bg": ("palette", "background"),
    "canvas": ("palette", "background"), "backgroundcolor": ("palette", "background"),
    "pagebackground": ("palette", "background"), "backdrop": ("palette", "background"),
    "背景": ("palette", "background"), "背景色": ("palette", "background"),
    "surface": ("palette", "surface"), "card": ("palette", "surface"),
    "panel": ("palette", "surface"), "cardfill": ("palette", "surface"),
    "panelbackground": ("palette", "surface"), "卡片": ("palette", "surface"),
    "border": ("palette", "border"), "stroke": ("palette", "border"),
    "outline": ("palette", "border"), "frame": ("palette", "border"), "边框": ("palette", "border"),
    "text": ("palette", "text"), "textcolor": ("palette", "text"),
    "fontcolor": ("palette", "text"), "foreground": ("palette", "text"),
    "fg": ("palette", "text"), "正文": ("palette", "text"), "文字": ("palette", "text"),
    "muted": ("palette", "muted"), "secondarytext": ("palette", "muted"),
    "caption": ("palette", "muted"), "subtitle": ("palette", "muted"),
    "grid": ("palette", "grid"), "gridcolor": ("palette", "grid"),
    "axis": ("palette", "grid"), "axiscolor": ("palette", "grid"), "网格": ("palette", "grid"),
    "primary": ("palette", "primary"), "main": ("palette", "primary"),
    "primarycolor": ("palette", "primary"), "maincolor": ("palette", "primary"),
    "blue": ("palette", "primary"), "主色": ("palette", "primary"),
    "secondary": ("palette", "secondary"), "secondarycolor": ("palette", "secondary"),
    "teal": ("palette", "secondary"), "辅色": ("palette", "secondary"),
    "accent": ("palette", "accent"), "accentcolor": ("palette", "accent"),
    "highlight": ("palette", "accent"), "orange": ("palette", "accent"), "强调色": ("palette", "accent"),
    "danger": ("palette", "danger"), "error": ("palette", "danger"), "red": ("palette", "danger"),
    "success": ("palette", "success"), "green": ("palette", "success"),
    "icon": ("palette", "icon"), "iconcolor": ("palette", "icon"), "iconstroke": ("palette", "icon"),
    # typography
    "fontfamily": ("typography", "family"), "font": ("typography", "family"),
    "fontstack": ("typography", "family"), "typeface": ("typography", "family"),
    "字体": ("typography", "family"),
    "titlesize": ("typography", "title_size"), "headingsize": ("typography", "title_size"),
    "fontsize": ("typography", "body_size"), "bodyfontsize": ("typography", "body_size"),
    "textsize": ("typography", "body_size"), "字号": ("typography", "body_size"),
    "smallsize": ("typography", "small_size"), "captionsize": ("typography", "small_size"),
    "footnotesize": ("typography", "small_size"),
    "titleweight": ("typography", "title_weight"), "fontweight": ("typography", "body_weight"),
    # line
    "strokewidth": ("line", "width"), "linewidth": ("line", "width"),
    "line_thickness": ("line", "width"), "thickness": ("line", "width"),
    "线宽": ("line", "width"),
    "thinstrokewidth": ("line", "thin_width"), "thinlinewidth": ("line", "thin_width"),
    "gridstrokewidth": ("line", "thin_width"),
    "linecap": ("line", "cap"), "stroke-linecap": ("line", "cap"),
    "linejoin": ("line", "join"), "stroke-linejoin": ("line", "join"),
    "dasharray": ("line", "dash"), "stroke-dasharray": ("line", "dash"),
    # shape
    "radius": ("shape", "radius"), "cornerradius": ("shape", "radius"),
    "borderradius": ("shape", "radius"), "圆角": ("shape", "radius"),
    "fillopacity": ("shape", "fill_opacity"), "strokeopacity": ("shape", "stroke_opacity"),
}


def _clean_key(k: str) -> str:
    return re.sub(r"[\s_\-\.]", "", str(k)).lower()


def _as_float(v: Any, default: float) -> float:
    try:
        if isinstance(v, str):
            m = re.search(r"[-+]?\d*\.?\d+", v)
            return float(m.group(0)) if m else default
        return float(v)
    except (TypeError, ValueError):
        return default


def _font_family(v: Any) -> str:
    if isinstance(v, (list, tuple)):
        return ", ".join(str(x) for x in v)
    s = str(v).strip()
    if not s:
        return DEFAULT_STYLE["typography"]["family"]
    # ensure a sans-serif fallback
    if "," not in s:
        s += ", Arial, sans-serif"
    return s


def parse_style_spec(raw: Any) -> Dict[str, Any]:
    """Parse an arbitrary style.json into the canonical StyleSpec."""
    spec = copy.deepcopy(DEFAULT_STYLE)
    found_keys: List[str] = []
    all_colors: List[str] = []
    palette_lists: List[List[str]] = []

    def walk(node: Any, path: str = "") -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                p = path + "/" + str(k)
                ck = _clean_key(k)
                target = KEY_ALIASES.get(ck)
                # prefer direct scalar/color values over container objects
                if target and not isinstance(v, (dict, list)):
                    grp, slot = target
                    val_str = str(v).strip()
                    col = normalize_color(val_str)
                    if col and col != "none":
                        spec[grp][slot] = col
                        found_keys.append(p)
                    elif grp == "typography" and slot == "family":
                        spec[grp][slot] = _font_family(v)
                        found_keys.append(p)
                    elif grp == "typography" and slot.endswith("_weight"):
                        spec[grp][slot] = val_str
                        found_keys.append(p)
                    elif grp == "line" and slot == "dash":
                        spec[grp][slot] = val_str
                        found_keys.append(p)
                    elif isinstance(v, (int, float)):
                        spec[grp][slot] = _as_float(v, spec[grp][slot])
                        found_keys.append(p)
                    elif re.search(r"\d", val_str):
                        spec[grp][slot] = _as_float(val_str, spec[grp][slot])
                        found_keys.append(p)
                # generic color harvesting (color lists, nested palettes)
                if isinstance(v, str):
                    c = normalize_color(v)
                    if c and c != "none":
                        all_colors.append(c)
                if isinstance(v, (dict, list)):
                    if re.search(r"color|palette|stage|series|色", ck, re.I):
                        cols = [normalize_color(x) for x in re.findall(
                            r"#[0-9a-fA-F]{3,8}|rgba?\([^)]*\)",
                            json.dumps(v, ensure_ascii=False))]
                        cols = [c for c in cols if c and c != "none"]
                        if cols:
                            palette_lists.append(cols)
                    walk(v, p)
        elif isinstance(node, list):
            for i, v in enumerate(node):
                walk(v, path + f"[{i}]")
        elif isinstance(node, str):
            c = normalize_color(node)
            if c and c != "none":
                all_colors.append(c)

    walk(raw)

    # Explicit semantic keys win; color lists fill remaining data slots in order.
    ordered_unique = list(OrderedDict.fromkeys(all_colors))
    explicit_lower = " ".join(found_keys).lower()
    for cols in palette_lists:
        for slot, col in zip(["primary", "secondary", "accent", "danger", "success", "icon"],
                             OrderedDict.fromkeys(cols)):
            if slot not in explicit_lower:
                spec["palette"][slot] = col
    semantic_order = ["primary", "secondary", "accent", "danger", "success", "icon",
                      "surface", "border", "grid", "muted", "text", "background"]
    if len(found_keys) < 3 and ordered_unique:
        for slot, col in zip(semantic_order, ordered_unique):
            if slot not in explicit_lower:
                spec["palette"][slot] = col

    # Derive icon colors / line widths / radii from explicit spec when present
    if spec["palette"].get("icon") == DEFAULT_STYLE["palette"]["icon"] and found_keys:
        spec["palette"]["icon"] = spec["palette"]["primary"]
    spec["icon"]["stroke"] = spec["palette"]["icon"]
    spec["icon"]["fill"] = spec["palette"]["surface"]

    # font sizes: keep hierarchical ordering even if only one size is supplied
    t = spec["typography"]
    body = t["body_size"]
    if not any("titlesize" in k.lower() or "headingsize" in k.lower() for k in found_keys):
        t["title_size"] = round(max(body * 1.35, body + 4), 1)
    if not any("smallsize" in k.lower() or "captionsize" in k.lower() for k in found_keys):
        t["small_size"] = round(max(body * 0.78, 8.0), 1)
    if t["title_size"] < body:
        t["title_size"], t["body_size"] = body, t["title_size"]
    if t["small_size"] > body:
        t["small_size"], t["body_size"] = body, t["small_size"]

    spec["icon"]["stroke_width"] = round(spec["line"]["width"] * 0.75, 2)
    spec["_meta"] = {
        "matched_keys": found_keys,
        "harvested_colors": ordered_unique,
        "fallback_used": len(found_keys) == 0,
    }
    return spec


# ---------------------------------------------------------------------------
# SVG structural helpers
# ---------------------------------------------------------------------------

SHAPE_TAGS = {"rect", "circle", "ellipse", "line", "polyline", "polygon", "path"}
TEXT_TAGS = {"text", "tspan", "textpath"}
CONTAINER_TAGS = {"g", "svg", "symbol", "a", "defs", "switch"}
SKIP_TAGS = {"defs", "clippath", "mask", "metadata", "title", "desc", "style", "script"}

ROLE_HINTS: Dict[str, List[str]] = {
    "background": ["background", "backdrop", "canvas", "bg", "页面", "背景"],
    "surface": ["card", "panel", "surface", "box", "container", "module", "stage", "卡片", "面板"],
    "grid": ["grid", "axis", "tick", "rule", "divider", "baseline", "网格", "坐标轴"],
    "title": ["title", "heading", "header", "caption", "标题"],
    "text": ["label", "text", "note", "annotation", "legend", "tag", "文本", "标签", "图例"],
    "icon": ["icon", "asset", "symbol", "glyph", "sample_tube", "incubator",
             "plate_reader", "试管", "培养箱", "酶标仪", "图标", "素材"],
    "accent": ["accent", "highlight", "emphasis", "active", "warning", "danger",
               "success", "强调", "高亮", "警示"],
    "data": ["data", "curve", "plot", "series", "bar", "line", "scatter", "point",
             "flow", "arrow", "connector", "edge", "node", "数据", "曲线"],
}


def hint_tokens(elem: ET.Element) -> str:
    parts = []
    for k in ("id", "class", "data-role", "role", "aria-label", "label",
              "inkscape:label", "sodipodi:role", "data-asset", "data-object"):
        parts.append(attr(elem, k))
    return " ".join(parts).lower()


def match_hint(tokens: str) -> Optional[str]:
    for role, hints in ROLE_HINTS.items():
        for h in hints:
            if re.search(r"(?<![a-z])" + re.escape(h) + r"(?![a-z])", tokens):
                return role
    return None


def parse_viewbox(elem: ET.Element, root: ET.Element) -> Tuple[float, float, float, float]:
    vb = attr(elem, "viewBox") or attr(root, "viewBox")
    if vb:
        nums = [float(x) for x in re.findall(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", vb)]
        if len(nums) >= 4:
            return nums[0], nums[1], nums[2], nums[3]
    try:
        return (0.0, 0.0, _as_float(attr(root, "width"), 800.0),
                _as_float(attr(root, "height"), 600.0))
    except Exception:
        return (0.0, 0.0, 800.0, 600.0)


def estimate_bbox(elem: ET.Element) -> Optional[Tuple[float, float, float, float]]:
    """Conservative geometric bbox estimate from primitive attributes."""
    name = localname(elem.tag)
    try:
        x = _as_float(attr(elem, "x"), 0.0)
        y = _as_float(attr(elem, "y"), 0.0)
        w = _as_float(attr(elem, "width"), 0.0)
        h = _as_float(attr(elem, "height"), 0.0)
        if name == "rect" and w > 0 and h > 0:
            return x, y, w, h
        if name == "circle":
            cx, cy, r = _as_float(attr(elem, "cx")), _as_float(attr(elem, "cy")), _as_float(attr(elem, "r"))
            if r > 0:
                return cx - r, cy - r, 2 * r, 2 * r
        if name == "ellipse":
            cx, cy = _as_float(attr(elem, "cx")), _as_float(attr(elem, "cy"))
            rx, ry = _as_float(attr(elem, "rx")), _as_float(attr(elem, "ry"))
            if rx > 0 and ry > 0:
                return cx - rx, cy - ry, 2 * rx, 2 * ry
        if name == "line":
            x1, y1 = _as_float(attr(elem, "x1")), _as_float(attr(elem, "y1"))
            x2, y2 = _as_float(attr(elem, "x2")), _as_float(attr(elem, "y2"))
            return min(x1, x2), min(y1, y2), abs(x2 - x1), abs(y2 - y1)
        for tag in ("polyline", "polygon"):
            if name == tag:
                nums = [float(n) for n in re.findall(r"[-+]?\d*\.?\d+", attr(elem, "points"))]
                xs, ys = nums[0::2], nums[1::2]
                if xs and ys:
                    return min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)
        if name in ("path", "text"):
            d = attr(elem, "d") if name == "path" else ""
            raw = d if d else (elem.text or "")
            nums = [float(n) for n in re.findall(r"[-+]?\d*\.?\d+", raw)]
            if len(nums) >= 4:
                # path numbers alternate x,y in most absolute commands; approximate
                xs, ys = nums[0::2], nums[1::2]
                return min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)
        # group: union of child bboxes
        if name in ("g", "a", "symbol"):
            boxes = [estimate_bbox(c) for c in elem]
            boxes = [b for b in boxes if b]
            if boxes:
                x0 = min(b[0] for b in boxes)
                y0 = min(b[1] for b in boxes)
                x1 = max(b[0] + b[2] for b in boxes)
                y1 = max(b[1] + b[3] for b in boxes)
                return x0, y0, x1 - x0, y1 - y0
    except Exception:
        pass
    return None


def collect_texts(root: ET.Element) -> List[str]:
    out: List[str] = []
    for elem in root.iter():
        if localname(elem.tag) in TEXT_TAGS:
            s = "".join(elem.itertext()).strip()
            if s:
                out.append(s)
    return out


def collect_colors(root: ET.Element) -> Counter:
    c: Counter = Counter()
    color_attrs = ("fill", "stroke", "stop-color", "color", "flood-color")
    for elem in root.iter():
        for name in color_attrs:
            val = normalize_color(get_prop(elem, name))
            if val and val != "none":
                c[val] += 1
        style = style_attr(elem)
        if style:
            for m in re.finditer(r"(?:^|;)\s*([a-z-]+)\s*:\s*([^;]+)", style, re.I):
                if "color" in m.group(1).lower() or "fill" in m.group(1).lower() \
                        or "stroke" in m.group(1).lower():
                    val = normalize_color(m.group(2).strip())
                    if val and val != "none":
                        c[val] += 1
    return c


def parse_number(val: str, default: float) -> float:
    return _as_float(val, default)


def fmt_num(v: float) -> str:
    return ("%.2f" % v).rstrip("0").rstrip(".") if abs(v) >= 0.01 else "0"


# ---------------------------------------------------------------------------
# Palette mapping across a whole series
# ---------------------------------------------------------------------------

class StyleEngine:
    """Applies a shared StyleSpec and a stable cross-series color/font mapping."""

    def __init__(self, spec: Dict[str, Any]):
        self.spec = spec
        p = spec["palette"]
        self.semantic_colors = {
            "background": p["background"],
            "surface": p["surface"],
            "border": p["border"],
            "text": p["text"],
            "muted": p["muted"],
            "grid": p["grid"],
            "primary": p["primary"],
            "secondary": p["secondary"],
            "accent": p["accent"],
            "danger": p["danger"],
            "success": p["success"],
            "icon": p["icon"],
        }
        self.data_slots = [p["primary"], p["secondary"], p["accent"],
                           p["success"], p["danger"], p["muted"]]
        # stable old-color -> canonical-color map, built once for the whole series
        self.color_map: Dict[str, str] = {}
        self.font_map: Dict[str, str] = {}
        self.size_map: Dict[str, str] = {}
        self.width_map: Dict[str, str] = {}

    def calibrate(self, roots: Iterable[ET.Element]) -> None:
        """Build deterministic color/size/width maps from all figures in the series."""
        counts: Counter = Counter()
        sizes: Counter = Counter()
        widths: Counter = Counter()
        fonts: Counter = Counter()
        for root in roots:
            counts.update(collect_colors(root))
            for elem in root.iter():
                if localname(elem.tag) in SKIP_TAGS:
                    continue
                fs = attr(elem, "font-size")
                if fs:
                    sizes[fs] += 1
                fw = attr(elem, "stroke-width")
                if fw:
                    widths[fw] += 1
                ff = attr(elem, "font-family")
                if ff:
                    fonts[ff] += 1

        # Assign canonical colors by descending frequency, preserving distinct hues.
        by_freq = [c for c, _ in counts.most_common()]
        # Background (very light) -> background; light -> surface/grid; dark -> text
        # chromatic -> data slots in order of frequency
        used_slots: List[str] = []
        for old in by_freq:
            lum = luminance(old)
            r, g, b = hex_to_rgb(old)
            chroma = max(r, g, b) - min(r, g, b)
            if lum > 0.94 and chroma < 25:
                new = self.semantic_colors["background"]
            elif lum > 0.80 and chroma < 40:
                new = self.semantic_colors["surface"]
            elif lum < 0.25 and chroma < 40:
                new = self.semantic_colors["text"]
            elif chroma < 30:
                new = self.semantic_colors["muted"]
            else:
                # pick the least-used data slot, preferring hue similarity
                candidates = [s for s in self.data_slots if s not in used_slots]
                if not candidates:
                    candidates = self.data_slots
                new = self._closest_hue(old, candidates)
            self.color_map[old] = new
            if new in self.data_slots and new not in used_slots:
                used_slots.append(new)

        self._calibrate_sizes(sizes)
        self._calibrate_widths(widths)
        self.font_map = {f: self.spec["typography"]["family"] for f in fonts}

    def _closest_hue(self, color: str, candidates: List[str]) -> str:
        h1, s1, l1 = colorsys.rgb_to_hls(*(v / 255.0 for v in hex_to_rgb(color)))
        best, best_score = candidates[0], 1e9
        for c in candidates:
            h2, s2, l2 = colorsys.rgb_to_hls(*(v / 255.0 for v in hex_to_rgb(c)))
            dh = min(abs(h1 - h2), 1 - abs(h1 - h2))
            score = dh * 2.0 + abs(l1 - l2) * 0.5 + abs(s1 - s2) * 0.3
            if score < best_score:
                best, best_score = c, score
        return best

    def _calibrate_sizes(self, sizes: Counter) -> None:
        t = self.spec["typography"]
        vals = sorted((_as_float(k, t["body_size"]), k) for k in sizes)
        if not vals:
            return
        n = len(vals)
        for i, (_, raw) in enumerate(vals):
            frac = i / max(1, n - 1)
            if frac < 0.34:
                target = t["small_size"]
            elif frac < 0.72:
                target = t["body_size"]
            else:
                target = t["title_size"]
            self.size_map[raw] = fmt_num(target)

    def _calibrate_widths(self, widths: Counter) -> None:
        line = self.spec["line"]
        vals = sorted((_as_float(k, line["width"]), k) for k in widths)
        if not vals:
            return
        med = vals[len(vals) // 2][0]
        for _, raw in vals:
            self.width_map[raw] = fmt_num(line["width"] if _as_float(raw, med) >= med
                                          else line["thin_width"])

    def map_color(self, old: Optional[str], role: Optional[str] = None) -> Optional[str]:
        if old is None:
            return None
        if old == "none":
            return "none"
        norm = normalize_color(old)
        if norm is None or norm == "none":
            return old
        if role and role in self.semantic_colors:
            # role overrides only for structural roles; data colors keep hue identity
            if role in ("background", "surface", "border", "text", "muted", "grid", "icon"):
                return self.semantic_colors[role]
            if role == "title":
                return self.semantic_colors["text"]
        return self.color_map.get(norm, self.semantic_colors["primary"])

    def classify(self, elem: ET.Element, root: ET.Element, inherited_role: str = "") -> str:
        name = localname(elem.tag)
        tokens = hint_tokens(elem)
        hint = match_hint(tokens)
        if hint:
            return hint
        if name in SKIP_TAGS:
            return "skip"
        if name in TEXT_TAGS:
            return "title" if "title" in tokens else "text"
        vb = parse_viewbox(root, root)
        box = estimate_bbox(elem)
        if name == "rect" and box:
            x, y, w, h = box
            if w >= vb[2] * 0.9 and h >= vb[3] * 0.9:
                return "background"
            if w >= vb[2] * 0.25 and h >= vb[3] * 0.15:
                return "surface"
        if name in ("marker", "arrow", "polygon") and ("arrow" in tokens or "marker" in tokens):
            return "accent"
        if inherited_role in ("icon", "surface", "background", "grid"):
            return inherited_role
        # Data-driven fallback: stroke-dominant -> data, filled small -> icon/accent
        stroke = normalize_color(get_prop(elem, "stroke"))
        fill = normalize_color(get_prop(elem, "fill"))
        if stroke and stroke != "none" and (not fill or fill == "none"):
            return "data"
        if box and box[2] < vb[2] * 0.16 and box[3] < vb[3] * 0.22:
            return "icon"
        return "data"

    def apply(self, root: ET.Element) -> Dict[str, Any]:
        """Normalize presentation attributes in place; returns change statistics."""
        spec = self.spec
        line = spec["line"]
        shape = spec["shape"]
        t = spec["typography"]
        stats = Counter()

        def visit(elem: ET.Element, inherited: str = "") -> None:
            name = localname(elem.tag)
            if name in SKIP_TAGS:
                return
            role = self.classify(elem, root, inherited)
            if role == "skip":
                return

            # --- colors (XML attributes and inline CSS) ---
            for cname in ("fill", "stroke", "stop-color", "color", "flood-color"):
                val = get_prop(elem, cname)
                if not val or val.startswith("url("):
                    continue
                norm = normalize_color(val)
                if norm is None:
                    continue
                mapped = self.map_color(norm, role if cname in ("fill", "stroke") else None)
                if mapped is not None and mapped != norm:
                    set_prop(elem, cname, mapped)
                    stats["colors"] += 1

            # background role must be a solid background fill with no stroke
            if role == "background" and name in SHAPE_TAGS:
                set_prop(elem, "fill", self.semantic_colors["background"])
                set_prop(elem, "stroke", "none")
            elif role == "surface" and name in SHAPE_TAGS:
                if get_prop(elem, "fill") in ("", "none"):
                    set_prop(elem, "fill", self.semantic_colors["surface"])
                if not get_prop(elem, "stroke"):
                    set_prop(elem, "stroke", self.semantic_colors["border"])
            elif role == "icon" and name in SHAPE_TAGS:
                # unify icon stroke color and thickness
                if get_prop(elem, "stroke") and get_prop(elem, "stroke") != "none":
                    set_prop(elem, "stroke", spec["icon"]["stroke"])
                    set_prop(elem, "stroke-width", fmt_num(spec["icon"]["stroke_width"]))
                fval = get_prop(elem, "fill")
                if fval and fval != "none" and (normalize_color(fval) or "#000000") != "none" \
                        and luminance(fval) > 0.8:
                    set_prop(elem, "fill", spec["icon"]["fill"])

            # --- stroke width / caps / joins ---
            if name in SHAPE_TAGS and get_prop(elem, "stroke") not in ("", "none"):
                sw = get_prop(elem, "stroke-width")
                if sw and sw in self.width_map:
                    set_prop(elem, "stroke-width", self.width_map[sw])
                elif not sw:
                    set_prop(elem, "stroke-width", fmt_num(line["thin_width"]))
                if get_prop(elem, "stroke-linecap"):
                    set_prop(elem, "stroke-linecap", line["cap"])
                if get_prop(elem, "stroke-linejoin"):
                    set_prop(elem, "stroke-linejoin", line["join"])

            # --- typography ---
            if name in TEXT_TAGS or get_prop(elem, "font-family") or get_prop(elem, "font-size"):
                if name in TEXT_TAGS or get_prop(elem, "font-family"):
                    set_prop(elem, "font-family", t["family"])
                    stats["fonts"] += 1
                fs = get_prop(elem, "font-size")
                if fs:
                    if fs in self.size_map:
                        set_prop(elem, "font-size", self.size_map[fs])
                    else:
                        v = _as_float(fs, t["body_size"])
                        set_prop(elem, "font-size", fmt_num(self._nearest_size(v)))
                    stats["sizes"] += 1
                set_prop(elem, "fill", self.semantic_colors["text"])
                if name == "text" or role == "title":
                    set_prop(elem, "font-weight", t["title_weight"] if role == "title"
                             else t["body_weight"])

            # --- corner radius (only normalize explicit rounded cards) ---
            if name == "rect" and role == "surface" and attr(elem, "rx"):
                set_attr(elem, "rx", fmt_num(shape["radius"]))
                if attr(elem, "ry"):
                    set_attr(elem, "ry", fmt_num(shape["radius"]))

            for child in elem:
                visit(child, role)

        for child in root:
            visit(child)
        return dict(stats)

    def _nearest_size(self, v: float) -> float:
        t = self.spec["typography"]
        opts = [t["small_size"], t["body_size"], t["title_size"]]
        return min(opts, key=lambda o: abs(o - v))


# ---------------------------------------------------------------------------
# Reusable asset (<symbol>/<use>) helpers
# ---------------------------------------------------------------------------

def load_svg(path: str) -> ET.Element:
    tree = ET.parse(path)
    return tree.getroot()


def svg_to_symbol(asset_root: ET.Element, symbol_id: str, engine: StyleEngine) -> ET.Element:
    """Convert an asset SVG into a style-normalized <symbol> preserving its geometry."""
    vb = parse_viewbox(asset_root, asset_root)
    sym = ET.Element(f"{{{SVG_NS}}}symbol", {
        "id": symbol_id,
        "viewBox": " ".join(fmt_num(x) for x in vb),
    })
    for child in list(asset_root):
        if localname(child.tag) in SKIP_TAGS:
            continue
        cp = copy.deepcopy(child)
        sym.append(cp)
    # Normalize colors/stroke inside the symbol with the shared engine
    engine.apply(sym)
    return sym


def ensure_defs(root: ET.Element) -> ET.Element:
    for child in root:
        if localname(child.tag) == "defs":
            return child
    defs = ET.Element(f"{{{SVG_NS}}}defs")
    root.insert(0, defs)
    return defs


def add_use(root: ET.Element, symbol_id: str, box: Tuple[float, float, float, float],
            pad: float = 0.08) -> ET.Element:
    x, y, w, h = box
    size = max(w, h, 1.0) * (1.0 + pad)
    cx, cy = x + w / 2.0, y + h / 2.0
    use = ET.Element(f"{{{SVG_NS}}}use", {
        "href": "#" + symbol_id,
        f"{{{XLINK_NS}}}href": "#" + symbol_id,
        "x": fmt_num(cx - size / 2.0),
        "y": fmt_num(cy - size / 2.0),
        "width": fmt_num(size),
        "height": fmt_num(size),
        "data-unified-asset": symbol_id,
    })
    root.append(use)
    return use


def find_target_elements(root: ET.Element, target: str) -> List[ET.Element]:
    """Find SVG elements matching an asset target descriptor by id/class/text."""
    t = str(target).strip()
    if not t:
        return []
    exact: List[ET.Element] = []
    partial: List[ET.Element] = []
    needle = t.lower()
    base = needle.rsplit(".", 1)[-1]
    for elem in root.iter():
        if localname(elem.tag) in SKIP_TAGS:
            continue
        tokens = hint_tokens(elem)
        txt = "".join(elem.itertext()).strip().lower()
        ident = attr(elem, "id").lower()
        if ident == needle or ident == base or txt == t.lower():
            exact.append(elem)
        elif needle in tokens or base in tokens or needle in txt:
            partial.append(elem)
    # prefer leaf-ish / most specific elements
    return exact if exact else partial


def serialize_svg(root: ET.Element) -> str:
    ET.register_namespace("", SVG_NS)
    ET.register_namespace("xlink", XLINK_NS)
    body = ET.tostring(root, encoding="unicode")
    if not body.lstrip().startswith("<?xml"):
        return '<?xml version="1.0" encoding="UTF-8"?>\n' + body + "\n"
    return body + "\n"
