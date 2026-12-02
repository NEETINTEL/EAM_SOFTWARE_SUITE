#!/usr/bin/env python3
"""
Generate interactive wall calendars for EAM messages (2022-2026)
With filtering by group (incl. Group 1), prefix, E6B status, etc.
"""

import pandas as pd
from pathlib import Path
from datetime import datetime, date, timedelta
import calendar
import json
import re
import os
import sys
import eam_data
import calendar_day_mode   # noqa: E402  (the light palette, the day / night button, A / D)
_BASE32_30 = re.compile(r'^[A-Z2-7]{30}$')


def check_tail(msg):
    """True when a character repeats within the last six positions (25-30) of a 30-character message"""
    tail = msg[24:30]
    return len(set(tail)) < len(tail)


def _extract_dates_from_title(title, keyword):
    """Mirror of eam_linegraph_html_._extract_dates_from_title — extract YYMMDD
    date codes after a keyword, handling '+' concat and '~' inclusive ranges."""
    m = re.search(keyword + r'\s+(.*)', title)
    if not m:
        return []
    rest = m.group(1)
    codes = re.findall(r'\d{6}', rest)
    if not codes:
        return []
    if '~' in rest and len(codes) >= 2:
        try:
            d_start = date(2000 + int(codes[0][:2]), int(codes[0][2:4]), int(codes[0][4:6]))
            d_end = date(2000 + int(codes[1][:2]), int(codes[1][2:4]), int(codes[1][4:6]))
            dates = []
            d = d_start
            while d <= d_end:
                dates.append(d.strftime('%Y-%m-%d'))
                d += timedelta(days=1)
            return dates
        except (ValueError, IndexError):
            pass
    out = []
    for code in codes:
        try:
            out.append(f'{2000 + int(code[:2])}-{int(code[2:4]):02d}-{int(code[4:6]):02d}')
        except (ValueError, IndexError):
            continue
    return out


THUMB_EXTS = ('.jpg', '.jpeg', '.png', '.webp')


def find_thumb_override(thumbs_dir, *names):
    """Return a site-relative 'thumbs/NAME.ext' path if a local override file
    exists for any of the given date names, else None. Mirrors the DTCP
    gallery's auxiliary-thumbnail system (eam_dtcp_gallery_.find_thumb_override)."""
    for name in names:
        for ext in THUMB_EXTS:
            if (thumbs_dir / f'{name}{ext}').is_file():
                return f'thumbs/{name}{ext}'
    return None


def load_video_map():
    """Load DTCP+DCRP playlist data. Returns a dict keyed by 'YYYY-MM-DD'
    with per-source entries: {date: {'dtcp': {url,title,id}, 'dcrp': {...}}}.
    Days present in this map are considered verified-monitored (matches the
    linegraph's non-hatched days). Either source or both may be present.
    A date may also carry a 'thumb' key — a site-relative path to a custom
    thumbnail in output/thumbs/ (named YYMMDD.ext), which overrides the
    YouTube CDN thumbnail just like the DTCP gallery."""
    base = Path(__file__).resolve().parent / 'output' / 'data'
    thumbs_dir = base.parent / 'thumbs'
    video_map = {}
    for fname, keyword, src in [
        ('dtcp_playlist_data.json', r'TIMECARD', 'dtcp'),
        ('dcrp_playlist_data.json', r'RECORDING[S]?', 'dcrp'),
    ]:
        path = base / fname
        if not path.exists():
            print(f"Warning: {fname} not found — {src.upper()} overlay will be empty")
            continue
        try:
            with open(path) as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    obj = json.loads(line)
                    title = obj.get('title', '')
                    # Link into the series playlist, not the standalone video.
                    url = obj.get('url', '')
                    playlist_id = obj.get('playlist_id', '')
                    playlist_index = obj.get('playlist_index', '')
                    if url and playlist_id and playlist_index:
                        url = f"{url}&list={playlist_id}&index={playlist_index}"
                    entry = {
                        'url': url,
                        'title': title,
                        'id': obj.get('id', ''),
                    }
                    for dk in _extract_dates_from_title(title, keyword):
                        if dk not in video_map:
                            video_map[dk] = {}
                        if src not in video_map[dk]:
                            video_map[dk][src] = entry
        except Exception as e:
            print(f"Warning: error reading {fname}: {e}")
    # Attach custom-thumbnail overrides (output/thumbs/YYMMDD.ext). The override
    # filename uses the 6-digit date code, e.g. 2023-09-13 -> 230913.
    n_overrides = 0
    for dk in video_map:
        yymmdd = dk[2:].replace('-', '')  # 'YYYY-MM-DD' -> 'YYMMDD'
        override = find_thumb_override(thumbs_dir, yymmdd)
        if override:
            video_map[dk]['thumb'] = override
            n_overrides += 1
    print(f"Loaded {len(video_map)} verified-monitored dates (DTCP+DCRP); "
          f"{n_overrides} with custom thumbnails")
    return video_map


def _load_event_dates(css_class, label):
    """Parse eam_github_index_.py for `entry {css_class}` event dates. Keeps
    only clean single-date entries (6-digit codes with no ##, /, ~)."""
    path = Path(__file__).resolve().parent / 'eam_github_index_.py'
    dates = set()
    if not path.exists():
        print(f"Warning: eam_github_index_.py not found — no {label} overlay")
        return dates
    try:
        text = path.read_text()
    except Exception as e:
        print(f"Warning: could not read eam_github_index_.py: {e}")
        return dates
    pattern = re.compile(
        rf'class="entry {css_class}"><span class="sm-date">(\d{{6}})</span>'
    )
    for code in pattern.findall(text):
        try:
            dates.add(f'{2000 + int(code[:2])}-{int(code[2:4]):02d}-{int(code[4:6]):02d}')
        except ValueError:
            continue
    print(f"Loaded {len(dates)} {label} dates")
    return dates


def load_skymaster_dates():
    dates = _load_event_dates('skymaster', 'SKYMASTER')
    # Calendar-only additions (not yet tracked in eam_github_index_.py).
    dates.update({'2023-08-31', '2023-09-28', '2024-05-16', '2026-01-15',
                  '2026-05-14'})
    return dates


def load_fakemaster_dates():
    return _load_event_dates('fakemaster', 'FAKEMASTER')

def load_data():
    """Load the HFGCS dataset"""
    try:
        print(f"Loading from {eam_data.source()}")
        df = eam_data.read_log()

        # Basic filtering
        print(f"Initial rows: {len(df)}")

        # Filter out quality issues
        if 'Q' in df.columns:
            df = df[~df['Q'].astype(str).str.contains(r'[\\*]', na=False)]

        # Filter out uncertain transcriptions
        if 'MESSAGE' in df.columns:
            df = df[df['MESSAGE'].notna()]
            df = df[~df['MESSAGE'].astype(str).str.contains(r'[?_.]', na=False)]

        print(f"After filtering: {len(df)}")
        return df

    except Exception as e:
        print(f"Error loading data: {e}")
        return None

def load_group_classifications():
    """Load prefix group classifications from Excel"""
    try:
        print("Loading group classifications...")
        groups_df = eam_data.read_groups()
        # All-digit prefixes (e.g. '43') get read as ints from Excel while
        # SET-ALL.PR is always string. Normalize so joins don't silently miss.
        groups_df['PREFIX'] = groups_df['PREFIX'].astype(str)
        print(f"Loaded {len(groups_df)} group classifications")
        return groups_df
    except Exception as e:
        print(f"Warning: Could not load PR_GROUPS: {e}")
        return None

def get_message_group(prefix, year, groups_df):
    """Get group for a message based on prefix and year"""
    if groups_df is None:
        return None

    # Exact match
    match = groups_df[(groups_df['PREFIX'] == prefix) & (groups_df['YEAR'] == year)]
    if not match.empty:
        return int(match.iloc[0]['GROUP'])

    # Spillover: find most recent prior year
    prior = groups_df[(groups_df['PREFIX'] == prefix) & (groups_df['YEAR'] < year)]
    if not prior.empty:
        most_recent = prior.loc[prior['YEAR'].idxmax()]
        return int(most_recent['GROUP'])

    return None

def is_e6b_broadcast(value):
    """True only when the message was broadcast BY an E-6B. An E6-column
    component suffixed (FOR) marks the addressee of a ground-station broadcast
    directed at an E6, not the transmitter — those don't count. A mixed value
    like '$AFCA98, ? (FOR)' (an E6 broadcasting to another E6) does. The
    column is double-booked: STRATCOM entries are a ground station, not an
    aircraft — those don't count either."""
    if pd.isna(value):
        return False
    return any('(FOR)' not in p and 'STRATCOM' not in p.upper()
               for p in str(value).split(','))

def parse_date(date_str):
    """Parse date from various formats"""
    if pd.isna(date_str):
        return None

    date_str = str(date_str).strip()

    for fmt in ['%Y.%m.%d', '%Y-%m-%d', '%Y/%m/%d', '%m/%d/%Y']:
        try:
            return datetime.strptime(date_str, fmt).date()
        except:
            continue

    return None

