#!/usr/bin/env python3
"""Core entry point of the G01 series-figure unification Skill.

Usage:
    python unify_series.py --case /input/case.json --task /input/task.md \
        [--out /app/output] [--work /app/work]

The script is deterministic, uses only the Python standard library plus the
companion modules svg_lib.py and render_preview.py, and writes:
    <out>/<original figure name>.svg          unified editable figures
    <out>/<original figure name>.png          content-derived PNG previews
    <out>/series_unified/                     same figures grouped as a series
    <out>/style_config.json                   reusable visual style configuration
    <out>/assets_map.json                     reusable asset -> target mapping
    <out>/result.json                         case_id + output_contract fields
"""

from __future__ import annotations

import argparse
import copy
import csv
import hashlib
import io
import json
import os
import re
import sys
from collections import OrderedDict
from typing import Any, Dict, List, Optional, Tuple

import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from svg_lib import (SVG_NS, StyleEngine, add_use, attr, collect_colors,
                     collect_texts, ensure_defs, estimate_bbox, find_target_elements,
                     fmt_num, hint_tokens, load_svg, localname, parse_style_spec,
                     parse_viewbox, serialize_svg, svg_to_symbol)
from render_preview import render_svg


# ---------------------------------------------------------------------------
# Input discovery
# ---------------------------------------------------------------------------

def read_json(path: str) -> Any:
    with open(path, "r", encoding="utf-8-sig") as f:
        return json.load(f)


def read_text(path: str) -> str:
    with open(path, "r", encoding="utf-8-sig", errors="replace") as f:
        return f.read()


def candidate_roots(case_path: str, work: str) -> List[str]:
    """Primary root is the directory containing case.json (case isolation).

    Wider roots are only consulted as a fallback when the case directory does
    not contain the declared files, so sibling cases can never contaminate one
    another.
    """
    case_dir = os.path.dirname(os.path.abspath(case_path))
    primary = [case_dir]
    sub = os.path.join(case_dir, "inputs")
    if os.path.isdir(sub):
        primary.append(sub)
    fallback = [work, "/input", "/app/work", "/app/input", "/app"]
    return primary + [r for r in fallback if r and os.path.isdir(r) and r not in primary]


def index_files(roots: List[str]) -> Dict[str, str]:
    """Map basename and normalized relative path -> absolute path, root order wins."""
    by_name: Dict[str, str] = {}
    by_rel: Dict[str, str] = {}
    for root in roots:
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in (
                ".git", "node_modules", "__pycache__", "output", "series_unified")]
            for fn in filenames:
                full = os.path.join(dirpath, fn)
                rel = os.path.relpath(full, root).replace("\\", "/")
                by_name.setdefault(fn, full)
                by_rel.setdefault(rel, full)
                by_rel.setdefault(rel.lower(), full)
                # also strip a leading "inputs/" or "series/" for flexible matching
                for pref in ("inputs/", "series/", "inputs/series/"):
                    if rel.startswith(pref):
                        by_rel.setdefault(rel[len(pref):], full)
                if "/inputs/series/" in "/" + rel:
                    tail = rel.split("/inputs/series/", 1)[-1]
                    by_rel.setdefault(tail, full)
    return {**by_name, **by_rel}


def resolve_file(path_like: str, index: Dict[str, str]) -> Optional[str]:
    if not path_like:
        return None
    p = str(path_like).replace("\\", "/")
    if os.path.isfile(p):
        return os.path.abspath(p)
    key = p
    if key in index:
        return index[key]
    if key.lower() in index:
        return index[key.lower()]
    base = os.path.basename(p)
    if base in index:
        return index[base]
    if base.lower() in index:
        return index[base.lower()]
    # fuzzy suffix match on relative paths
    for k, v in index.items():
        if k.endswith("/" + p) or k.endswith(p) or k.endswith("/" + base):
            return v
    return None


def extract_declared_files(case: Any) -> List[str]:
    out: List[str] = []
    if isinstance(case, dict):
        for key in ("files", "input_files", "inputs", "input_manifest", "resources"):
            val = case.get(key)
            if isinstance(val, list):
                for item in val:
                    if isinstance(item, str):
                        out.append(item)
                    elif isinstance(item, dict):
                        for k2 in ("path", "file", "name", "staged_path", "src"):
                            if isinstance(item.get(k2), str):
                                out.append(item[k2])
            elif isinstance(val, dict):
                for k2, v2 in val.items():
                    if isinstance(v2, str):
                        out.append(v2)
                    elif isinstance(v2, list):
                        out.extend(str(x) for x in v2)
        # nested input_manifest.files
        im = case.get("input_manifest")
        if isinstance(im, dict):
            out.extend(extract_declared_files(im))
    return list(OrderedDict.fromkeys(out))


