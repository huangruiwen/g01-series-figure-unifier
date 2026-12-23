#!/usr/bin/env python3
"""Self-check for unified series outputs.

Usage:
    python verify_outputs.py --case /input/case.json --out /app/output [--work /app/work]

Checks:
  1. every unified SVG is valid XML and keeps the original viewBox
  2. scientific text strings are identical to the inputs (no tampering)
  3. element counts never shrink (structure-preserving rule)
  4. font families and canonical palette are identical across the series
  5. each <use> references a defined <symbol>
  6. result.json has case_id and all output_contract required keys
"""

from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from svg_lib import attr, collect_colors, collect_texts, localname, parse_viewbox
from unify_series import (build_result, contract_keys, discover_inputs, find_contract,
                          read_json)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", default="/input/case.json")
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--work", default="/app/work")
    args = ap.parse_args()

    case: Any = {}
    if os.path.isfile(args.case):
        case = read_json(args.case)
    case_id = case.get("case_id", case.get("id", "unknown")) if isinstance(case, dict) else "unknown"
    disc = discover_inputs(case, [os.path.dirname(os.path.abspath(args.case)), args.work,
                                  "/input", "/app/work", os.getcwd(), "/app"])
    result_path = os.path.join(args.out, "result.json")
    result = read_json(result_path) if os.path.isfile(result_path) else {}
    checks = []
    ok = True

    def record(name: str, passed: bool, detail: str = "") -> None:
        nonlocal ok
        checks.append({"check": name, "pass": bool(passed), "detail": detail})
        if not passed:
            ok = False

    record("result.json exists", os.path.isfile(result_path))
    record("case_id matches", str(result.get("case_id")) == str(case_id),
           "result=%r input=%r" % (result.get("case_id"), case_id))

    required = contract_keys(find_contract(case))
    missing = [k for k in required if k not in result or result[k] is None]
    record("output_contract fields present", not missing, "missing=" + repr(missing))

    fonts, palettes = set(), set()
    for name, src_path in disc["series_svgs"].items():
        out_path = os.path.join(args.out, name)
        if not os.path.isfile(out_path):
            record("output exists: " + name, False)
            continue
        try:
            import xml.etree.ElementTree as ET
            src = ET.parse(src_path).getroot()
            dst = ET.parse(out_path).getroot()
        except Exception as exc:
            record("valid XML: " + name, False, str(exc))
            continue
        record("valid XML: " + name, True)
        record("viewBox preserved: " + name, parse_viewbox(src, src) == parse_viewbox(dst, dst))
        st, dt = collect_texts(src), collect_texts(dst)
        record("scientific text preserved: " + name, st == dt,
               "src=%d dst=%d" % (len(st), len(dt)))
        sn, dn = sum(1 for _ in src.iter()), sum(1 for _ in dst.iter())
        record("node count preserved: " + name, dn >= sn, "src=%d dst=%d" % (sn, dn))
        ids = {attr(e, "id") for e in dst.iter() if attr(e, "id") and
               localname(e.tag) == "symbol"}
        for e in dst.iter():
            if localname(e.tag) == "use":
                href = attr(e, "href")
                if href.startswith("#") and href[1:] not in ids:
                    record("use->symbol resolved: " + name, False, href)
        for e in dst.iter():
            ff = attr(e, "font-family")
            if ff:
                fonts.add(ff)
        palettes.add(tuple(sorted(collect_colors(dst).keys())))

    record("single font family across series", len(fonts) <= 1, repr(sorted(fonts)))
    record("identical palette across series", len(palettes) <= 1,
           "%d distinct palettes" % len(palettes))
    for fname in ("style_config.json", "assets_map.json"):
        p = os.path.join(args.out, fname)
        valid = False
        if os.path.isfile(p):
            try:
                valid = isinstance(read_json(p), dict)
            except Exception:
                valid = False
        record("reusable config valid: " + fname, valid)

    report = {"ok": ok, "case_id": case_id, "checks": checks,
              "passed": sum(1 for c in checks if c["pass"]), "total": len(checks)}
    with open(os.path.join(args.out, "verification_report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print(json.dumps({"ok": ok, "passed": report["passed"], "total": report["total"]}))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
