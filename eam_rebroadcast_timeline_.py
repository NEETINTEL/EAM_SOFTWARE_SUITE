#!/usr/bin/env python3
"""Generate output/rebroadcast_timeline.html from the message log.

Re-run this whenever new messages are added to the dataset. It rebuilds the
embedded data (every message aired at >=2 distinct minutes) and injects it into
rebroadcast_timeline_template.html, which holds all the page markup,
styling and interaction code (sort/language toggles, sticky axis, hover glow).

Edit the *template* for any visual/text change; edit *this* script only for
data/derivation changes. Together they fully reproduce the published page.

    python3 eam_rebroadcast_timeline_.py
"""
from __future__ import annotations  # type hints never evaluated -> older-Python safe

import json
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

try:
    import numpy as np
    import pandas as pd
except ModuleNotFoundError as exc:
    sys.exit(
        f"Missing dependency: {exc.name}.\n"
        f"This interpreter ({sys.executable}) doesn't have pandas/numpy.\n"
        "Install them with: pip install pandas numpy openpyxl"
    )

import eam_data

# --- paths -------------------------------------------------------------------
ROOT = Path(__file__).resolve().parent                 # HFGCS project root (this script lives here)
TEMPLATE = ROOT / "rebroadcast_timeline_template.html"
OUT = ROOT / "output" / "rebroadcast_timeline.html"

GROUP_COL = {1: "G1", 2: "G2", 3: "G3", 4: "G4", 5: "G5"}  # for the summary print


def load_messages() -> pd.DataFrame:
    """Standard prelude: drop day-marker sentinels (PR=='%'), disregarded
    broadcasts (Q=='\\'), null/garbled messages; build a UTC datetime."""
    df = eam_data.read_log()
    df = df[df["PR"] != "%"]
    df = df[df["Q"] != "\\"]
    df = df.dropna(subset=["MESSAGE"])
    df = df[~df["MESSAGE"].astype(str).str.contains(r"[?_.]", regex=True)]
    df["dt"] = pd.to_datetime(
        df["DATE"].astype(str) + " " + df["UTC"].astype(str),
        format="%Y.%m.%d %H:%M:%S", errors="coerce",
    )
    df = df.dropna(subset=["dt"])
    df["PR"] = df["PR"].astype(str)
    df["year"] = df["dt"].dt.year
    return df


GROUND_E6 = ("STRATCOM", "MAINSAIL")  # E6-column entities that are ground stations, not aircraft


def is_e6b_broadcast(cell) -> bool:
    """True if the E6 cell records a transmission BY an E-6B. The column is
    double-booked and comma-separable; a component counts only if it has no
    "(FOR)" suffix (that marks the E-6B as the *recipient*) and is not a ground
    station (STRATCOM, MAINSAIL). So "$AFCA98, ? (FOR)" counts (the $AFCA98 leg
    is a broadcast); "AE041B (FOR)" and "STRATCOM" do not.
    """
    if pd.isna(cell):
        return False
    for part in str(cell).upper().split(","):
        part = part.strip()
        if not part or "(FOR)" in part:
            continue
        if any(g in part for g in GROUND_E6):
            continue
        return True
    return False


def resolve_groups(df: pd.DataFrame) -> pd.DataFrame:
    """Resolve each broadcast's group from PR_GROUPS by forward-fill: the
    most-recent (PREFIX, YEAR) entry with YEAR <= broadcast year. PREFIX is cast
    to str because Excel reads all-digit prefixes (43, 34, ...) as ints."""
    pg = eam_data.read_groups()
    pg["PREFIX"] = pg["PREFIX"].astype(str)
    pg = pg.dropna(subset=["GROUP"])
    pg["GROUP"] = pg["GROUP"].astype(int)

    lut: dict[str, list[tuple[int, int]]] = defaultdict(list)
    for _, r in pg.iterrows():
        lut[r["PREFIX"]].append((int(r["YEAR"]), r["GROUP"]))
    for k in lut:
        lut[k].sort()

    def resolve(pr: str, yr: int) -> int:
        cand = [g for (y, g) in lut.get(pr, []) if y <= yr]
        if cand:
            return cand[-1]
        return lut[pr][0][1] if lut.get(pr) else 0

    df["group"] = [resolve(p, y) for p, y in zip(df["PR"], df["year"])]
    df["isE6"] = df["E6"].map(is_e6b_broadcast)  # see helper above
    return df


def build_rows(df: pd.DataFrame) -> list[dict]:
    """One row per rebroadcast message (aired at >=2 distinct minutes), aligned
    to its own first airing. Sorted chronologically by first broadcast."""
    rows = []
    for msg, sub in df.groupby("MESSAGE"):
        sub = sub.sort_values("dt")
        if sub["dt"].nunique() < 2:
            continue
        t0 = sub["dt"].iloc[0]
        grp = int(sub["group"].iloc[0])
        ev = []  # [offset_hours_from_t0, is_e6] per distinct timestamp
        for ts, g2 in sub.groupby("dt"):
            off = (ts - t0) / np.timedelta64(1, "h")
            ev.append([round(float(off), 3), 1 if g2["isE6"].any() else 0])
        ev = sorted(ev)
        offs = [e[0] for e in ev]
        addressee = ""
        for v in sub["SPECIFICATION"].dropna().astype(str):
            v = v.strip()
            if v[:4].upper() == "FOR ":   # directed EAM: "FOR <name>" addressee
                addressee = v
                break
        row = {
            "g": grp,
            "d": t0.strftime("%Y-%m-%d %H:%M"),
            "n": len(ev),
            "s": round(max(offs), 2),
            "p": str(msg)[:6],
            "e": ev,
        }
        if len(str(msg)) != 30:           # standard EAM is 30 chars; flag the rest
            row["L"] = len(str(msg))
        if addressee:
            row["a"] = addressee
        row["_t0"] = t0.value // 10 ** 9  # private sort key, dropped before emit
        rows.append(row)
    rows.sort(key=lambda r: r["_t0"])
    rows.sort(key=lambda r: r["d"])  # stable: chronological with t0 tiebreak
    for r in rows:
        del r["_t0"]
    return rows


def main() -> None:
    df = load_messages()
    df = resolve_groups(df)
    rows = build_rows(df)

    payload = json.dumps(rows, separators=(",", ":"))
    stamp = date.today().strftime("%y%m%d")  # YYMMDD generation stamp
    template = TEMPLATE.read_text()
    assert template.count("__PAYLOAD__") == 1, "template placeholder missing/duplicated"
    assert template.count("__GENSTAMP__") >= 1, "template gen-stamp placeholder missing"
    html = template.replace("__PAYLOAD__", payload).replace("__GENSTAMP__", stamp)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(html)

    gc = pd.Series([r["g"] for r in rows]).value_counts().sort_index()
    n_e6 = sum(1 for r in rows for e in r["e"] if e[1])
    print(f"wrote {OUT.relative_to(ROOT)}  ({OUT.stat().st_size // 1024} KB)")
    print(f"  rebroadcast messages: {len(rows)}")
    print("  by group: " + ", ".join(f"{GROUP_COL.get(g, g)}={c}" for g, c in gc.items()))
    print(f"  E-6B-flagged airings: {n_e6}")
    print(f"  date range: {rows[0]['d']} -> {rows[-1]['d']} UTC")


if __name__ == "__main__":
    main()