def get_message_length(msg):
    """Get message length"""
    if pd.isna(msg):
        return None
    return len(str(msg))

def analyze_messages_by_day(df):
    """
    Analyze messages by day (all groups and lengths)

    Returns dict: {
        date: {
            'groups': {group: count},
            'prefixes': {prefix: count},
            'lengths': {length: count},
            'group_lengths': {f"{group}_{length}": count},
            'group_details': {group: {'lengths': {length: count}, 'prefixes': {prefix: count}}},
            'e6b_count': count,
            'total': count,
            'messages': [list of message details]
        }
    }
    """
    results = {}

    for _, row in df.iterrows():
        dt = row['parsed_date']

        if dt not in results:
            results[dt] = {
                'groups': {},
                'prefixes': {},
                'lengths': {},
                'group_lengths': {},
                'group_details': {},
                'e6b_count': 0,
                'total': 0,
                'violations': [],
                'messages': []
            }

        group = row.get('group', None)
        prefix = row.get('PR', 'Unknown')
        length = row.get('msg_length', None)
        is_e6b = is_e6b_broadcast(row.get('E6', None))

        # Count by group
        if pd.notna(group):
            group = int(group)
            if group not in results[dt]['groups']:
                results[dt]['groups'][group] = 0
            results[dt]['groups'][group] += 1

        # Count by prefix
        if prefix not in results[dt]['prefixes']:
            results[dt]['prefixes'][prefix] = 0
        results[dt]['prefixes'][prefix] += 1

        # Count by length
        if pd.notna(length):
            length = int(length)
            if length not in results[dt]['lengths']:
                results[dt]['lengths'][length] = 0
            results[dt]['lengths'][length] += 1

        # Count by group+length combination
        if pd.notna(length):
            length = int(length)
            group_key = int(group) if pd.notna(group) else 'null'
            key = f"{group_key}_{length}"
            if key not in results[dt]['group_lengths']:
                results[dt]['group_lengths'][key] = 0
            results[dt]['group_lengths'][key] += 1

        # Build group details (lengths and prefixes per group)
        group_key = int(group) if pd.notna(group) else None
        if group_key not in results[dt]['group_details']:
            results[dt]['group_details'][group_key] = {'lengths': {}, 'prefixes': {}}

        if pd.notna(length):
            length = int(length)
            if length not in results[dt]['group_details'][group_key]['lengths']:
                results[dt]['group_details'][group_key]['lengths'][length] = 0
            results[dt]['group_details'][group_key]['lengths'][length] += 1

        if prefix not in results[dt]['group_details'][group_key]['prefixes']:
            results[dt]['group_details'][group_key]['prefixes'][prefix] = 0
        results[dt]['group_details'][group_key]['prefixes'][prefix] += 1

        # R1 tail-distinct deviation (G1 length-30 only; see analysis/eam_violations_.py)
        _msg = str(row.get('MESSAGE', '') or '')
        if (pd.notna(group) and int(group) == 1 and _BASE32_30.match(_msg)
                and check_tail(_msg)
                and not any(v.get('msg') == _msg for v in results[dt]['violations'])):
            results[dt]['violations'].append({
                'time': str(row.get('UTC', '?'))[:5],
                'tail': _msg[24:30],
                'msg': _msg,
            })

        # E6B count
        if is_e6b:
            results[dt]['e6b_count'] += 1

        results[dt]['total'] += 1

        # Store message details
        results[dt]['messages'].append({
            'prefix': prefix,
            'group': int(group) if pd.notna(group) else None,
            'length': int(length) if pd.notna(length) else None,
            'e6b': is_e6b,
            'time': row.get('UTC', 'Unknown'),
        })

    return results