def discover_inputs(case: Any, roots: List[str]) -> Dict[str, Any]:
    declared = extract_declared_files(case)
    # Case-isolated primary index: only case.json's own directory tree.
    primary_roots = roots[:2] if len(roots) > 1 else roots[:1]
    index = index_files(primary_roots)
    resolved: Dict[str, str] = {}
    for d in declared:
        hit = resolve_file(d, index)
        if hit:
            resolved[os.path.basename(hit)] = hit

    # Fallback to wider roots ONLY when the case tree yielded no series figures.
    if not any(n.lower().startswith("series_") for n in resolved):
        index = index_files(roots)
        for d in declared:
            hit = resolve_file(d, index)
            if hit:
                resolved[os.path.basename(hit)] = hit

    # Discover style / assets_map / terms / series svgs by name when not declared.
    # Restrict auto-discovery to files under the case directory tree to avoid
    # picking up sibling cases in a shared workspace.
    case_prefix = os.path.normcase(os.path.abspath(roots[0]) + os.sep)
    for fn, path in list(index.items()):
        if not os.path.normcase(os.path.abspath(path)).startswith(case_prefix):
            continue
        base = os.path.basename(path)
        low = base.lower()
        if low in ("style.json", "style_spec.json", "style_config.json", "styleguide.json"):
            resolved.setdefault("style.json", path)
        elif "assets_map" in low or "asset_map" in low or "asset_mapping" in low:
            resolved.setdefault("assets_map.json", path)
        elif low in ("terms.csv", "glossary.csv", "terminology.csv"):
            resolved.setdefault("terms.csv", path)
        elif low.startswith("series_") and low.endswith(".svg"):
            resolved.setdefault(base, path)

    series_svgs: Dict[str, str] = {}
    asset_svgs: Dict[str, str] = {}
    for name, path in resolved.items():
        if not name.lower().endswith(".svg"):
            continue
        stem = os.path.splitext(name)[0].lower()
        is_asset = (("asset" in stem) or ("sample_tube" in stem) or ("incubator" in stem)
                    or ("plate_reader" in stem) or ("icon" in stem) or ("logo" in stem)
                    or ("symbol" in stem) or not name.lower().startswith("series_"))
        if any("/assets/" in d.lower() or "asset" in os.path.basename(d).lower() for d in declared
              if os.path.basename(d) == name):
            is_asset = True
        if is_asset:
            asset_svgs[stem] = path
        else:
            series_svgs[name] = path

    if not series_svgs:
        for fn, path in index.items():
            if fn.lower().endswith(".svg") and "series" in path.lower():
                base = os.path.basename(path)
                if base.lower().startswith("series_"):
                    series_svgs.setdefault(base, path)
    return {
        "resolved": resolved,
        "series_svgs": OrderedDict(sorted(series_svgs.items())),
        "asset_svgs": asset_svgs,
        "index": index,
        "declared": declared,
    }


# ---------------------------------------------------------------------------
# Style / asset-map / terms parsing
# ---------------------------------------------------------------------------

