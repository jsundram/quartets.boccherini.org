#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.11"
# dependencies = [
#     "openpyxl>=3.1",
# ]
# ///

"""
Build difficulty.json (cello difficulty per quartet) from the evaluator's Google Sheet.

The sheet encodes difficulty only as a row fill color (green / yellow / red), with a
legend in column H. This turns that color into an explicit ordinal `level` (1-3),
keeps the evaluator's own scale name and comments verbatim, and parses the duration.

Rows are joined on the Gérard number (column B), never on row position or opus number,
and the result is checked against opera.json: every quartet must appear exactly once,
and the sheet's key must agree with ours.

Usage:
    uv run tools/difficulty-from-sheet.py              # download the sheet, write difficulty.json
    uv run tools/difficulty-from-sheet.py sheet.xlsx   # use a local export instead

After regenerating: bump V in sw.js and APP_V in app.js (difficulty.json is precached).
"""

import json
import re
import sys
import tempfile
import urllib.request
from pathlib import Path

import openpyxl

ROOT = Path(__file__).resolve().parent.parent
SHEET_ID = "1QsMy2oQVhYf2KTSVJVKT4CxvkMuD9i87AHJLUqsRMUA"
SHEET_URL = f"https://docs.google.com/spreadsheets/d/{SHEET_ID}/edit"
EXPORT_URL = f"https://docs.google.com/spreadsheets/d/{SHEET_ID}/export?format=xlsx"
TITLE = "Boccherini Quartets – Cello Difficulty Evaluation"

EVALUATOR = {"name": "Enrique Hernández de Tejada III", "url": "https://www.instagram.com/ehdt_iii/"}


def fill(cell):
    return cell.fill.fgColor.rgb if cell.fill and cell.fill.fill_type else None


def minutes(s):
    m = re.fullmatch(r"\s*(\d+)\s*min\s*", str(s or ""))
    if not m:
        sys.exit(f"Unparseable duration: {s!r}")
    return int(m.group(1))


def main():
    if len(sys.argv) > 1:
        path = Path(sys.argv[1])
    else:
        path = Path(tempfile.mkdtemp()) / "sheet.xlsx"
        print(f"Downloading {EXPORT_URL}")
        urllib.request.urlretrieve(EXPORT_URL, path)

    ws = openpyxl.load_workbook(path).worksheets[0]
    header = [c.value for c in ws[1]]
    col = {name: header.index(name) for name in ("G#", "Comments", "Approx. Duration", "Key", "Difficulty Scale")}

    # The sheet's legend ("Green: Moderate", ...) in its own fill colors, easiest
    # first. Its order gives the ordinal level; its words are the labels we show.
    SCALE = {}
    for row in ws.iter_rows(min_row=2):
        cell = row[col["Difficulty Scale"]]
        m = re.fullmatch(r"\s*(\w+)\s*:\s*(.+?)\s*", str(cell.value or ""))
        if m and fill(cell):
            SCALE[fill(cell)] = {"level": len(SCALE) + 1, "label": m.group(2), "sheet_color": m.group(1).lower()}
    if len(SCALE) != 3:
        sys.exit(f"Expected a 3-color legend in 'Difficulty Scale', found {SCALE}")

    note = None
    rows = {}
    for row in ws.iter_rows(min_row=2):
        g = row[col["G#"]].value
        comments = row[col["Comments"]].value
        if not g:
            # Opus heading rows; the first one carries the sheet's general note.
            if comments and str(comments).startswith("Note:"):
                note = re.sub(r"^Note:\s*", "", str(comments)).replace("***", "").strip()
            continue
        m = re.fullmatch(r"G\.?\s*(\d+)", str(g).strip())
        if not m:
            sys.exit(f"Bad Gérard number {g!r} in row {row[0].row}")
        gerard = int(m.group(1))
        color = fill(row[col["G#"]])
        if color not in SCALE:
            sys.exit(f"G{gerard}: unknown difficulty fill {color!r}")
        if gerard in rows:
            sys.exit(f"G{gerard} appears twice")
        rows[gerard] = {
            "Gerard": gerard,
            "level": SCALE[color]["level"],
            "comments": re.sub(r"\s+", " ", str(comments or "")).replace("***", "").strip(),
            "minutes": minutes(row[col["Approx. Duration"]].value),
            "_key": str(row[col["Key"]].value or "").strip(),
        }

    # Check the join against opera.json: same quartets, same keys. Only the
    # difficulty comes from the sheet; where keys differ, opera.json is right.
    opera = json.loads((ROOT / "opera.json").read_text())
    ours = {q["gerard"]: q for o in opera for q in o["quartets"]}
    if set(ours) != set(rows):
        sys.exit(f"Gérard mismatch. Missing from sheet: {sorted(set(ours) - set(rows))}; "
                 f"not in opera.json: {sorted(set(rows) - set(ours))}")
    for g, r in rows.items():
        q = ours[g]
        want = f"{q['key'].replace('-flat', 'b').replace('-sharp', '#')} {'major' if q['major'] else 'minor'}"
        if r.pop("_key").lower() != want.lower():
            print(f"note: G{g} key differs from opera.json ({want}); the table uses opera.json")

    out = {
        "source": {"title": TITLE, "url": SHEET_URL, "evaluator": EVALUATOR},
        "note": note,
        "scale": sorted(SCALE.values(), key=lambda s: s["level"]),
        "quartets": [rows[g] for g in sorted(rows)],
    }
    dest = ROOT / "difficulty.json"
    dest.write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n")
    counts = {s["label"]: sum(r["level"] == s["level"] for r in rows.values()) for s in out["scale"]}
    print(f"Wrote {dest.name}: {len(rows)} quartets {counts}")


if __name__ == "__main__":
    main()