def generate_calendar_html(year_data, all_prefixes, all_groups, all_lengths,
                            video_map, skymaster_dates, fakemaster_dates,
                            confirmed_zero_dates):
    """Generate interactive HTML calendar"""

    # Group colors
    group_colors = {
        1: {'bg': '#2ecc71', 'name': 'Group 1', 'text': '#000'},
        2: {'bg': '#ffa500', 'name': 'Group 2', 'text': '#000'},
        3: {'bg': '#ffff00', 'name': 'Group 3', 'text': '#000'},
        4: {'bg': '#ff1493', 'name': 'Group 4', 'text': '#fff'},
        5: {'bg': '#9b59b6', 'name': 'Group 5', 'text': '#fff'},
        None: {'bg': '#808080', 'name': 'Unknown', 'text': '#fff'},
    }

    # Fixed left-to-right slot for each group's shape, in order. Groups 1–4 are
    # full-slot rectangles; the rare Group 5 occupies the last slot as a small
    # square. Unclassified gets no shape.
    slot_groups = sorted(all_groups)
    slot_index = {g: i + 1 for i, g in enumerate(slot_groups)}
    n_group_slots = len(slot_groups)
    # Groups 1–4 share the row as wide 1fr rectangles; Group 5's slot is a narrow
    # fixed column sized for its small square (kept fixed so the 1–4 positions
    # don't shift on days without a Group 5).
    group_col_template = ' '.join('4px' if g == 5 else '1fr' for g in slot_groups)

    html = """<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>HFGCS EAM Calendar 2022–2026</title>
    <link rel="preconnect" href="https://fonts.googleapis.com">
    <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
    <link href="https://fonts.googleapis.com/css2?family=Roboto:wght@400;700&family=Roboto+Condensed:wght@700&family=IBM+Plex+Mono:wght@400;500;700&family=IBM+Plex+Sans+JP:wght@400;700&display=swap" rel="stylesheet">
    <style>
        * {
            margin: 0;
            padding: 0;
            box-sizing: border-box;
        }

        body {
            font-family: 'IBM Plex Mono', monospace;
            font-size: 12.8px;
            background-color: #0d0d0d;
            color: #e0e0e0;
            margin: 0;
            padding: 0;
        }

        .container {
            display: flex;
            min-height: 100vh;
        }

        .sidebar {
            width: 270px;
            background-color: #0d0d0d;
            border-right: 2px solid #dcdcdc;
            padding: 20px;
            position: sticky;
            top: 0;
            height: 100vh;
            overflow: hidden;
            display: flex;
            flex-direction: column;
        }

        .main-content {
            flex: 1;
            padding: 15px;
            overflow-x: hidden;
            max-width: calc(100vw - 270px);
        }

        .year-tabs {
            display: flex;
            justify-content: space-between;
            gap: 3px;
            margin-bottom: 10px;
            padding: 0;
            width: 100%;
        }

        .year-tab {
            flex: 1;
            padding: 8px 18px;
            background: #141414;
            color: #bbb;
            border: 1px solid #2a2a2a;
            border-bottom: 1px solid #dcdcdc;
            cursor: pointer;
            font-family: 'IBM Plex Mono', monospace;
            font-size: 0.9em;
            font-weight: 400;
            letter-spacing: 1px;
            transition: background-color 0.15s, color 0.15s;
        }

        .year-tab:hover {
            background: #1c1c1c;
            color: #e0e0e0;
        }

        .year-tab.active {
            background: #dcdcdc;
            color: #000;
            font-weight: 700;
            border-color: #dcdcdc;
        }

        .sidebar h2 {
            color: #dcdcdc;
            font-size: 1.1em;
            margin-bottom: 15px;
            border-bottom: 2px solid #dcdcdc;
            padding-bottom: 8px;
        }

        .control-section {
            margin-bottom: 20px;
        }

        .control-section:last-child {
            margin-bottom: 0;
        }

        .control-section h3 {
            color: #888;
            margin-bottom: 10px;
            font-size: 0.85em;
            text-transform: uppercase;
            letter-spacing: 1px;
        }

        .checkbox-grid {
            display: flex;
            flex-direction: column;
            gap: 2px;
        }

        .lengths-section {
            flex: 1;
            min-height: 0;
            display: flex;
            flex-direction: column;
        }

        .length-grid {
            display: flex;
            flex-direction: column;
            gap: 2px;
            flex: 1;
            min-height: 0;
            overflow-y: auto;
            padding: 8px;
            background-color: #0a0a0a;
            border: 1px solid #262626;
        }


        .checkbox-item {
            display: flex;
            align-items: center;
            gap: 6px;
            padding: 2px 8px;
            background-color: #141414;
            cursor: pointer;
            transition: background-color 0.15s;
            font-size: 0.82em;
            border: 1px solid #262626;
        }

        .checkbox-item:hover {
            background-color: #1e1e1e;
            border-color: #dcdcdc;
        }

        .checkbox-item input[type="checkbox"] {
            cursor: pointer;
            width: 14px;
            height: 14px;
        }

        .checkbox-item label {
            cursor: pointer;
            flex: 1;
        }

        .group-indicator {
            width: 14px;
            height: 14px;
            display: inline-block;
            margin-right: 5px;
            border: 1px solid #000;
        }

        .year-section {
            display: none;
        }

        .year-section.active {
            display: block;
        }

        .months-grid {
            display: grid;
            grid-template-columns: repeat(4, 1fr);
            gap: 6px;
            width: 100%;
            max-width: 100%;
        }

        .month {
            background-color: #121212;
            border: 1px solid #262626;
            padding: 6px;
            min-width: 0;
            overflow: hidden;
        }

        .month-name {
            text-align: center;
            font-weight: 700;
            font-size: 0.78em;
            color: #e0e0e0;
            letter-spacing: 1.5px;
            text-transform: uppercase;
            margin-bottom: 4px;
            padding-bottom: 3px;
            border-bottom: 1px solid #2a2a2a;
            font-family: 'IBM Plex Mono', monospace;
        }

        .calendar-grid {
            display: grid;
            grid-template-columns: minmax(14px, auto) repeat(7, minmax(0, 1fr));
            gap: 1px;
        }

        .day-header {
            text-align: center;
            font-weight: bold;
            color: #888;
            padding: 1px 0;
            font-size: 0.55em;
            letter-spacing: 0;
            white-space: nowrap;
            overflow: visible;
            min-width: 0;
        }

        .day {
            display: flex;
            flex-direction: column;
            align-items: center;
            justify-content: center;
            border: 1px solid #2a2a2a;
            background: #1c1c1c;
            position: relative;
            height: 26px;
            padding: 2px;
            cursor: pointer;
            transition: background-color 0.12s, border-color 0.12s;
        }

        .day:hover {
            z-index: 10;
            border-color: #dcdcdc;
            background: #242424;
        }

        /* "empty" only means no message bars are drawn — the box/fill comes
           from the monitoring-tier class, not from here. */
        .day.empty {
            cursor: default;
        }

        .day.empty.has-video {
            cursor: pointer;
        }

        /* Day outside the calendar month (padding cells) */
        .day.void {
            background: transparent;
            border: none;
            cursor: default;
        }

        .day.void:hover { background: transparent; }

        /* ── Monitoring tiers ───────────────────────────────────────────────
           Comprehensive (has a DTCP/DCRP video) is the base .day:
           solid box + dark fill + full-brightness content.

           Partial (midpoint): not confirmed, but some traffic was logged — a
           faint dashed outline, no fill. Reads as "watched, but not
           comprehensively." Higher specificity than .day:hover, so it holds its
           look on hover too. */
        .day.partial {
            background-color: transparent;
            border-style: dashed;
            border-color: #2e2e2e;
        }

        .day.partial .day-number {
            color: #5a5a5a;
        }

        .day.partial .group-bars {
            opacity: 0.5;
        }

        /* Unmonitored: no confirmation and no Group 1 — blank, no box, no fill.
           Any stray bars are heavily dimmed. */
        .day.unmonitored {
            background-color: transparent;
            border-color: transparent;
        }

        .day.unmonitored .day-number {
            color: #2e2e2e;
        }

        .day.unmonitored .group-bars {
            opacity: 0.4;
        }

        /* SKYMASTER day — red wash with a consistent red border on all sides.
           Only rendered when the SKYMASTER legend toggle is enabled
           (body.show-sky); off by default. */
        body.show-sky .day.skymaster {
            background-color: rgba(200, 40, 40, 0.28);
            border-color: #d93232;
        }

        body.show-sky .day.skymaster.empty {
            background-color: rgba(160, 30, 30, 0.22);
        }

        body.show-sky .day.skymaster:hover {
            background-color: rgba(220, 50, 50, 0.38);
            border-color: #ff4040;
        }

        /* FAKEMASTER day — orange wash with a consistent orange border on all
           sides. Gated on the FAKEMASTER legend toggle (body.show-fake). */
        body.show-fake .day.fakemaster {
            background-color: rgba(230, 120, 20, 0.26);
            border-color: #e67814;
        }

        body.show-fake .day.fakemaster.empty {
            background-color: rgba(190, 100, 15, 0.20);
        }

        body.show-fake .day.fakemaster:hover {
            background-color: rgba(240, 140, 30, 0.38);
            border-color: #ff8c1a;
        }

        /* Filtered-out days are de-emphasised component-by-component (rather than
           a blanket cell opacity) so the day number can be floored. A day with
           ANY data, even filtered out, stays clearly brighter than a no-data day
           (which can never be a filter target) — the floor is ~2× the no-data
           brightness (#2e2e2e → #5c5c5c). The box collapses to a faint empty
           outline and the bars nearly vanish. SKYMASTER/FAKEMASTER washes still
           win on specificity, so those days stay visible when their layer is on. */
        .day.hidden {
            background-color: transparent;
            border-color: #1a1a1a;
        }

        .day.hidden .day-number {
            color: #5c5c5c;
        }

        .day.hidden .group-bars {
            opacity: 0.18;
        }

        /* Clickable days (have a DTCP or DCRP video) glow on hover. The corner
           tick was removed — the box + black fill already marks monitored days. */
        .day.has-video:hover {
            filter: drop-shadow(0 0 6px rgba(220, 220, 220, 0.45));
        }

        /* Intersection highlight (day matches every selected length in ∩ mode).
           Cyan — deliberately unlike the red/orange MASTER washes. */
        .day.multi-length {
            border: 1px solid #22d3d3;
            background: rgba(34,211,211,0.16);
        }

        .day.multi-length:hover {
            border-color: #4ee6e6;
        }

        /* Vertically centred in the cell so it lines up horizontally with the
           week number (which is also row-centred). The group shapes are absolutely
           positioned at the bottom and don't affect this centring. */
        .day-number {
            font-size: 0.65em;
            color: #ccc;
            font-weight: bold;
            line-height: 1;
        }

        .viol-badge {
            display: none;
            position: absolute;
            top: 2px;
            right: 3px;
            width: 5px;
            height: 5px;
            border-radius: 50%;
            background: #ff4d4d;
            pointer-events: none;
        }

        body.show-viol .viol-badge {
            display: block;
        }

        .sw-viol {
            background: rgba(255,77,77,0.35);
            border-color: #ff4d4d;
        }

        .day-stats {
            display: flex;
            flex-direction: column;
            gap: 0.5px;
            width: 100%;
            font-size: 0.55em;
        }

        /* Group indicators: a fixed grid of slots pinned to the bottom of the
           cell — one column per group (1,2,…), in order. Each group always
           occupies its own slot, so an absent group leaves a gap rather than
           letting the others slide over. Each present group is a short
           horizontal bar that stretches to fill its slot. */
        .group-bars {
            position: absolute;
            bottom: 2px;
            left: 2px;
            right: 2px;
            display: grid;
            align-items: center;
            column-gap: 1.5px;
        }

        .group-bar {
            height: 2px;
            border-radius: 1px;
        }

        /* Rare Group 5 — a small centred square instead of a full-slot rectangle. */
        .group-bar.group5 {
            justify-self: center;
            width: 2px;
            height: 2px;
        }

        .tooltip {
            position: absolute;
            background-color: #0d0d0d;
            border: 1px solid #dcdcdc;
            padding: 14px 14px 8px;
            z-index: 1000;
            min-width: 280px;
            max-width: 420px;
            pointer-events: none;
            display: none;
        }

        .vid-row {
            display: block;
            margin-bottom: 10px;
        }

        .vid-row:last-of-type {
            margin-bottom: 0;
        }

        .vid-thumb {
            display: block;
            width: 100%;
            height: auto;
            aspect-ratio: 16 / 9;
            object-fit: cover;
            border: 1px solid #2a2a2a;
            background: #111;
            margin-top: 4px;
        }

        .group-meta {
            display: grid;
            grid-template-columns: auto 1fr;
            column-gap: 10px;
            row-gap: 2px;
            margin: 6px 0 0 14px;
            font-size: 0.88em;
        }

        .group-meta dt {
            color: #777;
            font-size: 0.78em;
            letter-spacing: 0.8px;
            text-transform: uppercase;
            align-self: baseline;
            padding-top: 2px;
        }

        .group-meta dd {
            margin: 0;
            color: #ccc;
        }

        .group-meta .qty {
            color: #777;
            font-size: 70%;
            display: inline-block;
            transform: translateY(-0.5px);
            margin-left: 3px;
        }

        .tooltip-section.vid-section {
            border-bottom: none;
            padding-bottom: 0;
            margin-bottom: 0;
        }

        .vid-meta {
            font-size: 0.85em;
        }

        .vid-src {
            color: #dcdcdc;
            font-weight: 700;
            letter-spacing: 1px;
            font-size: 0.85em;
        }

        .vid-title {
            color: #aaa;
            margin-top: 2px;
            word-wrap: break-word;
        }

        .tooltip.show {
            display: block;
        }

        .tooltip h4 {
            color: #dcdcdc;
            margin-bottom: 2px;
            font-size: 1.1em;
            font-family: 'Roboto Condensed', sans-serif;
            font-weight: 700;
        }

        .tooltip-section {
            margin: 8px 0;
            padding: 5px 0;
            border-bottom: 1px solid #333;
        }

        .tooltip-section:last-child {
            border-bottom: none;
            margin-bottom: 0;
        }

        .quick-actions {
            display: flex;
            gap: 4px;
            margin-top: 8px;
            font-size: 0.75em;
        }

        .quick-btn {
            padding: 3px 10px;
            border: 1px solid #333;
            cursor: pointer;
            font-family: 'IBM Plex Mono', monospace;
            transition: all 0.2s;
            font-size: 1em;
            background-color: #0d0d0d;
            color: #888;
        }

        .quick-btn:hover {
            background-color: #1a1a1a;
            color: #dcdcdc;
            border-color: #dcdcdc;
        }

        /* Length match-mode toggle: flips between ANY (union) and ALL
           (intersection) of the selected lengths. Styled distinctly from the
           all/none action buttons so it reads as a stateful switch. */
        .mode-btn {
            margin-left: auto;
            border-color: #333;
            color: #aaa;
            white-space: nowrap;
            box-sizing: border-box;
            /* Two invisible cells (1:2 — symbol 33%, word 67%): the ∪/∩ glyph is
               centred in the left cell, the accessory word in the right. Each
               stays put regardless of the word's length or the EN/JP font
               difference. The width is sized so the widest case (∪ いずれか) just
               fits the word cell. */
            display: inline-grid;
            grid-template-columns: 1fr 2fr;
            align-items: center;
            justify-items: center;
            width: 82px;
        }

        /* The union/intersection glyph — left cell. Larger, heavier, and in a
           math/serif face so ∪ and ∩ read as operators rather than the letters
           "u" and "n". */
        .mode-sym {
            grid-column: 1;
            font-family: 'Cambria Math', 'STIX Two Math', 'Latin Modern Math', Georgia, serif;
            font-size: 1.5em;
            font-weight: 700;
            line-height: 1;
            letter-spacing: 0;
        }

        /* The accessory word — right cell, centred within it. */
        .mode-btn .en,
        .mode-btn .jp {
            grid-column: 2;
        }

        /* The all/none JP labels get a ~1px downward shift from their inline
           line-box (to align JP glyphs with the EN baseline). The mode button's
           grid centring doesn't reproduce that, leaving いずれか ~1px high — so
           nudge just the mode-button JP word down to match 全 / 無. EN is already
           aligned and is left untouched. */
        body.show-jp .mode-btn .jp {
            transform: translateY(1px);
        }

        .mode-btn.all-mode {
            background-color: #18202e;
            color: #9cb6d6;
            border-color: #3a4a6a;
        }

        .mode-btn.all-mode:hover {
            background-color: #202a3c;
            border-color: #6a82b0;
            color: #c4d6ee;
        }

        .legend-item {
            display: flex;
            align-items: center;
            gap: 8px;
            font-size: 0.78em;
            color: #bbb;
            padding: 3px 0;
        }

        body.show-jp .legend-item .jp {
            transform: translateY(2px);
        }

        .legend-item.toggle {
            cursor: pointer;
            user-select: none;
            transition: color 0.15s;
        }

        .legend-item.toggle:hover {
            color: #dcdcdc;
        }

        .legend-item.toggle::after {
            content: 'OFF';
            margin-left: auto;
            font-size: 0.75em;
            color: #555;
            letter-spacing: 0.5px;
        }

        .legend-item.toggle.active::after {
            content: 'ON';
            color: #dcdcdc;
        }

        body.show-jp .legend-item.toggle::after {
            content: 'オフ';
        }

        body.show-jp .legend-item.toggle.active::after {
            content: 'オン';
        }

        .legend-swatch {
            display: inline-block;
            width: 22px;
            height: 14px;
            border: 1px solid #2a2a2a;
            flex-shrink: 0;
        }

        /* Monitoring-tier swatches, mirroring the day cells. */
        .sw-normal { background: #1c1c1c; border-color: #2a2a2a; }
        .sw-unconf {
            background: transparent;
            border-style: dashed;
            border-color: #383838;
        }
        .sw-empty { background: transparent; border-color: #1c1c1c; }
        .sw-sky {
            background: rgba(200,40,40,0.35);
            border-color: #d93232;
        }
        .sw-fake {
            background: rgba(230,120,20,0.35);
            border-color: #e67814;
        }

        @media print {
            .controls {
                display: none;
            }
        }

        /* Mobile responsive styles */
        @media (max-width: 1024px) {
            .months-grid {
                grid-template-columns: repeat(3, 1fr);
            }
        }

        @media (max-width: 768px) {
            .container {
                flex-direction: column;
            }

            .sidebar {
                width: 100%;
                height: auto;
                position: relative;
                border-right: none;
                border-bottom: 2px solid #dcdcdc;
                padding: 15px;
                max-height: none;
                overflow-y: visible;
            }

            .sidebar h2 {
                cursor: pointer;
                display: flex;
                justify-content: space-between;
                align-items: center;
            }

            .sidebar h2::after {
                content: '▼';
                font-size: 0.8em;
                transition: transform 0.3s;
            }

            .sidebar.collapsed h2::after {
                transform: rotate(-90deg);
            }

            .sidebar.collapsed .control-section {
                display: none;
            }

            .main-content {
                max-width: 100%;
                padding: 10px;
            }

            .months-grid {
                grid-template-columns: repeat(2, 1fr);
                gap: 8px;
            }

            .year-tabs {
                flex-wrap: wrap;
                gap: 6px;
            }

            .year-tab {
                padding: 10px 15px;
                font-size: 0.9em;
                flex: 1 1 auto;
                min-width: calc(33% - 6px);
            }

            h1 {
                font-size: 1.2em;
            }

            .tooltip {
                max-width: 90vw;
                min-width: 200px;
                font-size: 0.9em;
            }

            .control-section {
                margin-bottom: 15px;
            }

            .checkbox-grid {
                display: grid;
                grid-template-columns: repeat(2, 1fr);
                gap: 6px;
            }

            .length-grid {
                max-height: 200px;
                display: grid;
                grid-template-columns: repeat(3, 1fr);
                gap: 4px;
            }

            .checkbox-item {
                padding: 5px 8px;
                font-size: 0.85em;
            }

            .quick-actions {
                margin-top: 10px;
            }
        }

        @media (max-width: 480px) {
            .months-grid {
                grid-template-columns: 1fr;
                gap: 10px;
            }

            .month {
                padding: 8px;
            }

            .month-name {
                font-size: 1em;
            }

            .day {
                height: 36px;
            }

            .day-number {
                font-size: 0.7em;
            }

            .year-tab {
                min-width: calc(50% - 6px);
                padding: 8px 10px;
                font-size: 0.85em;
            }

            .checkbox-grid {
                grid-template-columns: 1fr;
            }

            .length-grid {
                grid-template-columns: repeat(2, 1fr);
            }

            .sidebar {
                padding: 10px;
            }

            .main-content {
                padding: 8px;
            }

            h1 {
                font-size: 1.1em;
                margin-bottom: 6px;
            }

            .tooltip {
                position: fixed;
                left: 5% !important;
                right: 5%;
                width: 90%;
                max-width: none;
                bottom: 10px !important;
                top: auto !important;
            }
        }

        .gen-footer {
            text-align: right;
            font-size: 10px;
            color: #555;
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
            padding: 12px 10px 6px 0;
        }

        .sidebar-top {
            display: flex;
            justify-content: space-between;
            align-items: center;
            margin-bottom: 14px;
            padding-bottom: 10px;
            border-bottom: 1px solid #262626;
            font-size: 0.8em;
        }

        .sidebar-top a {
            color: #dcdcdc;
            text-decoration: none;
        }

        .sidebar-top a:hover {
            text-decoration: underline;
        }

        .lang-btn {
            display: inline-block;
            padding: 3px 10px;
            background: #141414;
            border: 1px solid #333;
            font-family: 'IBM Plex Mono', monospace;
            font-size: 1em;
            font-weight: 600;
            color: #dcdcdc;
            cursor: pointer;
            letter-spacing: 0.5px;
        }

        .lang-btn:hover {
            background: #1e1e1e;
            border-color: #dcdcdc;
        }

        .lang-btn.active {
            color: #dcdcdc;
            border-color: #dcdcdc;
        }

        /* One button, both labels stacked in the same cell: it is always as big as the larger label, so switching
           language never changes its size (and nothing around it moves). */
        .lang-btn { display: inline-grid; }
        .lang-btn > span { grid-area: 1 / 1; text-align: center; }
        .lang-btn .lb-to-en { visibility: hidden; }
        body.show-jp .lang-btn .lb-to-jp { visibility: hidden; }
        body.show-jp .lang-btn .lb-to-en { visibility: visible; }

        /* EN/JP toggle */
        .jp { display: none; }
        body.show-jp .en { display: none; }
        body.show-jp .jp { display: block; }
        body.show-jp span.jp { display: inline; }
        body.show-jp span.en { display: none; }

        body.show-jp .jp {
            font-family: 'IBM Plex Sans JP', sans-serif;
            font-size: 0.88em;
            line-height: 0.9;
            margin-top: -0.1em;
            margin-bottom: -0.1em;
        }


        .week-num {
            display: flex;
            align-items: center;
            justify-content: center;
            font-size: 0.5em;
            color: #555;
            padding: 0 2px;
            font-weight: 700;
            letter-spacing: 0.5px;
        }

        .wk-header {
            font-size: 0.5em;
            color: #555;
            display: flex;
            align-items: center;
            justify-content: center;
        }

    </style>
</head>
<body>
    <div class="container">
        <div class="sidebar">
            <div class="sidebar-top">
                <a href="index.html"><span class="en">← index</span><span class="jp">← 戻る</span></a>
                <div style="display:flex;gap:4px;">
                    <button class="lang-btn" onclick="setLang(document.body.classList.contains('show-jp') ? 'en' : 'jp')"><span class="lb-to-jp">日本語</span><span class="lb-to-en">EN</span></button>
                </div>
            </div>
            <h2><span class="en">FILTERS</span><span class="jp">絞り込み</span></h2>

            <div class="control-section">
                <h3><span class="en">Groups</span><span class="jp">分類</span></h3>
                <div class="checkbox-grid">
"""

    # Group checkboxes
    for group in sorted([g for g in all_groups if g is not None]):
        color = group_colors.get(group, group_colors[None])
        label_name = color['name']
        if label_name == 'Unknown':
            label_html = '<span class="en">Unknown</span><span class="jp">未分類</span>'
        else:
            label_html = label_name
        html += f"""
                    <div class="checkbox-item">
                        <input type="checkbox" id="group-{group}" class="group-filter" value="{group}" checked onchange="applyFilters()">
                        <span class="group-indicator" style="background: {color['bg']};"></span>
                        <label for="group-{group}">{label_html}</label>
                    </div>
"""

    # Unclassified checkbox
    if None in all_groups:
        color = group_colors[None]
        html += f"""
                    <div class="checkbox-item">
                        <input type="checkbox" id="group-none" class="group-filter" value="none" checked onchange="applyFilters()">
                        <span class="group-indicator" style="background: {color['bg']};"></span>
                        <label for="group-none"><span class="en">{color['name']}</span><span class="jp">未分類</span></label>
                    </div>
"""

    html += """
                </div>
                <div class="quick-actions">
                    <button class="quick-btn" onclick="selectAllGroups()"><span class="en">all</span><span class="jp">全</span></button>
                    <button class="quick-btn" onclick="deselectAllGroups()"><span class="en">none</span><span class="jp">無</span></button>
                </div>
            </div>

            <div class="control-section lengths-section">
                <h3><span class="en">Message Lengths</span><span class="jp">電文長</span></h3>
                <div class="length-grid" id="length-filters">
"""

    # Length checkboxes. Lengths below 17 chars are not offered as filters
    # (17 is the shortest meaningful message length; 16 and under are excluded).
    for length in sorted(l for l in all_lengths if l >= 17):
        html += f"""
                    <div class="checkbox-item">
                        <input type="checkbox" id="length-{length}" class="length-filter" value="{length}" checked onchange="applyFilters()">
                        <label for="length-{length}">{length} char</label>
                    </div>
"""

    html += """
                </div>
                <div class="quick-actions">
                    <button class="quick-btn" onclick="selectAllLengths()"><span class="en">all</span><span class="jp">全</span></button>
                    <button class="quick-btn" onclick="deselectAllLengths()"><span class="en">none</span><span class="jp">無</span></button>
                    <button class="quick-btn mode-btn" id="length-mode-btn" onclick="toggleLengthMode()" title="∪ ANY (union): days with at least one of the selected lengths. ∩ ALL (intersection): only days that have every selected length."><span class="mode-sym">∪</span><span class="en">ANY</span><span class="jp">いずれか</span></button>
                </div>
            </div>

            <div class="control-section">
                <h3><span class="en">Legend</span><span class="jp">凡例</span></h3>
                <div class="legend-item"><span class="legend-swatch sw-normal"></span><span class="en">Comprehensive monitoring</span><span class="jp">網羅的監視</span></div>
                <div class="legend-item"><span class="legend-swatch sw-unconf"></span><span class="en">Noncomprehensive monitoring</span><span class="jp">非網羅的な監視</span></div>
                <div class="legend-item"><span class="legend-swatch sw-empty"></span><span class="en">No monitoring</span><span class="jp">監視なし</span></div>
                <div class="legend-item toggle" id="toggle-sky" onclick="toggleEvents()" title="Show / hide SKYMASTER + FAKEMASTER event annotations (toggled together)"><span class="legend-swatch sw-sky"></span><span class="en">SKYMASTER event</span><span class="jp">スカイマスター事象</span></div>
                <div class="legend-item toggle" id="toggle-fake" onclick="toggleEvents()" title="Show / hide SKYMASTER + FAKEMASTER event annotations (toggled together)"><span class="legend-swatch sw-fake"></span><span class="en">FAKEMASTER event</span><span class="jp">偽物マスター事象</span></div>
                <div class="legend-item toggle" id="toggle-viol" onclick="toggleViol()" title="Show / hide days whose Group-1 traffic contains a tail repeat (R1)"><span class="legend-swatch sw-viol"></span><span class="en">Tail-repeat day</span><span class="jp">末尾反復の日</span></div>
            </div>
        </div>

        <div class="main-content">
            <div class="year-tabs">
                <button class="year-tab" onclick="showYear(2022)">2022</button>
                <button class="year-tab" onclick="showYear(2023)">2023</button>
                <button class="year-tab" onclick="showYear(2024)">2024</button>
                <button class="year-tab" onclick="showYear(2025)">2025</button>
                <button class="year-tab active" onclick="showYear(2026)">2026</button>
            </div>

            <div class="tooltip" id="tooltip"></div>
"""

    # Generate calendar data as JSON
    calendar_data = {}
    for year in sorted(year_data.keys()):
        calendar_data[year] = {}
        for dt, data in year_data[year].items():
            date_str = dt.strftime('%Y-%m-%d')
            calendar_data[year][date_str] = data

    html += f"""
        <script>
            const calendarData = {json.dumps(calendar_data, default=str)};
            const groupColors = {json.dumps(group_colors)};
            const videoMap = {json.dumps(video_map)};
            const confirmedZeroDates = new Set({json.dumps(sorted(confirmed_zero_dates))});
        </script>
"""

    # Generate calendars
    years = sorted(year_data.keys())

    for i, year in enumerate(years):
        active_class = ' active' if year == 2026 else ''
        html += f"""
        <div class="year-section{active_class}" data-year="{year}">
            <div class="months-grid">
"""

        for month in range(1, 13):
            month_name_en = calendar.month_name[month]
            jp_months = ['', '1月', '2月', '3月', '4月', '5月', '6月',
                         '7月', '8月', '9月', '10月', '11月', '12月']
            month_name_jp = jp_months[month]

            # ISO calendar grid (Monday-first)
            cal = calendar.Calendar(firstweekday=0).monthdayscalendar(year, month)
            while len(cal) < 6:
                cal.append([0, 0, 0, 0, 0, 0, 0])

            dow_en = ['MON', 'TUE', 'WED', 'THU', 'FRI', 'SAT', 'SUN']
            dow_jp = ['月', '火', '水', '木', '金', '土', '日']

            html += f"""
                <div class="month">
                    <div class="month-name"><span class="en">{month_name_en}</span><span class="jp">{month_name_jp}</span></div>
                    <div class="calendar-grid">
"""
            html += '<div class="wk-header">Wk</div>\n'
            for en, jp in zip(dow_en, dow_jp):
                html += f'<div class="day-header"><span class="en">{en}</span><span class="jp">{jp}</span></div>\n'

            for week in cal:
                # Prepend ISO week number
                first_day = next((d for d in week if d != 0), None)
                if first_day:
                    iso_wk = date(year, month, first_day).isocalendar()[1]
                    html += f'<div class="week-num">{iso_wk}</div>\n'
                else:
                    html += '<div class="week-num"></div>\n'
                for day in week:
                    if day == 0:
                        html += '<div class="day void"></div>\n'
                    else:
                            dt = date(year, month, day)
                            date_str = dt.strftime('%Y-%m-%d')

                            # Overlay flags
                            vids = video_map.get(date_str)
                            # A certified zero-traffic sentinel implies the day
                            # was watched end-to-end, so it confirms monitoring
                            # the same way a DTCP/DCRP video does.
                            is_confirmed = vids is not None or date_str in confirmed_zero_dates
                            is_skymaster = date_str in skymaster_dates
                            is_fakemaster = date_str in fakemaster_dates

                            # Get data for this day
                            day_data = year_data[year].get(dt, None)

                            # Monitoring tier (drives the cell's box + fill):
                            #   comprehensive — has a DTCP/DCRP video;
                            #                   base .day styling (solid box + fill)
                            #   partial        — no video, but the day carries some
                            #                   logged traffic (any group) → dashed
                            #                   midpoint box
                            #   unmonitored    — no video and no traffic → blank
                            has_traffic = day_data is not None
                            extra_classes = []
                            if is_confirmed:
                                pass  # comprehensive — base .day
                            elif has_traffic:
                                extra_classes.append('partial')
                            else:
                                extra_classes.append('unmonitored')
                            if day_data and day_data.get('violations'):
                                extra_classes.append('viol')
                            if is_skymaster:
                                extra_classes.append('skymaster')
                            if is_fakemaster:
                                extra_classes.append('fakemaster')
                            if vids:
                                extra_classes.append('has-video')
                            extra = (' ' + ' '.join(extra_classes)) if extra_classes else ''

                            # Pick primary click target: prefer DTCP, fall back to DCRP
                            primary_url = ''
                            if vids:
                                primary_url = (vids.get('dtcp') or vids.get('dcrp') or {}).get('url', '')
                            click_attr = f' onclick="openDayVideo(\'{date_str}\')"' if primary_url else ''

                            # Days where every message was filtered out render
                            # as visually empty but still get a tooltip with
                            # the full-day total.
                            if day_data and day_data['total'] == 0:
                                html += f'<div class="day empty{extra}" data-date="{date_str}" onmouseenter="showTooltip(event, \'{date_str}\')" onmouseleave="hideTooltip()"'
                                html += click_attr
                                html += '>\n'
                                html += f'<div class="day-number">{day}</div>\n'
                                html += '</div>\n'
                            elif day_data:
                                # Build data attributes
                                groups_json = json.dumps(day_data['groups'])
                                prefixes_json = json.dumps(day_data['prefixes'])
                                lengths_json = json.dumps(day_data['lengths'])
                                group_lengths_json = json.dumps(day_data['group_lengths'])

                                html += f'<div class="day{extra}" data-date="{date_str}" data-groups=\'{groups_json}\' data-prefixes=\'{prefixes_json}\' data-lengths=\'{lengths_json}\' data-group-lengths=\'{group_lengths_json}\' data-e6b="{day_data["e6b_count"]}" data-total="{day_data["total"]}" onmouseenter="showTooltip(event, \'{date_str}\')" onmouseleave="hideTooltip()"{click_attr}>\n'
                                html += f'<div class="day-number">{day}</div>\n'
                                if day_data.get('violations'):
                                    html += '<div class="viol-badge"></div>\n'

                                # Group bars — one fixed slot per group. Groups 1–4
                                # are full-slot rectangles; Group 5 is a small square.
                                html += f'<div class="group-bars" style="grid-template-columns: {group_col_template};">\n'
                                for group in sorted([g for g in day_data['groups'].keys() if g is not None]):
                                    if group not in slot_index:
                                        continue
                                    gcolor = group_colors.get(group, group_colors[None])['bg']
                                    col = slot_index[group]
                                    cls = 'group-bar group5' if group == 5 else 'group-bar'
                                    html += f'<div class="{cls}" data-group="{group}" style="grid-column: {col}; background: {gcolor};"></div>\n'
                                html += '</div>\n'

                                html += '</div>\n'
                            else:
                                # No messages logged. The tier class in `extra`
                                # decides the look: comprehensive days stay boxed,
                                # unmonitored days are blank.
                                html += f'<div class="day empty{extra}"'
                                if is_confirmed or is_skymaster or is_fakemaster or vids:
                                    html += f' onmouseenter="showTooltip(event, \'{date_str}\')" onmouseleave="hideTooltip()" data-date="{date_str}"'
                                html += click_attr
                                html += '>\n'
                                html += f'<div class="day-number">{day}</div>\n'
                                html += '</div>\n'

            html += """
                    </div>
                </div>
"""

        html += """
            </div>
        </div>
"""

    # Add JavaScript
    html += """
        <script>
            function applyFilters() {
                const groupFilters = Array.from(document.querySelectorAll('.group-filter:checked')).map(cb => {
                    return cb.value === 'none' ? null : parseInt(cb.value);
                });

                const lengthFilters = new Set(
                    Array.from(document.querySelectorAll('.length-filter:checked')).map(cb => parseInt(cb.value))
                );

                // Check if all lengths / all groups are selected (the unfiltered
                // "show everything" state).
                const allLengthsSelected = document.querySelectorAll('.length-filter').length === lengthFilters.size;
                const allGroupsSelected = document.querySelectorAll('.group-filter').length === document.querySelectorAll('.group-filter:checked').length;

                const days = document.querySelectorAll('.day[data-date]');

                days.forEach(day => {
                    const groupLengths = JSON.parse(day.getAttribute('data-group-lengths'));

                    // Check if day has any messages that match BOTH a selected group AND a selected length
                    let hasMatch = false;
                    let matchingLengthsSet = new Set();

                    for (const key in groupLengths) {
                        const [groupStr, lengthStr] = key.split('_');
                        const group = groupStr === 'null' ? null : parseInt(groupStr);
                        const length = parseInt(lengthStr);

                        // Check if this combination matches our filters
                        if (groupFilters.includes(group) && lengthFilters.has(length)) {
                            hasMatch = true;
                            matchingLengthsSet.add(length);
                        }
                    }

                    // Only show if we have filters selected and found a match.
                    // The length match mode (toggle button) decides how multiple
                    // selected lengths combine:
                    //   ANY  — day has at least one of the selected lengths.
                    //   ALL  — day must contain EVERY selected length (e.g. 22 + 41
                    //          shows only days carrying both), within selected groups.
                    // When every length is selected, ALL would match almost nothing,
                    // so that case always falls back to ANY.
                    const hasFilters = groupFilters.length > 0 && lengthFilters.size > 0;
                    let shouldShow;
                    if (!hasFilters) {
                        shouldShow = false;
                    } else if (allLengthsSelected || lengthMatchMode === 'any') {
                        shouldShow = hasMatch;
                    } else {
                        shouldShow = matchingLengthsSet.size === lengthFilters.size;
                    }

                    // Comprehensively-monitored days (DTCP/DCRP video) whose only
                    // traffic is unclassified or otherwise unfilterable match
                    // nothing and would hide. In the unfiltered "show all" state
                    // keep them visible — they're monitored days, not empty ones.
                    if (!shouldShow && allGroupsSelected && allLengthsSelected && day.classList.contains('has-video')) {
                        shouldShow = true;
                    }

                    // No-monitoring days carry no messages and read as blank
                    // context, so they're never filter targets. Only the
                    // SKYMASTER/FAKEMASTER ones reach this loop (they carry a
                    // data-date for their tooltip); keep them at full opacity so
                    // they match the other blank no-monitoring days.
                    if (day.classList.contains('unmonitored')) {
                        shouldShow = true;
                    }

                    // Apply visibility
                    if (shouldShow) {
                        day.classList.remove('hidden');
                    } else {
                        day.classList.add('hidden');
                    }

                    // Apply multi-length highlighting (only if day has 2+ selected lengths in selected groups)
                    const hasMultipleLengths = !allLengthsSelected && matchingLengthsSet.size >= 2;
                    if (hasMultipleLengths && shouldShow) {
                        day.classList.add('multi-length');
                    } else {
                        day.classList.remove('multi-length');
                    }

                    // Hide the colour bars of unchecked groups so the calendar
                    // de-clutters as you drill in on specific groups.
                    day.querySelectorAll('.group-bar').forEach(bar => {
                        const g = bar.getAttribute('data-group');
                        const gval = g === 'none' ? null : parseInt(g);
                        bar.style.display = groupFilters.includes(gval) ? '' : 'none';
                    });
                });
            }

            // Length match mode: 'any' (union ∪) or 'all' (intersection ∩).
            let lengthMatchMode = 'any';

            function toggleLengthMode() {
                lengthMatchMode = (lengthMatchMode === 'all') ? 'any' : 'all';
                const btn = document.getElementById('length-mode-btn');
                btn.classList.toggle('all-mode', lengthMatchMode === 'all');
                const isAll = lengthMatchMode === 'all';
                btn.querySelector('.mode-sym').textContent = (isAll ? '∩' : '∪');
                btn.querySelector('.en').textContent = (isAll ? 'ALL' : 'ANY');
                btn.querySelector('.jp').textContent = (isAll ? 'すべて' : 'いずれか');
                applyFilters();
            }

            // SKYMASTER and FAKEMASTER annotations toggle together as one unit;
            // they cannot be enabled independently.
            function toggleViol() {
                const on = !document.body.classList.contains('show-viol');
                document.body.classList.toggle('show-viol', on);
                document.getElementById('toggle-viol').classList.toggle('active', on);
            }

            function toggleEvents() {
                const on = !document.body.classList.contains('show-sky');
                document.body.classList.toggle('show-sky', on);
                document.body.classList.toggle('show-fake', on);
                document.getElementById('toggle-sky').classList.toggle('active', on);
                document.getElementById('toggle-fake').classList.toggle('active', on);
            }

            function selectAllGroups() {
                document.querySelectorAll('.group-filter').forEach(cb => cb.checked = true);
                applyFilters();
            }

            function deselectAllGroups() {
                document.querySelectorAll('.group-filter').forEach(cb => cb.checked = false);
                applyFilters();
            }

            function selectAllLengths() {
                document.querySelectorAll('.length-filter').forEach(cb => cb.checked = true);
                applyFilters();
            }

            function deselectAllLengths() {
                document.querySelectorAll('.length-filter').forEach(cb => cb.checked = false);
                applyFilters();
            }

            function showTooltip(event, dateStr) {
                const [year, month, day] = dateStr.split('-');
                const data = (calendarData[year] || {})[dateStr];
                const isSkymaster = event.currentTarget.classList.contains('skymaster');
                const isFakemaster = event.currentTarget.classList.contains('fakemaster');
                const isPartial = event.currentTarget.classList.contains('partial');
                const isUnmonitored = event.currentTarget.classList.contains('unmonitored');

                const tooltip = document.getElementById('tooltip');
                const rect = event.currentTarget.getBoundingClientRect();

                const shortDate = dateStr.slice(2, 4) + dateStr.slice(5, 7) + dateStr.slice(8, 10);
                let html = `<h4>${shortDate}</h4>`;
                if (isSkymaster) {
                    html += `<div class="tooltip-section" style="color:#ff6060;"><strong>${t('SKYMASTER event', 'スカイマスター事象')}</strong></div>`;
                }
                if (isFakemaster) {
                    html += `<div class="tooltip-section" style="color:#ff8c1a;"><strong>${t('FAKEMASTER event', '偽物マスター事象')}</strong></div>`;
                }
                const vids = videoMap[dateStr];
                if (vids) {
                    let vh = '';
                    // A custom thumbnail (output/thumbs/YYMMDD.ext) overrides the
                    // YouTube CDN image for the day, matching the DTCP gallery.
                    const override = vids.thumb;
                    ['dtcp', 'dcrp'].forEach(src => {
                        const v = vids[src];
                        if (!v) return;
                        const thumb = override
                            ? override
                            : (v.id ? `https://i.ytimg.com/vi/${v.id}/hqdefault.jpg` : '');
                        vh += `<div class="vid-row">`;
                        vh += `<div class="vid-meta"><div class="vid-src">${src.toUpperCase()}</div><div class="vid-title">${escapeHtml(v.title)}</div></div>`;
                        if (thumb) {
                            vh += `<img class="vid-thumb" src="${thumb}" alt="">`;
                        }
                        vh += `</div>`;
                    });
                    html += `<div class="tooltip-section vid-section">${vh}</div>`;
                }
                if (isPartial) {
                    html += `<div class="tooltip-section" style="color:#888;font-size:0.78em;font-style:italic;">${t('Noncomprehensive monitoring', '非網羅的な監視')}</div>`;
                } else if (isUnmonitored) {
                    html += `<div class="tooltip-section" style="color:#666;font-size:0.78em;font-style:italic;">${t('Noncomprehensive monitoring', '非網羅的な監視')}</div>`;
                }
                if (data && data.violations && data.violations.length) {
                    const vrows = data.violations.map(v => `${v.time} — ${v.tail}`).join('<br>');
                    html += `<div class="tooltip-section" style="color:#ff4d4d;"><strong>! ${t('Format deviation — tail repeat', '形式逸脱 — 末尾反復')}</strong><br>${vrows}</div>`;
                }
                if (!data) {
                    if (confirmedZeroDates.has(dateStr)) {
                        html += `<div class="tooltip-section"><strong>${t('Total Messages:', '電文合計:')}</strong> 0</div>`;
                    } else {
                        html += `<div class="tooltip-section">${t('No messages in dataset.', 'データセットに電文なし。')}</div>`;
                    }
                    tooltip.innerHTML = html;
                    tooltip.classList.add('show');
                    positionTooltip(tooltip, rect);
                    return;
                }
                const totalAll = data.total_all ?? data.total;
                const e6bAll = data.e6b_count_all ?? data.e6b_count;
                html += `<div class="tooltip-section"><strong>${t('Total Messages:', '電文合計:')}</strong> ${totalAll}`;
                if (e6bAll > 0) {
                    html += `<div style="color:#777;font-size:0.78em;font-style:italic;margin-top:4px;">${e6bAll} ${t('broadcast by E6Bs', 'はE6Bによる送信')}</div>`;
                }
                html += `</div>`;

                // Hierarchical display: Group -> Lengths -> Prefixes
                const groupDetails = data.group_details || {};
                const groups = Object.entries(data.groups).sort((a, b) => {
                    const aKey = a[0] === 'null' ? -1 : parseInt(a[0]);
                    const bKey = b[0] === 'null' ? -1 : parseInt(b[0]);
                    return aKey - bKey;
                });

                groups.forEach(([group, count]) => {
                    const groupKey = group === 'null' ? null : parseInt(group);
                    const groupNameRaw = groupColors[groupKey]?.name || 'Unknown';
                    const groupName = groupNameRaw === 'Unknown' ? t('Unknown', '未分類') : groupNameRaw;
                    const color = groupColors[groupKey]?.bg || '#808080';

                    html += '<div class="tooltip-section">';
                    html += `<strong><span style="color: ${color};">■</span> ${groupName}:</strong> ${count} ${t('message(s)', '通')}`;

                    const details = groupDetails[groupKey];
                    const rows = [];
                    if (details && details.lengths) {
                        const lengths = Object.entries(details.lengths).sort((a, b) => parseInt(b[0]) - parseInt(a[0]));
                        rows.push([t('Lengths', '電文長'), lengths.map(([len, cnt]) => `${len}<span class="qty">[×${cnt}]</span>`).join(' ')]);
                    }
                    if (details && details.prefixes) {
                        const prefixes = Object.entries(details.prefixes).sort((a, b) => b[1] - a[1]);
                        const prefixList = prefixes.slice(0, 5).map(([prefix, cnt]) => `${prefix}<span class="qty">[×${cnt}]</span>`);
                        let prefixText = prefixList.join(' ');
                        if (prefixes.length > 5) prefixText += ` +${prefixes.length - 5} ${t('more', '他')}`;
                        rows.push([t('Prefixes', '接頭辞'), prefixText]);
                    }
                    if (rows.length) {
                        html += '<dl class="group-meta">';
                        rows.forEach(([label, value]) => {
                            html += `<dt>${label}</dt><dd>${value}</dd>`;
                        });
                        html += '</dl>';
                    }

                    html += '</div>';
                });

                tooltip.innerHTML = html;
                tooltip.classList.add('show');
                positionTooltip(tooltip, rect);
            }

            const isJP = () => document.body.classList.contains('show-jp');
            const t = (en, jp) => isJP() ? jp : en;

            function setLang(lang) {
                document.body.classList.toggle('show-jp', lang === 'jp');
                document.querySelectorAll('.lang-btn').forEach(btn => {
                    /* the button holds both labels; CSS shows the one to switch to */
                });
            }

            function escapeHtml(s) {
                return String(s).replace(/[&<>"']/g, c => ({
                    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
                }[c]));
            }

            function openDayVideo(dateStr) {
                const vids = videoMap[dateStr];
                if (!vids) return;
                const entry = vids.dtcp || vids.dcrp;
                if (entry && entry.url) {
                    window.open(entry.url, '_blank', 'noopener');
                }
            }

            function positionTooltip(tooltip, rect) {
                const tooltipRect = tooltip.getBoundingClientRect();
                let left = rect.left + window.scrollX + 10;
                let top = rect.top + window.scrollY + 10;
                if (left + tooltipRect.width > window.innerWidth + window.scrollX) {
                    left = rect.right + window.scrollX - tooltipRect.width - 10;
                }
                if (top + tooltipRect.height > window.innerHeight + window.scrollY) {
                    top = rect.top + window.scrollY - tooltipRect.height - 10;
                }
                if (left < window.scrollX) left = window.scrollX + 10;
                if (top < window.scrollY) top = window.scrollY + 10;
                tooltip.style.left = left + 'px';
                tooltip.style.top = top + 'px';
            }

            function hideTooltip() {
                document.getElementById('tooltip').classList.remove('show');
            }

            function showYear(year, pushUrl = true) {
                document.querySelectorAll('.year-section').forEach(section => {
                    section.classList.remove('active');
                });
                const section = document.querySelector(`.year-section[data-year="${year}"]`);
                if (section) section.classList.add('active');

                document.querySelectorAll('.year-tab').forEach(tab => {
                    tab.classList.toggle('active', tab.textContent.trim() === String(year));
                });

                if (pushUrl) {
                    const url = new URL(window.location);
                    url.search = `?${year}`;
                    history.replaceState(null, '', url);
                }
            }

            function initYearFromUrl() {
                const raw = window.location.search.replace(/^\\?/, '').trim();
                const year = parseInt(raw, 10);
                const validYears = Array.from(document.querySelectorAll('.year-section')).map(s => parseInt(s.dataset.year, 10));
                if (validYears.includes(year)) showYear(year, false);
            }
            initYearFromUrl();

            // Arrow-key navigation between year tabs (wraps around at edges)
            document.addEventListener('keydown', (e) => {
                if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
                const target = e.target;
                if (target && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.isContentEditable)) return;
                const years = Array.from(document.querySelectorAll('.year-section')).map(s => parseInt(s.dataset.year, 10)).sort((a, b) => a - b);
                if (!years.length) return;
                const active = document.querySelector('.year-section.active');
                const current = active ? parseInt(active.dataset.year, 10) : years[years.length - 1];
                const idx = years.indexOf(current);
                if (idx < 0) return;
                const step = e.key === 'ArrowLeft' ? -1 : 1;
                const next = (idx + step + years.length) % years.length;
                e.preventDefault();
                showYear(years[next]);
            });

            // j, n or e flips the language, as on the other EN/JP pages (day / night: analysis/calendar_day_mode.py).
            document.addEventListener('keydown', (e) => {
                if (e.defaultPrevented || e.repeat || e.isComposing || e.ctrlKey || e.metaKey || e.altKey) return;
                const t = e.target;
                if (t && (t.tagName === 'INPUT' || t.tagName === 'SELECT' || t.tagName === 'TEXTAREA' || t.isContentEditable)) return;
                if (!['j', 'n', 'e'].includes((e.key || '').toLowerCase())) return;
                e.preventDefault();
                setLang(document.body.classList.contains('show-jp') ? 'en' : 'jp');
            });

            // Initialize
            applyFilters();

            // Mobile sidebar toggle
            document.querySelector('.sidebar h2').addEventListener('click', function() {
                if (window.innerWidth <= 768) {
                    document.querySelector('.sidebar').classList.toggle('collapsed');
                }
            });

            // Start collapsed on mobile
            if (window.innerWidth <= 768) {
                document.querySelector('.sidebar').classList.add('collapsed');
            }

            // Handle resize
            window.addEventListener('resize', function() {
                if (window.innerWidth > 768) {
                    document.querySelector('.sidebar').classList.remove('collapsed');
                }
            });
        </script>

"""

    gen_date = datetime.now().strftime('%y%m%d')
    html += f'        <div class="gen-footer"><span class="en">Generated {gen_date}. Dataset is not comprehensive except for select periods.</span><span class="jp">生成日 {gen_date}。データセットは一部の期間を除き網羅的ではありません。</span></div>\n'

    html += """        </div>  <!-- main-content -->
    </div>  <!-- container -->
</body>
</html>
"""

    return html