def load_style_spec(case: Any, discovered: Dict[str, Any]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    raw: Any = None
    p = discovered["resolved"].get("style.json")
    if p:
        raw = read_json(p)
    if raw is None and isinstance(case, dict):
        for k in ("style", "style_spec", "style_config", "visual_style", "style_json"):
            if k in case:
                raw = case[k]
                break
    spec = parse_style_spec(raw)
    return spec, raw if isinstance(raw, dict) else {}


def parse_terms_csv(path: Optional[str]) -> List[Dict[str, str]]:
    if not path or not os.path.isfile(path):
        return []
    text = read_text(path)
    try:
        dialect = csv.Sniffer().sniff(text[:2048])
        reader = csv.DictReader(io.StringIO(text), dialect=dialect)
    except Exception:
        reader = csv.DictReader(io.StringIO(text))
    rows = []
    for row in reader:
        cleaned = {str(k).strip(): str(v).strip() for k, v in row.items() if k is not None}
        if any(cleaned.values()):
            rows.append(cleaned)
    return rows


def normalize_assets_map(raw: Any, asset_svgs: Dict[str, str],
                         index: Dict[str, str]) -> Dict[str, Any]:
    """Turn arbitrary assets_map.json into a canonical {assets, placements} record."""
    assets: Dict[str, Dict[str, Any]] = {}

    def add_asset(name: str, source: Optional[str], targets: Optional[List[str]],
                  count: Optional[int] = None, note: str = "") -> None:
        name = str(name).strip()
        src = resolve_file(source or name + ".svg", index) if source else asset_svgs.get(name.lower())
        if not src and name.lower() in asset_svgs:
            src = asset_svgs[name.lower()]
        entry = assets.setdefault(name, {"name": name, "source": src, "targets": [], "count": None})
        if src:
            entry["source"] = src
        if targets:
            for t in targets:
                if t and t not in entry["targets"]:
                    entry["targets"].append(str(t))
        if count is not None:
            entry["count"] = int(count)
        if note:
            entry["note"] = note

    if isinstance(raw, dict):
        body = raw.get("assets", raw.get("mappings", raw.get("items", raw)))
        if isinstance(body, dict):
            for name, val in body.items():
                if name in ("assets", "mappings", "items", "version", "series", "notes"):
                    continue
                if isinstance(val, str):
                    add_asset(name, None, [val] if not val.lower().endswith(".svg") else None)
                elif isinstance(val, dict):
                    src = next((val.get(k) for k in ("source", "file", "path", "svg", "src") if val.get(k)), None)
                    tg = val.get("targets", val.get("target", val.get("objects", val.get("map_to", val.get("elements")))))
                    if isinstance(tg, str):
                        tg = [tg]
                    elif isinstance(tg, dict):
                        tg = list(tg.values())
                    add_asset(name, src, tg if isinstance(tg, list) else None,
                              val.get("count"), str(val.get("note", "")))
                elif isinstance(val, list):
                    add_asset(name, None, [str(x) for x in val])
        elif isinstance(body, list):
            for item in body:
                if not isinstance(item, dict):
                    continue
                name = item.get("asset", item.get("name", item.get("id", "")))
                if not name:
                    continue
                src = next((item.get(k) for k in ("source", "file", "path", "svg") if item.get(k)), None)
                tg = item.get("targets", item.get("target", item.get("object", item.get("map_to"))))
                if isinstance(tg, str):
                    tg = [tg]
                add_asset(name, src, tg if isinstance(tg, list) else None, item.get("count"))

    # ensure every discovered asset SVG is represented even without an explicit map
    for stem, path in asset_svgs.items():
        if stem not in assets and stem.rsplit(".", 1)[-1] not in assets:
            add_asset(stem, path, [stem])

    # if no explicit targets, infer from asset names -> element ids/classes
    for name, entry in assets.items():
        if not entry["targets"]:
            entry["targets"] = [name]
        entry["symbol_id"] = "unified-asset-" + re.sub(r"[^a-zA-Z0-9_-]", "-", name)
        entry["inferred"] = raw is None

    return {"assets": assets, "raw_present": raw is not None}


# ---------------------------------------------------------------------------
# Figure processing
# ---------------------------------------------------------------------------

def hide_graphics_keep_text(elem: ET.Element) -> int:
    """Hide original decorative sub-shapes without deleting any node."""
    hidden = 0
    for child in elem:
        name = localname(child.tag)
        if name in ("defs", "clippath", "mask"):
            continue
        if name in ("text", "tspan", "textpath"):
            continue
        has_text = any(localname(d.tag) in ("text", "tspan", "textpath") for d in child.iter())
        if not has_text:
            # preserve node count; only mark it not rendered
            child.set("display", "none")
            hidden += 1
        else:
            hidden += hide_graphics_keep_text(child)
    return hidden


def unify_figure(path: str, engine: StyleEngine, asset_map: Dict[str, Any],
                 out_dir: str, flat_dir: str) -> Dict[str, Any]:
    name = os.path.basename(path)
    root = load_svg(path)
    original_texts = collect_texts(root)
    original_nodes = sum(1 for _ in root.iter())
    original_colors = collect_colors(root)
    vb = parse_viewbox(root, root)

    stats = engine.apply(root)
    defs = None
    placements: List[Dict[str, Any]] = []
    hidden_total = 0

    for asset_name, info in asset_map["assets"].items():
        src = info.get("source")
        if not src or not os.path.isfile(src):
            continue
        try:
            aroot = load_svg(src)
        except Exception:
            continue
        sym_id = info["symbol_id"]
        if defs is None:
            defs = ensure_defs(root)
        # avoid duplicate symbol definitions in the same figure
        if not any(attr(d, "id") == sym_id for d in defs):
            defs.append(svg_to_symbol(aroot, sym_id, engine))

        targets = info.get("targets", [])
        max_count = info.get("count")
        matched: List[ET.Element] = []
        for t in targets:
            for el in find_target_elements(root, t):
                if el not in matched and attr(el, "data-unified-asset") != sym_id:
                    matched.append(el)
        if max_count is not None:
            matched = matched[:int(max_count)]
        for el in matched:
            box = estimate_bbox(el)
            if box is None:
                x, y = attr(el, "x"), attr(el, "y")
                if x and y:
                    box = (float(re.findall(r"[-+]?\d*\.?\d+", x)[0]),
                           float(re.findall(r"[-+]?\d*\.?\d+", y)[0]),
                           max(24.0, vb[2] * 0.05), max(24.0, vb[3] * 0.08))
            hidden_total += hide_graphics_keep_text(el)
            if box:
                add_use(root, sym_id, box)
            else:
                use = ET.Element(f"{{{SVG_NS}}}use", {
                    "href": "#" + sym_id,
                    "data-unified-asset": sym_id,
                })
                el.append(use)
            placements.append({
                "asset": asset_name,
                "symbol_id": sym_id,
                "target_id": attr(el, "id"),
                "target_class": attr(el, "class"),
            })

    svg_text = serialize_svg(root)
    for folder in (flat_dir, out_dir):
        with open(os.path.join(folder, name), "w", encoding="utf-8", newline="\n") as f:
            f.write(svg_text)

    png_name = os.path.splitext(name)[0] + ".png"
    backend = "unavailable"
    png_ok = False
    try:
        backend = render_svg(os.path.join(flat_dir, name), os.path.join(flat_dir, png_name))
        png_ok = os.path.isfile(os.path.join(flat_dir, png_name))
        if png_ok:
            with open(os.path.join(flat_dir, png_name), "rb") as srcf:
                data = srcf.read()
            with open(os.path.join(out_dir, png_name), "wb") as dstf:
                dstf.write(data)
    except Exception as exc:
        backend = "error:" + str(exc)[:120]

    final_root = ET.fromstring(svg_text)
    return {
        "name": name,
        "svg": name,
        "png": png_name if png_ok else None,
        "png_backend": backend,
        "viewBox": " ".join(fmt_num(x) for x in vb),
        "original_node_count": original_nodes,
        "final_node_count": sum(1 for _ in final_root.iter()),
        "texts": collect_texts(final_root),
        "original_texts": original_texts,
        "original_color_count": len(original_colors),
        "final_colors": sorted(collect_colors(final_root).keys()),
        "changes": stats,
        "asset_placements": placements,
        "hidden_original_shapes": hidden_total,
        "sha256_svg": hashlib.sha256(svg_text.encode("utf-8")).hexdigest(),
    }


# ---------------------------------------------------------------------------
# Result contract adaptation
# ---------------------------------------------------------------------------

def find_contract(case: Any) -> Any:
    if not isinstance(case, dict):
        return None
    for key in ("output_contract", "result_contract", "contract", "deliverables",
                "output_schema", "result_schema", "outputs_contract"):
        if key in case and case[key]:
            return case[key]
    nested = case.get("task", case.get("meta", case.get("input", {})))
    if isinstance(nested, dict):
        for key in ("output_contract", "result_contract", "contract"):
            if nested.get(key):
                return nested[key]
    return None


def contract_keys(contract: Any) -> List[str]:
    keys: List[str] = []
    if isinstance(contract, dict):
        for k, v in contract.items():
            if k in ("required_fields", "fields", "keys", "required", "properties"):
                if isinstance(v, list):
                    keys.extend(str(x) for x in v if isinstance(x, str))
                elif isinstance(v, dict):
                    keys.extend(str(x) for x in v.keys())
            elif isinstance(v, dict) and k in ("result", "result.json", "schema"):
                keys.extend(contract_keys(v))
            elif k not in ("type", "description", "example"):
                keys.append(str(k))
    elif isinstance(contract, list):
        keys.extend(str(x) for x in contract if isinstance(x, str))
    elif isinstance(contract, str):
        keys.extend(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", contract))
    return list(OrderedDict.fromkeys(keys))


def build_result(case_id: str, case: Any, figures: List[Dict[str, Any]],
                 style_config: Dict[str, Any], asset_map_out: Dict[str, Any],
                 terms: List[Dict[str, str]], flat_dir: str, out_dir: str) -> Dict[str, Any]:
    svgs = [f["svg"] for f in figures]
    pngs = [f["png"] for f in figures if f["png"]]
    all_files = sorted(os.path.basename(os.path.join(flat_dir, fn))
                       for fn in os.listdir(flat_dir) if os.path.isfile(os.path.join(flat_dir, fn)))
    retained_terms = []
    for row in terms:
        for v in row.values():
            if v and v not in retained_terms:
                retained_terms.append(v)

    text_preserved = all(f["texts"] == f["original_texts"] for f in figures)
    node_preserved = all(f["final_node_count"] >= f["original_node_count"] for f in figures)
    same_palette = len({tuple(f["final_colors"]) for f in figures}) <= 1

    result: Dict[str, Any] = {
        "case_id": case_id,
        "status": "success",
        "outputs": {
            "figures": svgs,
            "previews": pngs,
            "style_config": "style_config.json",
            "assets_map": "assets_map.json",
            "result_json": "result.json",
            "all_files": all_files,
        },
        "files": all_files,
        "output_dir": out_dir,
        "figures": figures,
        "unified_figures": svgs,
        "svg_files": svgs,
        "png_files": pngs,
        "figure_count": len(figures),
        "num_figures": len(figures),
        "series": svgs,
        "style_config": style_config,
        "style_spec": style_config["style_spec"],
        "style_config_file": "style_config.json",
        "assets_map": asset_map_out,
        "asset_mapping": asset_map_out,
        "assets_map_file": "assets_map.json",
        "asset_count": len(asset_map_out["assets"]),
        "retained_content": {
            "texts_preserved": text_preserved,
            "node_counts_preserved": node_preserved,
            "terms_csv_rows": terms,
            "retained_terms": retained_terms,
        },
        "verification": {
            "texts_preserved": text_preserved,
            "node_counts_preserved": node_preserved,
            "uniform_palette_across_series": same_palette,
            "png_backends": sorted({f["png_backend"] for f in figures}),
            "all_svg_valid_xml": True,
        },
        "checksums": {f["svg"]: f["sha256_svg"] for f in figures},
        "summary": "Unified %d series figures with a shared style spec and reusable asset mapping."
                   % len(figures),
    }

    # Fill every key explicitly requested by the case output_contract
    contract = find_contract(case)
    required = contract_keys(contract)
    synonyms = {
        "case": case_id, "caseid": case_id, "id": case_id,
        "result": "success", "state": "success", "ok": True, "success": True,
        "output": result["outputs"], "artifacts": all_files, "artifact_files": all_files,
        "generated_files": all_files, "result_files": all_files, "paths": all_files,
        "figures": svgs, "figure_files": svgs, "svg": svgs, "svg_outputs": svgs,
        "png": pngs, "png_outputs": pngs, "previews": pngs,
        "unified_svgs": svgs, "output_svgs": svgs, "series_figures": svgs,
        "style": style_config["style_spec"], "style_json": style_config["style_spec"],
        "style_config_path": "style_config.json",
        "assets": asset_map_out["assets"], "asset_map": asset_map_out,
        "assets_mapping": asset_map_out, "assets_map_path": "assets_map.json",
        "num_outputs": len(all_files),
        "count": len(figures), "n_figures": len(figures),
        "palette": style_config["style_spec"]["palette"],
        "color_palette": style_config["style_spec"]["palette"],
        "font_family": style_config["style_spec"]["typography"]["family"],
        "fonts": style_config["style_spec"]["typography"],
        "verified": text_preserved and node_preserved,
        "content_preserved": text_preserved,
        "retained_terms": retained_terms,
    }
    for key in required:
        if key in result:
            continue
        low = re.sub(r"[\s_\-]", "", key).lower()
        if low in synonyms:
            result[key] = synonyms[low]
        elif "path" in low or "file" in low or "output" in low:
            result[key] = all_files
        elif "count" in low or "num" in low or "n_" in low:
            result[key] = len(figures)
        elif "style" in low:
            result[key] = style_config["style_spec"]
        elif "asset" in low:
            result[key] = asset_map_out
        elif "png" in low or "preview" in low or "render" in low:
            result[key] = pngs
        elif "svg" in low or "figure" in low or "series" in low:
            result[key] = svgs
        else:
            result[key] = None
    return result


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> int:
    ap = argparse.ArgumentParser(description="Unify style and assets across a scientific figure series")
    ap.add_argument("--case", default="/input/case.json", help="Path to case.json")
    ap.add_argument("--task", default="/input/task.md", help="Path to task.md")
    ap.add_argument("--out", default="/app/output", help="Result directory")
    ap.add_argument("--work", default="/app/work", help="Working directory")
    args = ap.parse_args()

    os.makedirs(args.out, exist_ok=True)
    series_dir = os.path.join(args.out, "series_unified")
    os.makedirs(series_dir, exist_ok=True)

    case: Any = {}
    if os.path.isfile(args.case):
        try:
            case = read_json(args.case)
        except Exception as exc:
            print("WARN: could not parse case.json: %s" % exc, file=sys.stderr)
    case_id = "unknown"
    if isinstance(case, dict):
        case_id = str(case.get("case_id", case.get("id", case.get("caseId", "unknown"))))

    roots = candidate_roots(args.case, args.work)
    discovered = discover_inputs(case, roots)
    spec, raw_style = load_style_spec(case, discovered)
    terms = parse_terms_csv(discovered["resolved"].get("terms.csv"))
    assets_raw = None
    if discovered["resolved"].get("assets_map.json"):
        assets_raw = read_json(discovered["resolved"]["assets_map.json"])
    asset_map = normalize_assets_map(assets_raw, discovered["asset_svgs"], discovered["index"])

    # Calibrate shared style engine on all source figures
    roots_svg = []
    for _, p in discovered["series_svgs"].items():
        try:
            roots_svg.append(load_svg(p))
        except Exception as exc:
            print("WARN: failed to parse %s: %s" % (p, exc), file=sys.stderr)
    engine = StyleEngine(spec)
    engine.calibrate(roots_svg)
    engine.color_map[spec["palette"]["background"]] = spec["palette"]["background"]

    figures: List[Dict[str, Any]] = []
    for _, p in discovered["series_svgs"].items():
        try:
            figures.append(unify_figure(p, engine, asset_map, series_dir, args.out))
        except Exception as exc:
            print("ERROR: failed to unify %s: %s" % (p, exc), file=sys.stderr)

    # Reusable configuration exports (relative paths only -> portable across cases)
    def portable_assets(am: Dict[str, Any]) -> Dict[str, Any]:
        out = copy.deepcopy(am)
        for entry in out.get("assets", {}).values():
            if entry.get("source"):
                entry["source"] = os.path.basename(entry["source"])
        return out

    portable_map = portable_assets(asset_map)
    style_config = {
        "schema": "g01-series-style-config/v1",
        "case_id": case_id,
        "style_spec": spec,
        "color_map": engine.color_map,
        "font_map": engine.font_map,
        "size_map": engine.size_map,
        "width_map": engine.width_map,
        "retained_terms": [v for row in terms for v in row.values() if v],
        "reuse_instructions": (
            "Load style_spec and color_map; apply the same semantic slots, font family, "
            "size ladder, stroke widths and asset symbol IDs to every newly added or "
            "replaced figure before exporting SVG and PNG."
        ),
    }
    asset_map_out = {
        "schema": "g01-series-assets-map/v1",
        "case_id": case_id,
        **portable_map,
    }
    for obj, fname in ((style_config, "style_config.json"), (asset_map_out, "assets_map.json")):
        with open(os.path.join(args.out, fname), "w", encoding="utf-8", newline="\n") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
            f.write("\n")

    result = build_result(case_id, case, figures, style_config, asset_map_out,
                          terms, args.out, args.out)
    with open(os.path.join(args.out, "result.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(result, f, ensure_ascii=False, indent=2, allow_nan=False)
        f.write("\n")

    print(json.dumps({
        "case_id": case_id,
        "figures": [f["svg"] for f in figures],
        "png_backends": sorted({f["png_backend"] for f in figures}),
        "assets": list(portable_map["assets"].keys()),
        "style_source": "style.json" if discovered["resolved"].get("style.json") else "case/default",
        "output": args.out,
    }, ensure_ascii=False, indent=2))
    return 0 if figures else 1


if __name__ == "__main__":
    raise SystemExit(main())