def main():
    print("=" * 80)
    print("Generating HFGCS Messages Calendar (2022-2026)")
    print("Includes: All Groups 2-5")
    print("=" * 80)
    print()

    # Load data
    df = load_data()
    if df is None:
        return

    # Load group classifications
    groups_df = load_group_classifications()

    # Parse dates
    print("Parsing dates...")
    df['parsed_date'] = df['DATE'].apply(parse_date)
    df = df[df['parsed_date'].notna()]

    # '%' rows are day-marker sentinels, not messages: the logger writes one
    # row with PR/MESSAGE/Q = '%' for a watched day with nothing to log. A
    # NOTES field carrying the canonical zero-traffic claim ("NO MESSAGES
    # BROADCAST ..." / "nothing broadcast at all") certifies the day as
    # monitored with zero broadcasts; other sentinel notes ("at least one
    # message broadcast, I missed it", net check-ins) only mark the day and
    # certify nothing. The logger's uncertain entries (lowercase, trailing
    # '?') are deliberately not matched and likewise certify nothing.
    sentinel_mask = df['PR'].astype(str).str.strip() == '%'
    sentinels = df[sentinel_mask]
    df = df[~sentinel_mask]
    zero_claim = sentinels['NOTES'].astype(str).str.contains(
        'NO MESSAGES BROADCAST|nothing broadcast at all', na=False)
    confirmed_zero = set(sentinels.loc[zero_claim, 'parsed_date'])
    # A zero-claim contradicted by real logged traffic that day is a data
    # error — drop the claim and say so.
    contradicted = confirmed_zero & set(df['parsed_date'])
    for dt in sorted(contradicted):
        print(f"Warning: zero-traffic sentinel on {dt} contradicts logged messages — ignoring claim")
    confirmed_zero_dates = {dt.strftime('%Y-%m-%d') for dt in confirmed_zero - contradicted}
    print(f"Sentinel day-marker rows: {len(sentinels)} "
          f"({len(confirmed_zero_dates)} confirmed zero-traffic days)")

    # Get message lengths
    df['msg_length'] = df['MESSAGE'].apply(get_message_length)
    print(f"Total messages: {len(df)}")

    # Add year column
    df['year'] = df['parsed_date'].apply(lambda d: d.year)

    # Add group classification
    if groups_df is not None:
        df['group'] = df.apply(lambda row: get_message_group(row.get('PR', ''), row['year'], groups_df), axis=1)
    else:
        df['group'] = None

    # Pre-filter daily totals — Total Messages in the tooltip shows ALL messages
    # that were broadcast that day (incl. any dropped at load for quality).
    full_daily_totals = df.groupby('parsed_date').size().to_dict()
    full_daily_e6b = df[df['E6'].apply(is_e6b_broadcast)].groupby('parsed_date').size().to_dict()

    # Group 1 (routine 30-char traffic) is now a first-class group, rendered
    # and filterable like the others — no longer excluded.

    # Get all unique prefixes, groups, and lengths
    all_prefixes = sorted(df['PR'].dropna().unique())
    all_groups = sorted([int(g) for g in df['group'].unique() if pd.notna(g)])
    all_lengths = sorted([l for l in df['msg_length'].unique() if pd.notna(l)])

    print(f"Unique prefixes: {len(all_prefixes)}")
    print(f"Groups: {all_groups}")
    print(f"Unique message lengths: {len(all_lengths)}")
    print(f"Length range: {min(all_lengths)}-{max(all_lengths)} chars")
    print()

    # Organize by year
    year_data = {}
    for year in range(2022, 2027):
        year_df = df[df['year'] == year]
        year_data[year] = analyze_messages_by_day(year_df)

        # Attach full daily totals so the tooltip's "Total Messages" line
        # reflects the whole day's traffic, including anything dropped at load
        # for quality.
        for dt, day_data in year_data[year].items():
            day_data['total_all'] = int(full_daily_totals.get(dt, day_data['total']))
            day_data['e6b_count_all'] = int(full_daily_e6b.get(dt, day_data['e6b_count']))

        # Dates whose entire traffic was dropped at load still get a stub entry
        # so the tooltip can show Total Messages rather than "No messages logged".
        for dt, full_total in full_daily_totals.items():
            if dt.year != year or dt in year_data[year]:
                continue
            year_data[year][dt] = {
                'groups': {},
                'prefixes': {},
                'lengths': {},
                'group_lengths': {},
                'group_details': {},
                'e6b_count': 0,
                'e6b_count_all': int(full_daily_e6b.get(dt, 0)),
                'total': 0,
                'total_all': int(full_total),
                'messages': [],
            }

        print(f"Year {year}: {len(year_df)} messages across {len(year_data[year])} days")

        # Group breakdown
        group_counts = year_df['group'].value_counts()
        for group in sorted([g for g in group_counts.index if pd.notna(g)]):
            print(f"  Group {int(group)}: {group_counts[group]} messages")
        if pd.isna(group_counts.index).any():
            print(f"  Unclassified: {group_counts[pd.isna(group_counts.index)].sum()} messages")

        print()

    # Load overlay data: verified-monitoring dates (matches linegraph hatched
    # logic) and SKYMASTER event dates.
    video_map = load_video_map()
    skymaster_dates = load_skymaster_dates()
    fakemaster_dates = load_fakemaster_dates()

    # Generate HTML
    print("Generating HTML calendar...")
    html = generate_calendar_html(
        year_data, all_prefixes, all_groups, all_lengths,
        video_map, skymaster_dates, fakemaster_dates, confirmed_zero_dates,
    )

    # Save
    output_dir = Path("output")
    output_dir.mkdir(exist_ok=True)

    output_file = output_dir / "messages_calendar_2022_2026.html"
    with open(output_file, 'w', encoding='utf-8') as f:
        f.write(calendar_day_mode.apply(html))   # day mode, the button and A / D (analysis/calendar_day_mode.py)

    print("=" * 80)
    print(f"✅ Calendar saved to: {output_file}")
    print("=" * 80)

if __name__ == '__main__':
    main()