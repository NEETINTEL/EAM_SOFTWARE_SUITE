"""
Line Graph HTML Generator
Produces one interactive HTML page per month (Jan 2022 – Mar 2026)
with Chart.js-based bar charts and timeline scatter plots.

Intended for a general audience — includes annotations explaining
monitoring gaps and dataset context.
"""

import pandas as pd
import numpy as np
import os
import json
import re
from datetime import date, datetime, timedelta
from calendar import monthrange
from collections import OrderedDict

import eam_data

# ── paths ──────────────────────────────────────────────────────────────
OUTPUT_DIR = os.path.join(eam_data.OUTPUT_DIR, 'linegraph')

# ── group colours (same as matplotlib version) ─────────────────────────
GROUP_COLORS = {
    1: '#06b050',
    2: '#ed7d32',
    3: '#ffcc00',
    4: '#ff0467',
    5: '#9063cd',
    0: '#6e7681',  # Uncategorized
}

GROUP_NAMES = {
    1: 'Group 1', 2: 'Group 2', 3: 'Group 3',
    4: 'Group 4', 5: 'Group 5', 0: 'Uncategorized',
}

# ── months to generate ─────────────────────────────────────────────────
# Generate all 12 months for every year in this range (so Up/Down
# year-flipping always has a target). Months with no data render as
# empty "no monitoring" pages.
START_YEAR = 2022
END_YEAR = 2026


# =====================================================================
#  DATA LOADING
# =====================================================================

def load_data():
    """Load the main dataset and prefix-group assignments."""
    df = eam_data.read_log()
    df = df[['DATE', 'UTC', 'CALLSIGN', 'PR', 'Q', 'MESSAGE', 'E6', 'SET', 'SPECIFICATION']].copy()
    df.columns = ['Date', 'Time', 'Callsign', 'Prefix', 'Q', 'Message', 'E6', 'Set', 'Specification']

    # Parse datetimes
    if df['Date'].dtype == 'datetime64[ns]':
        df['Date_str'] = df['Date'].dt.strftime('%Y.%m.%d')
    else:
        df['Date_str'] = df['Date'].astype(str)

    def safe_time(t):
        if pd.isna(t):
            return '00:00'
        if hasattr(t, 'strftime'):
            return t.strftime('%H:%M:%S')
        return str(t)

    df['Time_str'] = df['Time'].apply(safe_time)
    df['DateTime_combined'] = df['Date_str'] + ' ' + df['Time_str']

    def parse_dt(s):
        for fmt in ('%Y.%m.%d %H:%M:%S', '%Y.%m.%d %H:%M'):
            try:
                return pd.to_datetime(s, format=fmt)
            except (ValueError, TypeError):
                continue
        return pd.NaT

    df['Datetime'] = df['DateTime_combined'].apply(parse_dt)
    df = df.dropna(subset=['Datetime']).copy()
    df['DateOnly'] = df['Datetime'].dt.date
    df['Year'] = df['Datetime'].dt.year
    df['Month'] = df['Datetime'].dt.month
    df['Hour'] = df['Datetime'].dt.hour
    df['Minute'] = df['Datetime'].dt.minute
    df['TimeMinutes'] = df['Hour'] * 60 + df['Minute']

    # Identify confirmed-quiet days (% entries) before filtering them out
    pct_mask = df['Q'].astype(str).str.contains('%', na=False)
    confirmed_quiet_days = set(df.loc[pct_mask, 'DateOnly'].unique())

    # Standard filtering: remove % / _ prefixes
    mask = (
        ~df['Prefix'].astype(str).str.contains('%', na=False)
        & (df['Prefix'].astype(str) != '_')
        & (df['Prefix'].astype(str) != '__')
    )
    df = df[mask].copy()

    # Drop temp cols
    df.drop(['Date_str', 'Time_str', 'DateTime_combined'], axis=1, errors='ignore', inplace=True)

    return df, confirmed_quiet_days


def load_groups():
    """Load prefix → group temporal assignments."""
    df_g = eam_data.read_groups()
    assignments = {}
    for _, row in df_g.iterrows():
        prefix = str(row['PREFIX']).strip()
        year = int(row['YEAR'])
        group = int(row['GROUP'])
        assignments.setdefault(prefix, []).append((year, group))
    for p in assignments:
        assignments[p].sort(key=lambda x: x[0])
    return assignments


# In Groups 1–4 prefixes are serial: one reigns at a time and a new prefix
# replacing it ends the incumbent's tenure. A prefix's broadcast dates cluster
# tightly during a reign (largest within-reign gap observed across G1–4: 38
# days) and are separated by many months when a rotated-out label is later
# reused (shortest real re-introduction: QL at 1032 days). So a quiet gap
# longer than this threshold marks a genuine tenure boundary — no PR_GROUPS
# bookkeeping needed to split re-introductions apart.
TENURE_GAP_DAYS = 90


def segment_tenures(dates):
    """Split a sorted list of broadcast dates into [(start, end), ...] tenures,
    cutting a new tenure wherever the prefix went quiet for more than
    TENURE_GAP_DAYS (i.e. another prefix took over its group in between)."""
    if not dates:
        return []
    tenures, cur = [], [dates[0]]
    for prev, d in zip(dates, dates[1:]):
        if (d - prev).days > TENURE_GAP_DAYS:
            tenures.append((cur[0], cur[-1]))
            cur = [d]
        else:
            cur.append(d)
    tenures.append((cur[0], cur[-1]))
    return tenures


def assign_groups(df, assignments):
    """Return a copy of ``df`` with a tenure-aware ``Group`` column.

    A PR_GROUPS row is an introduction marker — "as of year Y this label is
    group G". It forward-fills across a calendar edge INTO the reign it
    introduces (a label assigned in 2025 whose first broadcast is Jan 2026 is
    still that group — cf. OZ, NO).

    The serial-replacement model applies to **Groups 1–4 only**: there a row is
    CONSUMED by the reign it introduces, so once the prefix is replaced (a
    tenure gap > TENURE_GAP_DAYS) the spent assignment does not carry over — a
    rotated-out label reused later with no fresh row (QL: only a 2023 row) is
    Uncategorized (0) until a new row (re)assigns it, the membership counterpart
    of 'Uncategorized until assigned'.

    **Group 5 is not serial**: a G5 assignment is never consumed — it floods
    forward regardless of any apparent replacement and holds until the label is
    seen assigned to another group (e.g. FW, categorized G5 in 2025, stays G5
    when it returns in 2026).

    Rows are matched to tenures greedily in chronological order; group is taken
    as constant within a tenure (group changes in this corpus always coincide
    with a replacement gap, i.e. a tenure boundary)."""
    grp = pd.Series(0, index=df.index, dtype=int)
    for prefix, sub in df.groupby(df['Prefix'].astype(str)):
        rows = sorted(assignments.get(prefix, []))  # [(year, group), ...] asc
        if not rows:
            continue
        claimed_year = -1  # year of the last consumed G1–4 row
        for t_start, t_end in segment_tenures(sorted(sub['DateOnly'].unique())):
            # Most recent not-yet-consumed row introduced by this reign's end.
            applicable = [(y, g) for (y, g) in rows if claimed_year < y <= t_end.year]
            if not applicable:
                continue  # G1–4 re-introduction with no fresh row -> Uncategorized
            y, g = max(applicable)
            if g != 5:
                claimed_year = y  # consume it; a G5 label instead floods forward
            mask = (sub['DateOnly'] >= t_start) & (sub['DateOnly'] <= t_end)
            grp.loc[sub[mask].index] = g
    df = df.copy()
    df['Group'] = grp
    return df


def tenure_span(df, prefix, group, month_start, month_end):
    """First-seen, last-seen and message count for the single *tenure* (reign)
    of ``prefix`` within ``group`` that is active in [month_start, month_end].

    Membership (the ``Group`` column, from assign_groups) is already
    tenure-aware, but two tenures of the *same* group (QL: G3 in 2023 and again
    in 2026, both rows present) still need splitting for the span — so the
    prefix's in-group dates are clustered and the tenure holding this month's
    appearances is returned. Splitting is for Groups 1–4 only; a G5 label is not
    serially replaced, so its whole in-group extent is one span. (None, None, 0)
    if it never broadcast in-group."""
    pdata = df[(df['Prefix'] == prefix) & (df['Group'] == group)]
    dates = sorted(pdata['DateOnly'].unique())
    if not dates:
        return None, None, 0

    if group == 5:
        t_start, t_end = dates[0], dates[-1]
    else:
        tenures = segment_tenures(dates)
        in_month = [d for d in dates if month_start <= d <= month_end]
        anchor = in_month[0] if in_month else dates[-1]
        t_start, t_end = next((s, e) for (s, e) in tenures if s <= anchor <= e)

    msg_count = int(((pdata['DateOnly'] >= t_start) &
                     (pdata['DateOnly'] <= t_end)).sum())
    return t_start, t_end, msg_count


def compute_monitored_days(df):
    """
    Build a set of all dates that have at least one recorded message.
    This is the ground truth for monitoring coverage — if no messages
    were logged on a day, we assume no monitoring occurred.
    """
    return set(df['DateOnly'].unique())


def get_monitoring_gaps(monitored_days, month_start, month_end):
    """
    For a given month, find contiguous day-ranges with no logged messages.
    A gap of 1-2 days within an otherwise monitored stretch is tolerated
    (monitors may miss a quiet day). Gaps of 3+ consecutive unmonitored
    days are flagged.

    Returns list of (gap_start, gap_end) date tuples within the month.
    """
    total_days = (month_end - month_start).days + 1
    all_dates = [month_start + timedelta(days=i) for i in range(total_days)]

    # Mark each day as monitored or not
    has_data = [d in monitored_days for d in all_dates]

    # Find contiguous unmonitored stretches of 3+ days
    gaps = []
    gap_start_idx = None
    for i, monitored in enumerate(has_data):
        if not monitored:
            if gap_start_idx is None:
                gap_start_idx = i
        else:
            if gap_start_idx is not None:
                gap_len = i - gap_start_idx
                if gap_len >= 3:
                    gaps.append((all_dates[gap_start_idx], all_dates[i - 1]))
                gap_start_idx = None

    # Handle gap running to end of month
    if gap_start_idx is not None:
        gap_len = total_days - gap_start_idx
        if gap_len >= 3:
            gaps.append((all_dates[gap_start_idx], all_dates[-1]))

    return gaps


def get_month_coverage_level(monitored_days, month_start, month_end):
    """
    Classify the month's monitoring coverage based on actual data days:
    'full'    – >75% of days have data
    'partial' – 25-75% of days have data
    'sparse'  – <25% of days have data (but not zero)
    'none'    – zero days with data
    """
    total_days = (month_end - month_start).days + 1
    covered = sum(
        1 for i in range(total_days)
        if (month_start + timedelta(days=i)) in monitored_days
    )

    if covered == 0:
        return 'none'
    ratio = covered / total_days
    if ratio >= 0.75:
        return 'full'
    if ratio >= 0.25:
        return 'partial'
    return 'sparse'


# =====================================================================
#  CHART DATA PREPARATION
# =====================================================================

def prepare_bar_data(df_month, assignments, month_start, month_end):
    """
    Prepare stacked bar chart data: daily message counts by group.
    Returns (labels, datasets) where datasets is list of
    {label, data[], backgroundColor}.
    """
    total_days = (month_end - month_start).days + 1
    all_dates = [month_start + timedelta(days=i) for i in range(total_days)]
    labels = [d.strftime('%b %d') for d in all_dates]
    day_abbrs = [d.strftime('%a') for d in all_dates]

    # Assign groups
    if not df_month.empty:
        df_month = df_month.copy()
        # 'Group' is inherited from df (tenure-aware, set once by assign_groups).

    # Build per-group daily counts
    datasets = []
    for g in [1, 2, 3, 4, 5, 0]:
        if df_month.empty:
            counts = [0] * total_days
        else:
            g_data = df_month[df_month['Group'] == g]
            date_counts = g_data.groupby('DateOnly').size()
            counts = [int(date_counts.get(d, 0)) for d in all_dates]

        if sum(counts) == 0 and g == 0:
            continue  # skip empty uncategorized

        datasets.append({
            'label': GROUP_NAMES[g],
            'data': counts,
            'backgroundColor': GROUP_COLORS[g],
        })

    return labels, day_abbrs, datasets, all_dates


def prepare_scatter_data(df_month, assignments, month_start, month_end):
    """
    Prepare scatter plot data: each message as (timeMinutes, date_index, group).
    Y-axis shows every day of the month in a Mon-Sun weekly grid.
    Returns (date_labels, datasets, week_separators) where week_separators
    is a list of y-indices where a new week (Monday) begins.
    """
    total_days = (month_end - month_start).days + 1
    all_dates = [month_start + timedelta(days=i) for i in range(total_days)]
    date_to_idx = {d: i for i, d in enumerate(all_dates)}
    date_labels = [d.strftime('%y%m%d') + ' (' + d.strftime('%a').upper() + ')' for d in all_dates]

    # Find week boundaries: indices where Monday starts (for separator lines)
    week_separators = []
    for i, d in enumerate(all_dates):
        if d.weekday() == 0 and i > 0:  # Monday and not first day
            week_separators.append(i)

    datasets = []
    if not df_month.empty:
        df_month = df_month.copy()
        # 'Group' is inherited from df (tenure-aware, set once by assign_groups).

        for g in [1, 2, 3, 4, 5, 0]:
            g_data = df_month[df_month['Group'] == g]
            if g_data.empty:
                continue

            points = []
            for _, row in g_data.iterrows():
                if row['DateOnly'] in date_to_idx:
                    msg = str(row.get('Message', '') or '')
                    spec = str(row.get('Specification', '') or '').strip()
                    q = str(row.get('Q', '') or '').strip()
                    prefix6 = msg[:6] if len(msg) >= 6 else msg
                    char_count = len(msg)
                    # Recipient from directed messages (Q == '>')
                    recip = ''
                    if q == '>' and spec:
                        recip = spec.upper()
                    pt = {
                        'x': int(row['TimeMinutes']),
                        'y': date_to_idx[row['DateOnly']],
                        'p6': prefix6,
                        'cl': char_count,
                        'g': g,
                    }
                    if recip:
                        pt['rc'] = recip
                    if q == '\\':
                        pt['dq'] = 1
                    points.append(pt)

            datasets.append({
                'label': GROUP_NAMES[g],
                'data': points,
                'backgroundColor': GROUP_COLORS[g],
                'pointRadius': 3,
                'pointHoverRadius': 5,
            })

    return date_labels, datasets, week_separators


def prepare_prefixes_by_group(df_month, assignments):
    """Build a summary of which prefixes appear in each group this month."""
    if df_month.empty:
        return {}

    # 'Group' is inherited from df (tenure-aware, set once by assign_groups).
    result = {}
    for g in [1, 2, 3, 4, 5]:
        g_data = df_month[df_month['Group'] == g]
        if g_data.empty:
            continue
        prefix_counts = g_data.groupby('Prefix').size().sort_values(ascending=False)
        result[GROUP_NAMES[g]] = [
            {'prefix': p, 'count': int(c)}
            for p, c in prefix_counts.items()
        ]

    return result


def _extract_dates_from_title(title, keyword):
    """
    Extract all dates from a title after the keyword.
    Handles formats:
      KEYWORD YYMMDD
      KEYWORD YYMMDD + YYMMDD + ...
      KEYWORD YYMMDD ~ YYMMDD (inclusive range)
    Returns list of date key strings ('YYYY-MM-DD').
    """
    m = re.search(keyword + r'\s+(.*)', title)
    if not m:
        return []

    rest = m.group(1)
    codes = re.findall(r'\d{6}', rest)
    if not codes:
        return []

    # Check for tilde range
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

    # Otherwise each code is a separate date (handles + separator and single)
    dates = []
    for code in codes:
        try:
            dates.append(f'{2000 + int(code[:2])}-{int(code[2:4]):02d}-{int(code[4:6]):02d}')
        except (ValueError, IndexError):
            continue
    return dates


THUMB_EXTS = ('.jpg', '.jpeg', '.png', '.webp')


def _thumbs_dir():
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), 'output', 'thumbs')


def find_thumb_override(thumbs_dir, *names):
    """Return a site-relative thumbnail path if a local override file exists in
    output/thumbs/ for any of the given date names (named YYMMDD.ext), else None.
    Mirrors the DTCP gallery and messages calendar auxiliary-thumbnail system
    (eam_dtcp_gallery_.find_thumb_override / eam_messages_calendar_.find_thumb_override).
    The pages live in output/linegraph/, so the path is prefixed with '../'."""
    for name in names:
        for ext in THUMB_EXTS:
            if os.path.isfile(os.path.join(thumbs_dir, f'{name}{ext}')):
                return f'../thumbs/{name}{ext}'
    return None


def load_dtcp_entries():
    """
    Load DTCP (Daily TimeCard Playlist) data from JSONL file.
    Returns dict mapping date strings ('YYYY-MM-DD') to {url, title, id}.
    Handles multi-date titles (+ and ~ formats).
    """
    base = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'output', 'data')
    dtcp_path = os.path.join(base, 'dtcp_playlist_data.json')

    entries = {}
    try:
        with open(dtcp_path) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                obj = json.loads(line)
                title = obj.get('title', '')
                date_keys = _extract_dates_from_title(title, r'TIMECARD')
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
                for dk in date_keys:
                    if dk not in entries:
                        entries[dk] = entry
        print(f"Loaded {len(entries)} DTCP date entries")
    except FileNotFoundError:
        print("Warning: DTCP playlist data not found, skipping video annotations")
    except Exception as e:
        print(f"Warning: Error loading DTCP data: {e}")

    return entries


def load_dcrp_entries():
    """
    Load DCRP (Daily Clip Recording Playlist) data from JSONL file.
    Returns dict mapping date strings ('YYYY-MM-DD') to {url}.
    Handles multi-date titles (+ and ~ formats).
    """
    base = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'output', 'data')
    dcrp_path = os.path.join(base, 'dcrp_playlist_data.json')

    entries = {}
    try:
        with open(dcrp_path) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                obj = json.loads(line)
                title = obj.get('title', '')
                date_keys = _extract_dates_from_title(title, r'RECORDING[S]?')
                # Link into the series playlist, not the standalone video.
                url = obj.get('url', '')
                playlist_id = obj.get('playlist_id', '')
                playlist_index = obj.get('playlist_index', '')
                if url and playlist_id and playlist_index:
                    url = f"{url}&list={playlist_id}&index={playlist_index}"
                for dk in date_keys:
                    if dk not in entries:
                        entries[dk] = {'url': url, 'title': title}
        print(f"Loaded {len(entries)} DCRP date entries")
    except FileNotFoundError:
        print("Warning: DCRP playlist data not found")
    except Exception as e:
        print(f"Warning: Error loading DCRP data: {e}")

    return entries


def load_confirmed_monitored_dates(dtcp_entries, dcrp_entries):
    """
    Combine DTCP and DCRP date sets — these are the only days
    where we can confirm comprehensive monitoring occurred.
    Returns a set of date strings ('YYYY-MM-DD').
    """
    confirmed = set(dtcp_entries.keys()) | set(dcrp_entries.keys())
    print(f"Loaded {len(confirmed)} confirmed-monitored dates (DTCP+DCRP)")
    return confirmed


def get_dtcp_for_month(dtcp_entries, month_start, month_end):
    """Get DTCP entries for a given month.
    Returns list of {day_index, url, title}."""
    results = []
    thumbs_dir = _thumbs_dir()
    total_days = (month_end - month_start).days + 1
    for i in range(total_days):
        d = month_start + timedelta(days=i)
        key = d.strftime('%Y-%m-%d')
        if key in dtcp_entries:
            e = dtcp_entries[key]
            t = e.get('title', '').replace('HFGCS ', '').replace('EAM ', '')
            entry = {'day_index': i, 'url': e['url'], 'title': t}
            override = find_thumb_override(thumbs_dir, d.strftime('%y%m%d'))
            if override:
                entry['thumb'] = override
            results.append(entry)
    return results


def get_dcrp_for_month(dcrp_entries, month_start, month_end):
    """Get DCRP entries for a given month.
    Returns list of {day_index, url, title}."""
    results = []
    thumbs_dir = _thumbs_dir()
    total_days = (month_end - month_start).days + 1
    for i in range(total_days):
        d = month_start + timedelta(days=i)
        key = d.strftime('%Y-%m-%d')
        if key in dcrp_entries:
            e = dcrp_entries[key]
            t = e.get('title', '').replace('HFGCS ', '').replace('EAM ', '')
            entry = {'day_index': i, 'url': e['url'], 'title': t}
            override = find_thumb_override(thumbs_dir, d.strftime('%y%m%d'))
            if override:
                entry['thumb'] = override
            results.append(entry)
    return results


def prepare_force_data(df_month, month_start, month_end):
    """
    Identify days with FORCE-directed messages.
    Returns list of per-day entries: {day_index, forces: ['ALPHA FORCE', ...]}
    """
    if df_month.empty:
        return []

    total_days = (month_end - month_start).days + 1
    all_dates = [month_start + timedelta(days=i) for i in range(total_days)]

    force_mask = (
        (df_month['Q'].astype(str) == '>')
        & df_month['Specification'].astype(str).str.contains('FORCE', case=False, na=False)
    )
    df_force = df_month[force_mask]
    if df_force.empty:
        return []

    force_days = []
    for day_idx, d in enumerate(all_dates):
        day_rows = df_force[df_force['DateOnly'] == d]
        if day_rows.empty:
            continue

        all_forces = set()
        for spec in day_rows['Specification'].dropna():
            spec_str = str(spec).upper()
            matches = re.findall(r'(\b[A-Z]+)\s+FORCE\b', spec_str)
            for m in matches:
                if m not in ('FOR', 'THE'):
                    all_forces.add(m + ' FORCE')

        force_days.append({
            'day_index': day_idx,
            'forces': sorted(all_forces),
        })

    return force_days


def prepare_region_data(df_month, month_start, month_end):
    """
    Identify days with REGION-directed messages.
    Returns list of per-day entries: {day_index, specs: ['FOR REGION CHARLIE', ...]}
    Label text is the raw SPECIFICATION value (uppercased, deduplicated).
    """
    if df_month.empty:
        return []

    total_days = (month_end - month_start).days + 1
    all_dates = [month_start + timedelta(days=i) for i in range(total_days)]

    region_mask = (
        (df_month['Q'].astype(str) == '>')
        & df_month['Specification'].astype(str).str.contains('REGION', case=False, na=False)
    )
    df_region = df_month[region_mask]
    if df_region.empty:
        return []

    region_days = []
    for day_idx, d in enumerate(all_dates):
        day_rows = df_region[df_region['DateOnly'] == d]
        if day_rows.empty:
            continue

        specs = set()
        for spec in day_rows['Specification'].dropna():
            specs.add(str(spec).upper().strip())

        region_days.append({
            'day_index': day_idx,
            'specs': sorted(specs),
        })

    return region_days


def prepare_prefix_timeline(df, assignments, month_start, month_end):
    """
    Build prefix activity timeline data for the current month.
    For each prefix active this month, find the span of the single tenure
    (reign) it is serving this month — see tenure_span — then also show its
    activity window within this month.

    Returns list of {prefix, group, color, first_seen, last_seen,
                     month_first, month_last} sorted by group then prefix.
    """
    # Filter to this month
    df_month = df[(df['DateOnly'] >= month_start) & (df['DateOnly'] <= month_end)]
    if df_month.empty:
        return []

    prefixes_this_month = df_month['Prefix'].unique()
    timeline = []

    for prefix in prefixes_this_month:
        # Tenure-aware group of this prefix's messages this month (the 'Group'
        # column is set once by assign_groups). Uncategorized prefixes aren't
        # shown on the timeline — a newly-seen or rotated-out-then-reused label
        # sits here until it's assigned a group — so skip them early.
        month_data = df_month[df_month['Prefix'] == prefix]
        g = int(month_data['Group'].iloc[0])
        if g == 0:
            continue

        # Scope the prefix's history to the single tenure (reign) active this
        # month. Membership is already tenure-aware, but two same-group tenures
        # of one label (e.g. QL: Group 3 in 2023 and again in 2026, both rows
        # present) still need splitting so first/last-seen don't bridge the gap.
        first_seen, last_seen, total_msgs = tenure_span(
            df, str(prefix), g, month_start, month_end)
        if first_seen is None:
            continue

        # This month first/last (from actual data this month)
        month_first = month_data['DateOnly'].min()
        month_last = month_data['DateOnly'].max()

        # Compute exact active day indices this month (for cross-highlight)
        active_days = sorted(set(
            int((d - month_start).days) for d in month_data['DateOnly']
        ))

        # Clamp visual bar to full month if the tenure extends beyond it
        bar_first = month_first
        bar_last = month_last
        if first_seen < month_start:
            bar_first = month_start
        if last_seen > month_end:
            bar_last = month_end

        # Stats scoped to this tenure — span from first to last observation
        # (inclusive), since the prefix is in rotation even on days without
        # broadcasts.
        total_days_in_rotation = (last_seen - first_seen).days + 1

        timeline.append({
            'prefix': str(prefix),
            'group': g,
            'color': GROUP_COLORS[g],
            'groupName': GROUP_NAMES[g],
            'first_seen': first_seen.strftime('%y%m%d'),
            'last_seen': last_seen.strftime('%y%m%d'),
            'month_first': (bar_first - month_start).days,
            'month_last': (bar_last - month_start).days,
            'active_days': active_days,
            'msg_count': len(month_data),
            'total_days': total_days_in_rotation,
            'total_msgs': total_msgs,
        })

    # Exclude uncategorized (group 0) from timeline
    timeline = [t for t in timeline if t['group'] != 0]

    # Sort by group then by first appearance this month
    timeline.sort(key=lambda t: (t['group'], t['month_first']))
    return timeline


# =====================================================================
#  HTML GENERATION
# =====================================================================

def month_iter(start_y, start_m, end_y, end_m):
    """Yield (year, month) tuples."""
    y, m = start_y, start_m
    while (y, m) <= (end_y, end_m):
        yield y, m
        m += 1
        if m > 12:
            m = 1
            y += 1


def prev_month(y, m):
    if m == 1:
        return y - 1, 12
    return y, m - 1


def next_month(y, m):
    if m == 12:
        return y + 1, 1
    return y, m + 1


def month_filename(y, m):
    return f"{y}_{m:02d}.html"


def generate_annotation_html(monitored_days, confirmed_quiet_days, confirmed_monitored,
                             month_start, month_end, msg_count, coverage_level,
                             dtcp_day_indices, total_days_in_month):
    """Generate the monitoring annotation box HTML."""
    gaps = get_monitoring_gaps(monitored_days, month_start, month_end)
    total_days = (month_end - month_start).days + 1

    # Count confirmed-quiet days in this month
    quiet_in_month = sum(
        1 for i in range(total_days)
        if (month_start + timedelta(days=i)) in confirmed_quiet_days
    )
    quiet_note = ''
    if quiet_in_month > 0:
        quiet_note = (
            f' {quiet_in_month} day{"s" if quiet_in_month != 1 else ""} '
            f'this month had confirmed zero message traffic.'
        )

    # Count days with confirmed comprehensive monitoring (DTCP/DCRP)
    comp_days = sum(
        1 for i in range(total_days)
        if (month_start + timedelta(days=i)).strftime('%Y-%m-%d') in confirmed_monitored
    )
    # Confirmed-quiet days count as monitored: the day was watched,
    # zero traffic was certified.
    days_with_data = sum(
        1 for i in range(total_days)
        if (month_start + timedelta(days=i)) in monitored_days
        or (month_start + timedelta(days=i)) in confirmed_quiet_days
    )

    # DTCP coverage — "gold standard" if DTCP covers all or most data-days
    # Also gold for months with SET-10 definitive monitoring (editorial override)
    gold_overrides = {(2025, 7)}
    dtcp_count = len(dtcp_day_indices)
    is_gold = (
        (dtcp_count > 0 and days_with_data > 0 and dtcp_count >= days_with_data)
        or (month_start.year, month_start.month) in gold_overrides
    )

    if coverage_level == 'none':
        return f'''
        <details class="annotation annotation-none">
            <summary>
                <span class="annotation-icon">&#x26A0;</span>
                <strong>No monitoring</strong><span class="ann-extra"> data available for this month</span>
            </summary>
            <div class="annotation-detail">
                Monitoring was not active during this period.
                The network operates continuously; gaps in the data reflect
                gaps in monitoring coverage, not gaps in actual transmissions.
            </div>
        </details>'''

    # Gold standard note
    gold_note = ''
    is_override = (month_start.year, month_start.month) in gold_overrides
    if is_gold:
        if is_override:
            gold_note = 'Monitoring was comprehensive throughout this month.'
        else:
            gold_note = (
                f'All {dtcp_count} monitored days have DTCP timecards —'
                f' confirmed comprehensive monitoring throughout.'
            )

    # Summary label adjustments for gold standard
    # summary_short: shown always; summary_extra: hidden on mobile
    if is_gold and coverage_level == 'full':
        summary_short = 'Comprehensive monitoring'
        summary_extra = ' this month'
        icon = '&#x2B50;'
        css_class = 'annotation-gold'
    elif is_gold:
        summary_short = 'Comprehensive monitoring'
        summary_extra = ' for active period'
        icon = '&#x2B50;'
        css_class = 'annotation-gold'
    elif coverage_level == 'sparse':
        summary_short = 'Very limited monitoring'
        summary_extra = ' this month'
        icon = '&#x26A0;'
        css_class = 'annotation-sparse'
    elif coverage_level == 'partial':
        summary_short = 'Partial monitoring'
        summary_extra = ' coverage this month'
        icon = '&#x1F4CB;'
        css_class = 'annotation-partial'
    else:
        summary_short = 'Good monitoring'
        summary_extra = ' coverage this month'
        icon = '&#x2705;'
        css_class = 'annotation-full'

    # Build detail body
    detail_parts = []
    if is_gold:
        detail_parts.append(gold_note.strip())
        if gaps:
            gap_strs = [f"{g[0].strftime('%b %d')}–{g[1].strftime('%b %d')}" for g in gaps]
            detail_parts.append(f'Inactive periods: {"; ".join(gap_strs)}.')
    else:
        if comp_days > 0 and comp_days >= days_with_data:
            detail_parts.append(
                f'All {comp_days} monitored days have confirmed comprehensive'
                f' monitoring (DTCP/DCRP).'
            )
            if gaps:
                gap_strs = [f"{g[0].strftime('%b %d')}–{g[1].strftime('%b %d')}" for g in gaps]
                detail_parts.append(f'Inactive periods: {"; ".join(gap_strs)}.')
        elif comp_days > 0:
            detail_parts.append(
                f'{comp_days} of {days_with_data} monitored days have confirmed comprehensive'
                f' monitoring (DTCP/DCRP). Hatched days on the chart lack independent'
                f' verification — message counts may be incomplete.'
            )
            if gaps:
                gap_strs = [f"{g[0].strftime('%b %d')}–{g[1].strftime('%b %d')}" for g in gaps]
                label = 'Unmonitored periods' if coverage_level == 'sparse' else 'Gaps in monitoring'
                detail_parts.append(
                    f'{label}: {"; ".join(gap_strs)}.'
                    f' Days with zero messages logged do not necessarily indicate'
                    f' no message traffic.'
                )
        elif days_with_data > 0:
            detail_parts.append(
                f'No days this month have independently verified comprehensive monitoring.'
                f' All days are hatched on the chart to indicate message counts may be incomplete.'
            )
            if gaps:
                gap_strs = [f"{g[0].strftime('%b %d')}–{g[1].strftime('%b %d')}" for g in gaps]
                label = 'Unmonitored periods' if coverage_level == 'sparse' else 'Gaps in monitoring'
                detail_parts.append(
                    f'{label}: {"; ".join(gap_strs)}.'
                    f' Days with zero messages logged do not necessarily indicate'
                    f' no message traffic.'
                )
    if quiet_note:
        detail_parts.append(quiet_note.strip())

    detail_body = ' '.join(detail_parts)

    return f'''
    <details class="annotation {css_class}">
        <summary>
            <span class="annotation-icon">{icon}</span>
            <strong>{summary_short}</strong><span class="ann-extra">{summary_extra} — {msg_count} messages logged across {days_with_data} days</span>
        </summary>
        <div class="annotation-detail">
            {detail_body}
        </div>
    </details>'''


def generate_page_html(year, month, bar_labels, bar_day_abbrs, bar_datasets,
                       scatter_date_labels, scatter_datasets, week_separators,
                       all_dates,
                       prefix_groups, monitored_days, confirmed_quiet_days,
                       confirmed_monitored, msg_count, df_month,
                       has_prev, has_next, dtcp_day_indices, dcrp_day_indices,
                       prefix_timeline, force_days, region_days):
    """Generate a full HTML page for one month."""

    month_start = date(year, month, 1)
    month_end = date(year, month, monthrange(year, month)[1])
    month_name = month_start.strftime('%B %Y')
    total_days = (month_end - month_start).days + 1

    # Build annotation legend entries (sorted by day)
    all_directed = force_days + region_days
    all_directed.sort(key=lambda x: x['day_index'])
    # Build HTML legend and JS marker data (one entry per day, no grouping)
    ann_legend_html = ''
    ann_markers = []  # [{num, day_indices}] for JS
    # Build a set of day indices that have video (DTCP or DCRP)
    video_day_set = set()
    for e in dtcp_day_indices:
        video_day_set.add(e['day_index'])
    for e in dcrp_day_indices:
        video_day_set.add(e['day_index'])
    if all_directed:
        entries = []
        for i, ad in enumerate(all_directed):
            num = i + 1
            di = ad['day_index']
            if 'forces' in ad:
                lbl = 'FOR ' + ', '.join(ad['forces']) if ad['forces'] else 'FORCE DIRECTED'
            else:
                lbl = ', '.join(ad['specs']) if ad['specs'] else 'REGION DIRECTED'
            d = month_start + timedelta(days=di)
            date_str = d.strftime('%b %d').upper()
            has_video = di in video_day_set
            ann_markers.append({'num': num, 'day_indices': [di], 'hasVideo': has_video})
            video_cls = ' dl-has-video' if has_video else ''
            entries.append(
                f'<div class="dl-entry{video_cls}" data-ann="{num}" data-di="{di}">'
                f'<span class="dl-num">{num}</span>'
                f'<span class="dl-date">{date_str}</span>'
                f'<span class="dl-text">{lbl}</span>'
                f'</div>'
            )
        n_force = sum(1 for ad in all_directed if 'forces' in ad)
        n_region = sum(1 for ad in all_directed if 'specs' in ad)
        parts = []
        if n_force:
            parts.append(f'{n_force} FORCE message{"s" if n_force != 1 else ""}')
        if n_region:
            parts.append(f'{n_region} REGION message{"s" if n_region != 1 else ""}')
        default_summary = ' and '.join(parts)
        ann_legend_html = (
            f'<details class="directed-legend" id="annLegend">'
            f'<summary class="dl-summary">'
            f'<span class="dl-summary-text" id="annSummaryText">{default_summary}</span>'
            f'<span class="dl-expand-hint">&#x25B6;</span>'
            f'</summary>'
            f'<div class="dl-entries">'
            + '\n'.join(entries)
            + '</div></details>'
        )

    force_top_pad = 0
    bar_chart_height = 350

    coverage_level = get_month_coverage_level(monitored_days, month_start, month_end)
    annotation_html = generate_annotation_html(monitored_days, confirmed_quiet_days, confirmed_monitored, month_start, month_end, msg_count, coverage_level, dtcp_day_indices, total_days)
    # Build unconfirmed overlay: hatch days without DTCP/DCRP confirmation
    # Gold override months are fully confirmed (SET-10 definitive)
    gold_overrides = {(2025, 7)}
    if (year, month) in gold_overrides:
        unconfirmed_ranges = []
    else:
        # Find contiguous stretches of unconfirmed days
        unconfirmed_ranges = []
        run_start = None
        for i in range(total_days):
            d = (month_start + timedelta(days=i)).strftime('%Y-%m-%d')
            if d not in confirmed_monitored:
                if run_start is None:
                    run_start = i
            else:
                if run_start is not None:
                    unconfirmed_ranges.append({'start': run_start, 'end': i - 1})
                    run_start = None
        if run_start is not None:
            unconfirmed_ranges.append({'start': run_start, 'end': total_days - 1})

    # Navigation
    py, pm = prev_month(year, month)
    ny, nm = next_month(year, month)
    prev_href = month_filename(py, pm) if has_prev else ''
    next_href = month_filename(ny, nm) if has_next else ''
    prev_link = f'<a href="{prev_href}" class="nav-btn" id="navPrev">&larr; {date(py, pm, 1).strftime("%b %Y")}</a>' if has_prev else '<span class="nav-btn disabled">&larr;</span>'
    next_link = f'<a href="{next_href}" class="nav-btn" id="navNext">{date(ny, nm, 1).strftime("%b %Y")} &rarr;</a>' if has_next else '<span class="nav-btn disabled">&rarr;</span>'

    # Year navigation (Up/Down): same month, +/- one year, clamped to range
    def _in_range(y, m):
        return START_YEAR <= y <= END_YEAR
    prev_year_href = month_filename(year - 1, month) if _in_range(year - 1, month) else ''
    next_year_href = month_filename(year + 1, month) if _in_range(year + 1, month) else ''

    # Prefix group data for doughnut chart — per-prefix slices
    g_name_to_num = {'Group 1': 1, 'Group 2': 2, 'Group 3': 3, 'Group 4': 4, 'Group 5': 5, 'Uncategorized': 0}
    prefix_slices = []
    for gname, prefixes in prefix_groups.items():
        g_num = g_name_to_num[gname]
        color = GROUP_COLORS[g_num]
        n = len(prefixes)
        for i, p in enumerate(prefixes):
            prefix_slices.append({
                'prefix': p['prefix'],
                'group': gname,
                'color': color,
                'count': p['count'],
                'idx': i,        # index within group (for tint variation)
                'total': n,      # total prefixes in this group
            })
    prefix_group_json = json.dumps(prefix_slices)

    # Weekday × hour heatmap data (7 rows × 24 cols)
    dow_hour_grid = [[0] * 24 for _ in range(7)]  # Mon=0 .. Sun=6
    if not df_month.empty:
        for _, row in df_month.iterrows():
            dt = row['Datetime']
            dow_hour_grid[dt.weekday()][dt.hour] += 1
    dow_hour_json = json.dumps(dow_hour_grid)

    # Weekend shading indices
    weekend_indices = [i for i, d in enumerate(all_dates) if d.weekday() >= 5]

    # Prefix timeline HTML
    if prefix_timeline:
        timeline_rows = []
        for t in prefix_timeline:
            timeline_rows.append({
                'prefix': t['prefix'],
                'group': t['group'],
                'color': t['color'],
                'groupName': t['groupName'],
                'first_seen': t['first_seen'],
                'last_seen': t['last_seen'],
                'month_first': t['month_first'],
                'month_last': t['month_last'],
                'active_days': t['active_days'],
                'msg_count': t['msg_count'],
                'total_days': t['total_days'],
                'total_msgs': t['total_msgs'],
            })
        prefix_timeline_html = f'''
<div class="chart-section">
    <h2>Prefix Activity</h2>
    <div class="chart-wrapper" style="padding: 0.75rem 1rem;">
        <div id="prefixTimeline"></div>
    </div>
</div>'''
    else:
        timeline_rows = []
        prefix_timeline_html = ''

    return f'''<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Message Traffic — {month_name}</title>
<script src="https://cdn.jsdelivr.net/npm/chart.js@4"></script>
<style>
:root {{
    --bg: #01060b;
    --surface: #0d1117;
    --border: #222a35;
    --panel: #161b22;
    --div: #3a4452;
    --fg: #c9d1d9;
    --muted: #7d8590;
    --link: #58a6ff;
    --green: #06b050;
    --orange: #ed7d32;
    --yellow: #ffcc00;
    --pink: #ff0467;
    --purple: #9063cd;
    --gap-stripe: rgba(125, 133, 144, 0.07);
}}

* {{ margin: 0; padding: 0; box-sizing: border-box; }}

body {{
    font-family: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
    background: var(--bg);
    color: var(--fg);
    line-height: 1.5;
}}

.container {{
    max-width: 1100px;
    margin: 0 auto;
    padding: 1.5rem 1rem 3rem;
}}

/* Navigation */
.nav {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-bottom: 1rem;
    padding-bottom: 0.75rem;
    border-bottom: 1px solid var(--border);
}}
.nav-side {{
    flex: 1;
    min-width: 0;
}}
.nav-side-left {{ text-align: left; }}
.nav-side-right {{ text-align: right; }}
.nav-btn {{
    display: inline-block;
    color: var(--link);
    text-decoration: none;
    padding: 0.4rem 0.8rem;
    border: 1px solid var(--border);
    border-radius: 6px;
    font-size: 0.85rem;
    transition: background 0.15s;
}}
.nav-btn:hover {{ background: rgba(88,166,255,0.1); }}
.nav-btn.disabled {{
    color: var(--muted);
    border-color: transparent;
    pointer-events: none;
}}
.nav-index {{
    flex-shrink: 0;
    text-align: center;
    padding: 0 1rem;
}}
.nav-index a {{
    color: var(--muted);
    text-decoration: none;
    font-size: 0.8rem;
}}
.nav-index a:hover {{ color: var(--link); }}

h1 {{
    font-size: 1.5rem;
    font-weight: 600;
    margin: 1rem 0 0.5rem;
    text-align: center;
    color: #f0f6fc;
}}

/* Annotations (collapsible) */
.annotation {{
    border-radius: 8px;
    margin: 1rem 0;
    font-size: 0.88rem;
    line-height: 1.55;
    border: 1px solid;
}}
.annotation summary {{
    display: flex;
    align-items: center;
    gap: 0.5rem;
    padding: 0.65rem 1rem;
    cursor: pointer;
    list-style: none;
    user-select: none;
}}
.annotation summary::-webkit-details-marker {{ display: none; }}
.annotation summary::after {{
    content: '\u25B6';
    font-size: 0.55rem;
    margin-left: auto;
    color: var(--muted);
    opacity: 0.5;
    transition: transform 0.15s ease-in-out, opacity 0.2s;
}}
.annotation summary:hover::after {{
    opacity: 1;
}}
.annotation[open] summary::after {{
    transform: rotate(90deg);
}}
.annotation-icon {{
    font-size: 1.1rem;
    flex-shrink: 0;
}}
.annotation-detail {{
    padding: 0 1rem 0.75rem 2.6rem;
    color: var(--muted);
    font-size: 0.84rem;
    line-height: 1.55;
}}
.annotation-none {{
    background: rgba(248, 81, 73, 0.08);
    border-color: rgba(248, 81, 73, 0.25);
}}
.annotation-sparse {{
    background: rgba(219, 109, 40, 0.1);
    border-color: rgba(219, 109, 40, 0.3);
}}
.annotation-partial {{
    background: rgba(88, 166, 255, 0.08);
    border-color: rgba(88, 166, 255, 0.2);
}}
.annotation-full {{
    background: rgba(63, 185, 80, 0.07);
    border-color: rgba(63, 185, 80, 0.22);
}}
.annotation-gold {{
    background: rgba(227, 179, 65, 0.07);
    border-color: rgba(227, 179, 65, 0.3);
}}

.dot-tooltip {{
    display: none;
    position: absolute;
    background: var(--surface);
    border: 1px solid var(--border);
    color: var(--fg);
    font-family: 'SF Mono', 'Fira Code', 'Cascadia Code', 'JetBrains Mono', monospace;
    font-size: 0.72rem;
    padding: 0.35rem 0.5rem;
    border-radius: 4px;
    pointer-events: none;
    transform: translateX(-50%);
    z-index: 10;
    max-width: 220px;
    text-align: center;
}}
.dot-tooltip img {{
    display: block;
    width: 200px;
    height: auto;
    border-radius: 3px;
    margin-top: 0.25rem;
}}
.dot-tooltip .dot-title {{
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    max-width: 200px;
}}

.bar-tooltip {{
    display: none;
    position: absolute;
    background: var(--panel);
    border: 1px solid var(--div);
    box-shadow: 0 4px 14px rgba(0,0,0,0.5);
    color: var(--fg);
    font-family: 'SF Mono', 'Fira Code', 'Cascadia Code', 'JetBrains Mono', monospace;
    font-size: 0.72rem;
    padding: 0.4rem 0.55rem;
    border-radius: 4px;
    pointer-events: none;
    transform: translateX(-50%);
    z-index: 10;
    white-space: nowrap;
    line-height: 1.45;
}}
.bar-tooltip .bt-title {{
    font-weight: 600;
    margin-bottom: 0.25rem;
    color: var(--fg);
}}
.bar-tooltip .bt-row {{
    display: flex;
    align-items: center;
    gap: 0.4rem;
    flex-wrap: nowrap;
    white-space: nowrap;
}}
.bar-tooltip .bt-row.bt-bar-row {{
    flex-wrap: wrap;
}}
.bar-tooltip .bt-cell {{
    display: inline-flex;
    align-items: center;
    gap: 0.2rem;
}}
.bar-tooltip .bt-swatch {{
    display: inline-block;
    width: 8px;
    height: 8px;
    border-radius: 2px;
    flex-shrink: 0;
}}
.bar-tooltip .bt-faded {{
    opacity: 0.3;
}}
.bar-tooltip .bt-disregard {{
    opacity: 0.4;
    text-decoration: line-through;
}}
.bar-tooltip .bt-match {{
    border-top: 1px solid var(--border);
    margin-top: 0.25rem;
    padding-top: 0.2rem;
    font-size: 0.65rem;
    color: #7d8590;
    font-style: italic;
}}
.bar-tooltip .bt-total {{
    border-top: 1px solid var(--border);
    margin-top: 0.25rem;
    padding-top: 0.2rem;
    font-weight: 600;
}}
.bar-tooltip .bt-thumb {{
    margin-top: 0.35rem;
    position: relative;
}}
.bar-tooltip .bt-thumb img {{
    width: 160px;
    height: 90px;
    object-fit: cover;
    border-radius: 3px;
    display: block;
}}
.bar-tooltip .bt-thumb-label {{
    position: absolute;
    top: 3px;
    left: 3px;
    background: rgba(0,0,0,0.7);
    color: #fff;
    font-size: 0.6rem;
    padding: 1px 4px;
    border-radius: 2px;
    font-weight: 600;
}}

/* Chart containers */
.chart-section {{
    margin: 1.5rem 0;
}}
.chart-section h2 {{
    font-size: 1.05rem;
    font-weight: 600;
    margin-bottom: 0.6rem;
    color: var(--muted);
}}
.chart-wrapper {{
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 1rem;
    position: relative;
    overflow: visible;
}}
.chart-wrapper canvas {{
    width: 100% !important;
}}
.directed-legend {{
    background: rgba(255,255,255,0.03);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 0.5rem 0.75rem;
    margin-bottom: 0.5rem;
    font-family: 'SF Mono','Fira Code','Cascadia Code','JetBrains Mono',monospace;
    font-size: 0.72rem;
    line-height: 1.6;
}}
.directed-legend summary {{
    list-style: none;
    cursor: pointer;
    user-select: none;
}}
.directed-legend summary::-webkit-details-marker {{ display: none; }}
.dl-summary {{
    display: flex;
    align-items: center;
    gap: 0.5rem;
}}
.dl-summary-text {{
    color: var(--muted);
}}
.dl-expand-hint {{
    font-size: 0.55rem;
    color: var(--muted);
    opacity: 0.5;
    transition: transform 0.15s ease-in-out, opacity 0.2s;
}}
.directed-legend[open] .dl-expand-hint {{
    transform: rotate(90deg);
}}
.dl-summary:hover .dl-expand-hint {{
    opacity: 1;
}}
.dl-entries {{
    margin-top: 0.35rem;
}}
.dl-entry {{
    display: flex;
    align-items: baseline;
    gap: 0.4rem;
}}
.dl-num {{
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 16px;
    height: 16px;
    border-radius: 50%;
    background: rgba(210,153,34,0.9);
    color: #000;
    font-size: 0.6rem;
    font-weight: 700;
    flex-shrink: 0;
}}
.dl-date {{
    color: var(--muted);
    white-space: nowrap;
    min-width: 3.2rem;
}}
.dl-text {{
    color: #c9d1d9;
}}
.dl-entry {{
    padding: 2px 4px;
    border-radius: 4px;
    transition: background 0.15s;
}}
.dl-entry.dl-has-video {{
    cursor: pointer;
}}
.dl-entry.dl-has-video .dl-date,
.dl-entry.dl-has-video .dl-text {{
    text-decoration-color: transparent;
}}
.dl-entry.dl-has-video:hover,
.dl-entry.dl-highlight {{
    background: rgba(210,153,34,0.15);
}}
.dl-entry.dl-has-video:hover .dl-text,
.dl-entry.dl-highlight .dl-text {{
    color: #f0f6fc;
}}

/* Legend / summary row */
.legend-section {{
    margin: 1.25rem 0;
}}
.legend-section h2 {{
    font-size: 1.05rem;
    font-weight: 600;
    margin-bottom: 0.6rem;
    color: var(--muted);
}}
.heatmap-box {{
    padding: 0.6rem 0.6rem 0.5rem !important;
    height: 180px;
    position: relative;
}}
.heatmap-box canvas {{
    width: 100% !important;
    height: 100% !important;
    display: block;
}}
.legend-box {{
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 0.85rem 1rem;
    position: relative;
}}
.chart-tooltip {{
    display: none;
    position: fixed;
    background: var(--surface);
    border: 1px solid var(--border);
    color: var(--fg);
    font-family: 'SF Mono', 'Fira Code', 'Cascadia Code', 'JetBrains Mono', monospace;
    font-size: 0.72rem;
    padding: 0.4rem 0.55rem;
    border-radius: 4px;
    pointer-events: none;
    z-index: 1000;
    white-space: nowrap;
    line-height: 1.45;
}}
.chart-tooltip .chart-swatch {{
    display: inline-block;
    width: 8px;
    height: 8px;
    border-radius: 2px;
    margin-right: 3px;
    vertical-align: middle;
}}

/* Prefix timeline */
.timeline-caption {{
    font-size: 0.78rem;
    color: var(--muted);
    margin-top: 0.4rem;
    line-height: 1.4;
}}
.pt-row {{
    display: flex;
    align-items: center;
    margin-bottom: 2px;
    height: 22px;
    border-radius: 3px;
    transition: background 0.15s;
}}
.pt-label {{
    flex-shrink: 0;
    font-size: 0.72rem;
    font-weight: 600;
    font-family: 'SF Mono', 'Fira Code', monospace;
    text-align: right;
    padding-right: 6px;
    color: var(--fg);
    box-sizing: border-box;
}}
.pt-track {{
    position: relative;
    height: 14px;
    background: rgba(255,255,255,0.02);
    border-radius: 2px;
    flex-shrink: 0;
}}
.pt-bar {{
    position: absolute;
    top: 1px;
    height: 12px;
    border-radius: 2px;
    min-width: 3px;
}}
.pt-tooltip {{
    display: none;
    position: absolute;
    background: var(--surface);
    border: 1px solid var(--border);
    color: var(--fg);
    font-family: 'SF Mono', 'Fira Code', 'Cascadia Code', 'JetBrains Mono', monospace;
    font-size: 0.72rem;
    padding: 0.35rem 0.5rem;
    border-radius: 4px;
    pointer-events: none;
    z-index: 10;
    white-space: nowrap;
    line-height: 1.5;
}}
.pt-group-divider {{
    height: 1px;
    background: var(--border);
    margin: 4px 0;
}}

/* Responsive */
@media (max-width: 600px) {{
    .container {{ padding: 1rem 0.5rem 2rem; }}
    h1 {{ font-size: 1.2rem; }}
    .chart-wrapper {{ padding: 0.5rem; }}
    .pt-dates {{ display: none; }}
    .pt-label {{ width: 28px; font-size: 0.65rem; }}
    .ann-extra {{ display: none; }}
}}
</style>
</head>
<body>
<div class="container">

<nav class="nav">
    <div class="nav-side nav-side-left">{prev_link}</div>
    <div class="nav-index"><a href="index.html">All Months</a></div>
    <div class="nav-side nav-side-right">{next_link}</div>
</nav>

<h1>Message Traffic — {month_name}</h1>

{annotation_html}

<div class="chart-section">
    {ann_legend_html}
    <div class="chart-wrapper" style="height:{bar_chart_height}px;">
        <canvas id="barChart"></canvas>
    </div>
</div>

{prefix_timeline_html}

<div class="chart-section">
    <h2>Message Timeline</h2>
    <div class="chart-wrapper">
        <canvas id="scatterChart"></canvas>
    </div>
</div>

<div class="chart-section" id="dowHeatSection">
    <h2>Activity by Day &amp; Hour</h2>
    <div class="legend-box heatmap-box">
        <canvas id="dowHeatmap"></canvas>
    </div>
</div>

</div>

<script>
const barLabels = {json.dumps(bar_labels)};
const barDayAbbrs = {json.dumps(bar_day_abbrs)};
const barDatasets = {json.dumps(bar_datasets)};
const scatterDateLabels = {json.dumps(scatter_date_labels)};
const scatterDatasets = {json.dumps(scatter_datasets)};
const gapRanges = {json.dumps(unconfirmed_ranges)};
const weekendIndices = {json.dumps(weekend_indices)};
const dtcpEntries = {json.dumps(dtcp_day_indices)};
const dcrpEntries = {json.dumps(dcrp_day_indices)};
const dtcpDayIndices = dtcpEntries.map(e => e.day_index);
const dcrpDayIndices = dcrpEntries.map(e => e.day_index);
// Build URL lookup: day index → URL + title
const prefixTimeline = {json.dumps(timeline_rows)};
const totalDays = {total_days};
const weekSeparators = {json.dumps(week_separators)};
const forceDays = {json.dumps(force_days)};
const regionDays = {json.dumps(region_days)};
const annMarkers = {json.dumps(ann_markers)};

// ── Keyboard navigation ──
const prevYearHref = {json.dumps(prev_year_href)};
const nextYearHref = {json.dumps(next_year_href)};
document.addEventListener('keydown', function(e) {{
    if (e.target.tagName === 'INPUT' || e.target.tagName === 'SELECT' || e.target.tagName === 'TEXTAREA') return;
    if (e.key === 'ArrowLeft') {{
        const prev = document.getElementById('navPrev');
        if (prev) window.location.href = prev.href;
    }} else if (e.key === 'ArrowRight') {{
        const next = document.getElementById('navNext');
        if (next) window.location.href = next.href;
    }} else if (e.key === 'ArrowUp') {{
        e.preventDefault();
        if (prevYearHref) window.location.href = prevYearHref;
    }} else if (e.key === 'ArrowDown') {{
        e.preventDefault();
        if (nextYearHref) window.location.href = nextYearHref;
    }}
}});

// ── Prefix timeline rendering (aligned to bar chart) ──
let barChartInstance = null;
function renderPrefixTimeline() {{
    const container = document.getElementById('prefixTimeline');
    if (!container || prefixTimeline.length === 0) return;
    container.innerHTML = '';
    container.style.position = 'relative';

    // Tooltip for bar hover
    const ptTip = document.createElement('div');
    ptTip.className = 'pt-tooltip';
    container.appendChild(ptTip);

    // Get bar chart area bounds for alignment
    const canvas = document.getElementById('barChart');
    let areaLeft = 0, areaWidth = 0;
    if (barChartInstance && barChartInstance.chartArea) {{
        const ca = barChartInstance.chartArea;
        const cssWidth = canvas.width / (window.devicePixelRatio || 1);
        areaLeft = ca.left;
        areaWidth = ca.right - ca.left;
    }}

    let lastGroup = null;
    prefixTimeline.forEach(t => {{
        if (lastGroup !== null && t.groupName !== lastGroup) {{
            const divider = document.createElement('div');
            divider.className = 'pt-group-divider';
            container.appendChild(divider);
        }}
        lastGroup = t.groupName;

        const row = document.createElement('div');
        row.className = 'pt-row';

        // Label
        const label = document.createElement('div');
        label.className = 'pt-label';
        label.style.color = t.color;
        label.style.width = areaLeft + 'px';
        label.style.minWidth = areaLeft + 'px';
        label.textContent = t.prefix;

        // Track aligned exactly with chart area width
        const track = document.createElement('div');
        track.className = 'pt-track';
        track.style.width = areaWidth + 'px';
        track.style.minWidth = areaWidth + 'px';
        track.style.flex = 'none';

        const bar = document.createElement('div');
        bar.className = 'pt-bar';
        const leftPct = (t.month_first / totalDays) * 100;
        const widthPct = ((t.month_last - t.month_first + 1) / totalDays) * 100;
        bar.style.left = leftPct + '%';
        bar.style.width = Math.max(widthPct, 0.5) + '%';
        bar.style.background = t.color;
        bar.style.opacity = '0.75';

        track.appendChild(bar);

        // Hover anywhere on row → show tooltip + cross-highlight bar chart
        row.addEventListener('mouseenter', function() {{
            ptTip.innerHTML =
                '<strong style="color:' + t.color + '">' + t.prefix + '</strong> – '
                + t.first_seen + ' - ' + t.last_seen + '<br>'
                + '• ' + t.total_days + ' days in rotation<br>'
                + '• ' + t.total_msgs + ' messages broadcast';
            ptTip.style.display = 'block';
            highlightPrefixInChart(t.group, t.active_days);
            row.style.background = 'rgba(255,255,255,0.06)';
        }});
        row.addEventListener('mousemove', function(e) {{
            const cr = container.getBoundingClientRect();
            const tipW = ptTip.offsetWidth;
            let tipX = e.clientX - cr.left + 8;
            if (tipX + tipW > cr.width - 4) tipX = cr.width - tipW - 4;
            if (tipX < 4) tipX = 4;
            ptTip.style.left = tipX + 'px';
            ptTip.style.top = (e.clientY - cr.top - 10) + 'px';
        }});
        row.addEventListener('mouseleave', function() {{
            ptTip.style.display = 'none';
            clearPrefixHighlight();
            row.style.background = '';
        }});

        row.appendChild(label);
        row.appendChild(track);
        container.appendChild(row);
    }});
}}

// ── Prefix cross-highlight helpers ──
function highlightPrefixInChart(group, activeDays) {{
    if (!barChartInstance) return;
    const daySet = new Set(activeDays);
    const groupOrder = [1, 2, 3, 4, 5, 0];
    barChartInstance.data.datasets.forEach((ds, i) => {{
        const rgb = ds._baseRGB;
        if (!rgb) return;
        const dsGroup = groupOrder[i];
        const nBars = ds.data.length;
        const colors = [];
        for (let d = 0; d < nBars; d++) {{
            if (dsGroup === group && daySet.has(d)) {{
                colors.push('rgba(' + rgb[0] + ',' + rgb[1] + ',' + rgb[2] + ',1)');
            }} else {{
                colors.push('rgba(' + rgb[0] + ',' + rgb[1] + ',' + rgb[2] + ',0.15)');
            }}
        }}
        ds.backgroundColor = colors;
    }});
    barChartInstance.update('none');
}}

function clearPrefixHighlight() {{
    if (!barChartInstance) return;
    barChartInstance.data.datasets.forEach(ds => {{
        const rgb = ds._baseRGB;
        if (!rgb) return;
        ds.backgroundColor = 'rgba(' + rgb[0] + ',' + rgb[1] + ',' + rgb[2] + ',0.75)';
    }});
    barChartInstance.update('none');
}}

// Initial render after chart is ready
setTimeout(renderPrefixTimeline, 100);
// Re-render on resize to stay aligned
window.addEventListener('resize', function() {{
    clearTimeout(window._ptResizeTimer);
    window._ptResizeTimer = setTimeout(renderPrefixTimeline, 150);
}});

// ── Video day lookup ──
const videoDays = {{}};
function ytThumb(url) {{
    const m = url.match(/[?&]v=([^&]+)/);
    return m ? 'https://img.youtube.com/vi/' + m[1] + '/mqdefault.jpg' : '';
}}
// A local per-day thumbnail (output/thumbs/YYMMDD.ext) overrides the YouTube
// CDN image, matching the DTCP gallery and messages calendar.
dcrpEntries.forEach(e => {{
    if (!videoDays[e.day_index]) videoDays[e.day_index] = [];
    videoDays[e.day_index].push({{ url: e.url, type: 'dcrp', title: e.title || '', thumb: e.thumb || ytThumb(e.url) }});
}});
dtcpEntries.forEach(e => {{
    if (!videoDays[e.day_index]) videoDays[e.day_index] = [];
    videoDays[e.day_index].push({{ url: e.url, type: 'dtcp', title: e.title || '', thumb: e.thumb || ytThumb(e.url) }});
}});

// ── Comprehensive monitoring marker plugin (dots below bar chart) ──
const compMarkerPlugin = {{
    id: 'compMarkers',
    afterDraw(chart) {{
        if (dtcpDayIndices.length === 0 && dcrpDayIndices.length === 0) return;
        const {{ ctx, chartArea, scales }} = chart;
        if (!chartArea) return;
        const xScale = scales.x;
        if (!xScale) return;
        const y = chartArea.bottom + 6;
        const r = 2.5;
        ctx.save();
        // DCRP: white dots (draw first so DTCP overlaps if both)
        if (dcrpDayIndices.length > 0) {{
            ctx.fillStyle = 'rgba(201, 209, 217, 0.75)';
            dcrpDayIndices.forEach(idx => {{
                const x = xScale.getPixelForValue(idx);
                ctx.beginPath();
                ctx.arc(x, y, r, 0, Math.PI * 2);
                ctx.fill();
            }});
        }}
        // DTCP: pink dots
        if (dtcpDayIndices.length > 0) {{
            ctx.fillStyle = '#ff0467';
            dtcpDayIndices.forEach(idx => {{
                const x = xScale.getPixelForValue(idx);
                ctx.beginPath();
                ctx.arc(x, y, r, 0, Math.PI * 2);
                ctx.fill();
            }});
        }}
        ctx.restore();
    }}
}};

// ── Directed-message annotation plugin (numbered markers on bars) ──
const forceAnnotationPlugin = {{
    id: 'forceAnnotations',
    afterDraw(chart) {{
        if (!annMarkers || annMarkers.length === 0) return;
        const {{ ctx, chartArea, scales }} = chart;
        if (!chartArea) return;
        const xScale = scales.x;
        if (!xScale) return;

        ctx.save();
        const r = 6;
        const bgColor = 'rgba(210,153,34,0.9)';
        const hlColor = 'rgba(227,179,65,1)';
        const numFont = "bold 7px 'SF Mono','Fira Code','Cascadia Code','JetBrains Mono',monospace";
        const numColor = '#000';
        const stemColor = 'rgba(201,209,217,0.3)';
        const highlightNum = chart._annHighlight || 0;

        // Circle center Y: centered in the VISIBLE strip above the plot —
        // from the panel's inner top edge (wrapper padding included, since
        // the canvas edge itself is invisible) down to the top gridline
        const wrapPad = parseFloat(getComputedStyle(chart.canvas.parentElement).paddingTop) || 16;
        const cyFinal = (chartArea.top - wrapPad) / 2;
        // Ride up alongside the bars on initial load (same duration/easing
        // as the default bar animation), then hold at cyFinal
        if (!chart._annT0) chart._annT0 = performance.now();
        const tp = Math.min(1, (performance.now() - chart._annT0) / 1000);
        const cy = chartArea.bottom - (chartArea.bottom - cyFinal) * (1 - Math.pow(1 - tp, 4));

        // Group markers by day_index to detect collisions
        const byDay = {{}};
        annMarkers.forEach(mk => {{
            const di = mk.day_indices[0];
            if (!byDay[di]) byDay[di] = [];
            byDay[di].push(mk);
        }});

        // Compute X offset for same-day markers
        const offsets = new Map();
        const sp = r * 2 + 2;
        Object.values(byDay).forEach(group => {{
            const n = group.length;
            group.forEach((mk, i) => {{
                offsets.set(mk.num, (i - (n - 1) / 2) * sp);
            }});
        }});

        // Store positions for hit testing
        chart._annPositions = [];

        // Draw markers
        annMarkers.forEach(mk => {{
            const di = mk.day_indices[0];
            const barX = xScale.getPixelForValue(di) + offsets.get(mk.num);

            // Find this bar's top Y
            let barTopY = chartArea.bottom;
            for (let dsi = chart.data.datasets.length - 1; dsi >= 0; dsi--) {{
                const meta = chart.getDatasetMeta(dsi);
                if (!meta.visible || meta.hidden) continue;
                const bar = meta.data[di];
                if (bar) {{
                    const bY = bar.y != null ? bar.y : chartArea.bottom;
                    if (bY < barTopY) barTopY = bY;
                }}
            }}

            chart._annPositions.push({{ num: mk.num, x: barX, y: cy, r, di }});

            const isHl = mk.num === highlightNum;

            // Vertical stem from bar top to circle bottom
            ctx.strokeStyle = isHl ? 'rgba(227,179,65,0.55)' : stemColor;
            ctx.lineWidth = isHl ? 2 : 1;
            ctx.beginPath();
            ctx.moveTo(barX, barTopY);
            ctx.lineTo(barX, cy + r);
            ctx.stroke();

            // Glow ring if highlighted
            if (isHl) {{
                ctx.strokeStyle = hlColor;
                ctx.lineWidth = 2;
                ctx.beginPath();
                ctx.arc(barX, cy, r + 3, 0, Math.PI * 2);
                ctx.stroke();
            }}

            // Circle
            ctx.fillStyle = isHl ? hlColor : bgColor;
            ctx.beginPath();
            ctx.arc(barX, cy, r, 0, Math.PI * 2);
            ctx.fill();

            // Number
            ctx.fillStyle = numColor;
            ctx.font = numFont;
            ctx.textAlign = 'center';
            ctx.textBaseline = 'middle';
            ctx.fillText(String(mk.num), barX, cy);
        }});

        ctx.restore();
    }}
}};

// ── Gap overlay plugin ──
const gapOverlayPlugin = {{
    id: 'gapOverlay',
    beforeDraw(chart) {{
        const {{ ctx, chartArea, scales }} = chart;
        if (!chartArea) return;
        const xScale = scales.x;
        if (!xScale) return;

        ctx.save();
        gapRanges.forEach(gap => {{
            const x1 = xScale.getPixelForValue(gap.start - 0.5);
            const x2 = xScale.getPixelForValue(gap.end + 0.5);
            const left = Math.max(x1, chartArea.left);
            const right = Math.min(x2, chartArea.right);
            if (right > left) {{
                // Clip to gap region so hatching doesn't bleed
                ctx.save();
                ctx.beginPath();
                ctx.rect(left, chartArea.top, right - left, chartArea.bottom - chartArea.top);
                ctx.clip();

                // Tinted background
                ctx.fillStyle = 'rgba(125, 133, 144, 0.05)';
                ctx.fillRect(left, chartArea.top, right - left, chartArea.bottom - chartArea.top);

                // Hatching
                ctx.strokeStyle = 'rgba(125, 133, 144, 0.09)';
                ctx.lineWidth = 1;
                const step = 8;
                for (let i = -chartArea.height; i < right - left; i += step) {{
                    ctx.beginPath();
                    ctx.moveTo(left + i, chartArea.bottom);
                    ctx.lineTo(left + i + chartArea.height, chartArea.top);
                    ctx.stroke();
                }}
                ctx.restore();
            }}
        }});
        ctx.restore();
    }}
}};

// ── Weekend shading plugin ──
const weekendPlugin = {{
    id: 'weekendShading',
    beforeDraw(chart) {{
        const {{ ctx, chartArea, scales }} = chart;
        if (!chartArea) return;
        const xScale = scales.x;
        if (!xScale) return;

        ctx.save();
        ctx.fillStyle = 'rgba(125, 133, 144, 0.04)';
        weekendIndices.forEach(idx => {{
            const x1 = xScale.getPixelForValue(idx - 0.5);
            const x2 = xScale.getPixelForValue(idx + 0.5);
            const left = Math.max(x1, chartArea.left);
            const right = Math.min(x2, chartArea.right);
            if (right > left) {{
                ctx.fillRect(left, chartArea.top, right - left, chartArea.bottom - chartArea.top);
            }}
        }});
        ctx.restore();
    }}
}};

// ── Bar & Video Tooltips ──
const barChartWrap = document.getElementById('barChart').parentElement;
barChartWrap.style.position = 'relative';

const barTipEl = document.createElement('div');
barTipEl.className = 'bar-tooltip';
barChartWrap.appendChild(barTipEl);

const vidTipEl = document.createElement('div');
vidTipEl.className = 'dot-tooltip';
barChartWrap.appendChild(vidTipEl);

let vidTipActive = false;

function barTooltipHandler(context) {{
    const tooltip = context.tooltip;
    if (tooltip.opacity === 0) {{
        barTipEl.style.display = 'none';
        return;
    }}
    if (vidTipActive) return;
    const idx = tooltip.dataPoints[0].dataIndex;
    const abbrUp = barDayAbbrs[idx].substring(0, 3).toUpperCase();
    const dayPart = barLabels[idx].split(' ')[1];
    const monPart = barLabels[idx].split(' ')[0];
    const titleStr = monPart + ' ' + dayPart + ' (' + abbrUp + ')';
    let cells = '';
    let total = 0;
    const pad = v => v < 10 ? '0' + v : '' + v;
    tooltip.dataPoints.forEach((pt, pi) => {{
        const val = pt.parsed.y;
        total += val;
        // Groups 1-4 (indices 0-3): always show; Group 5 (index 4) + Uncategorized: only if non-zero
        if (pi >= 4 && val === 0) return;
        const rgb = pt.dataset._baseRGB;
        const swatchColor = rgb ? 'rgb(' + rgb[0] + ',' + rgb[1] + ',' + rgb[2] + ')' : pt.dataset.backgroundColor;
        const faded = val === 0 ? ' bt-faded' : '';
        cells += '<span class="bt-cell' + faded + '"><span class="bt-swatch" style="background:' + swatchColor + '"></span>' + pad(val) + '</span>';
    }});
    let thumbsHtml = '';
    const vids = videoDays[idx];
    if (vids) {{
        vids.forEach(v => {{
            const label = v.type === 'dtcp' ? 'DTCP' : 'DCRP';
            thumbsHtml += '<div class="bt-thumb"><img src="' + v.thumb + '" alt=""><span class="bt-thumb-label">' + label + '</span></div>';
        }});
    }}
    barTipEl.innerHTML = '<div class="bt-title">' + titleStr + '</div><div class="bt-row bt-bar-row">' + cells + '</div><div class="bt-total">TOTAL: ' + pad(total) + '</div>' + thumbsHtml;
    barTipEl.style.display = 'block';
    // Horizontal: clamp to viewport so tooltip doesn't clip or line-break
    const btW = barTipEl.offsetWidth;
    const bwRect = barChartWrap.getBoundingClientRect();
    const bvpW = document.documentElement.clientWidth;
    let btX = tooltip.caretX - btW / 2;
    const bAbsRight = bwRect.left + btX + btW;
    if (bAbsRight > bvpW - 4) btX -= (bAbsRight - (bvpW - 4));
    if (bwRect.left + btX < 4) btX = 4 - bwRect.left;
    barTipEl.style.left = btX + 'px';
    barTipEl.style.transform = 'none';

    // Position above the bar (and its annotation marker if present)
    const btH = barTipEl.offsetHeight;
    // Find the top of the stacked bar for this index
    let barTopY = barChartInstance.chartArea.bottom;
    for (let dsi = barChartInstance.data.datasets.length - 1; dsi >= 0; dsi--) {{
        const meta = barChartInstance.getDatasetMeta(dsi);
        if (!meta.visible || meta.hidden) continue;
        const bar = meta.data[idx];
        if (bar && bar.y != null && bar.y < barTopY) barTopY = bar.y;
    }}
    // If this bar has an annotation marker, clear above the marker circle
    let clearY = barTopY;
    const annPos = barChartInstance._annPositions;
    if (annPos) {{
        for (const ap of annPos) {{
            if (ap.di === idx) {{
                const markerTop = ap.y - ap.r - 3; // top of circle + glow ring
                if (markerTop < clearY) clearY = markerTop;
            }}
        }}
    }}
    const gap = 16;
    const btY = clearY - btH - gap;
    barTipEl.style.top = btY + 'px';
}}

// ── Bar Chart ──
{{
    const barCtx = document.getElementById('barChart').getContext('2d');
    barChartInstance = new Chart(barCtx, {{
        type: 'bar',
        data: {{
            labels: barLabels,
            datasets: barDatasets.map(ds => {{
                // Parse hex to rgba with default opacity
                const hex = ds.backgroundColor;
                const rr = parseInt(hex.slice(1,3),16);
                const gg = parseInt(hex.slice(3,5),16);
                const bb = parseInt(hex.slice(5,7),16);
                return {{
                    ...ds,
                    borderWidth: 0,
                    borderSkipped: false,
                    backgroundColor: 'rgba(' + rr + ',' + gg + ',' + bb + ',0.75)',
                    _baseRGB: [rr, gg, bb],
                }};
            }}),
        }},
        options: {{
            responsive: true,
            maintainAspectRatio: false,
            layout: {{ padding: {{ top: {36 if all_directed else 0}, bottom: 0, left: 0, right: 0 }} }},
            interaction: {{
                mode: 'index',
                intersect: false,
            }},
            plugins: {{
                legend: {{ display: false }},
                tooltip: {{ enabled: false, external: barTooltipHandler }},
            }},
            scales: {{
                x: {{
                    stacked: true,
                    grid: {{ color: 'rgba(34,42,53,0.6)' }},
                    ticks: {{
                        color: '#7d8590',
                        maxRotation: window.innerWidth < 600 ? 90 : 0,
                        minRotation: window.innerWidth < 600 ? 45 : 0,
                        autoSkip: false,
                        font: {{ size: window.innerWidth < 600 ? 7 : 9, family: "'SF Mono','Fira Code','Cascadia Code','JetBrains Mono',monospace" }},
                        callback: function(val, idx) {{
                            const day = barLabels[idx].split(' ')[1];
                            const abbr = barDayAbbrs[idx].substring(0,3).toUpperCase();
                            if (window.innerWidth < 600) return abbr + ' ' + day;
                            return [abbr, day];
                        }}
                    }},
                }},
                y: {{
                    stacked: true,
                    grid: {{ color: 'rgba(34,42,53,0.6)' }},
                    ticks: {{
                        color: '#7d8590',
                        font: {{ family: "'SF Mono','Fira Code','Cascadia Code','JetBrains Mono',monospace" }},
                    }},
                    beginAtZero: true,
                    suggestedMax: 2,
                    afterBuildTicks: function(axis) {{
                        axis.ticks = axis.ticks.filter(t => Number.isInteger(t.value));
                    }},
                }},
            }},
        }},
        plugins: [gapOverlayPlugin, weekendPlugin, compMarkerPlugin, forceAnnotationPlugin],
    }});

    // Click handler: clicking a bar on a video day opens the video
    const barCanvas = document.getElementById('barChart');
    barCanvas.addEventListener('click', function(evt) {{
        if (!barChartInstance || !barChartInstance.chartArea) return;
        const rect = barCanvas.getBoundingClientRect();
        const cx = evt.clientX - rect.left;
        const cy = evt.clientY - rect.top;
        const ca = barChartInstance.chartArea;
        if (cy < ca.top || cy > rect.height) return;
        const xScale = barChartInstance.scales.x;
        if (!xScale) return;
        // Find nearest day index
        let bestIdx = null, bestDist = Infinity;
        for (let i = 0; i < barLabels.length; i++) {{
            const dx = xScale.getPixelForValue(i);
            const dist = Math.abs(cx - dx);
            if (dist < bestDist) {{ bestDist = dist; bestIdx = i; }}
        }}
        if (bestIdx !== null && videoDays[bestIdx] && bestDist < 15) {{
            // Only respond to clicks on the actual bar area or dot/label area below chart
            const onDotArea = cy > ca.bottom;
            let onBar = false;
            if (!onDotArea) {{
                let barTop = ca.bottom;
                barChartInstance.data.datasets.forEach((ds, di) => {{
                    const meta = barChartInstance.getDatasetMeta(di);
                    if (meta.data[bestIdx]) barTop = Math.min(barTop, meta.data[bestIdx].y);
                }});
                onBar = cy >= barTop && cy <= ca.bottom;
            }}
            if (onBar || onDotArea) {{
                window.open(videoDays[bestIdx][0].url, '_blank');
            }}
        }}
    }});

    // Hover handler: hovering over dot row shows video tooltip
    barCanvas.addEventListener('mousemove', function(evt) {{
        if (!barChartInstance || !barChartInstance.chartArea) return;
        const rect = barCanvas.getBoundingClientRect();
        const cx = evt.clientX - rect.left;
        const cy = evt.clientY - rect.top;
        const ca = barChartInstance.chartArea;
        const dotY = ca.bottom + 6;
        if (Math.abs(cy - dotY) > 8) {{
            if (vidTipActive) {{
                vidTipActive = false;
                vidTipEl.style.display = 'none';
                barChartInstance.update('none');
            }}
            // In chart area: show pointer only if hovering over the actual bar
            if (cy >= ca.top && cy <= ca.bottom) {{
                const xScale = barChartInstance.scales.x;
                if (xScale) {{
                    let nearIdx = null, nearDist = Infinity;
                    for (let i = 0; i < barLabels.length; i++) {{
                        const dist = Math.abs(cx - xScale.getPixelForValue(i));
                        if (dist < nearDist) {{ nearDist = dist; nearIdx = i; }}
                    }}
                    if (nearIdx !== null && videoDays[nearIdx]) {{
                        let barTop = ca.bottom;
                        barChartInstance.data.datasets.forEach((ds, di) => {{
                            const meta = barChartInstance.getDatasetMeta(di);
                            if (meta.data[nearIdx]) barTop = Math.min(barTop, meta.data[nearIdx].y);
                        }});
                        barCanvas.style.cursor = (cy >= barTop) ? 'pointer' : 'default';
                    }} else {{
                        barCanvas.style.cursor = 'default';
                    }}
                }} else {{
                    barCanvas.style.cursor = 'default';
                }}
            }} else {{
                barCanvas.style.cursor = 'default';
            }}
            return;
        }}
        const xScale = barChartInstance.scales.x;
        if (!xScale) {{ barCanvas.style.cursor = 'default'; vidTipEl.style.display = 'none'; return; }}
        let bestIdx = null, bestDist = Infinity;
        for (const idx of Object.keys(videoDays)) {{
            const dx = xScale.getPixelForValue(parseInt(idx));
            const dist = Math.abs(cx - dx);
            if (dist < bestDist) {{ bestDist = dist; bestIdx = idx; }}
        }}
        if (bestIdx !== null && bestDist < 12) {{
            barCanvas.style.cursor = 'pointer';
            barTipEl.style.display = 'none';
            vidTipActive = true;
            const vids = videoDays[bestIdx];
            let tipHtml = '';
            vids.forEach(info => {{
                const label = info.type === 'dtcp' ? 'DTCP' : 'DCRP';
                tipHtml += '<div class="dot-title">' + (info.title || label) + '</div>';
                if (info.thumb) tipHtml += '<img src="' + info.thumb + '" alt="">';
            }});
            vidTipEl.innerHTML = tipHtml;
            vidTipEl.style.display = 'block';
            const dx = xScale.getPixelForValue(parseInt(bestIdx));
            vidTipEl.style.left = dx + 'px';
            vidTipEl.style.top = (ca.bottom + 18) + 'px';
        }} else {{
            vidTipActive = false;
            vidTipEl.style.display = 'none';
            barCanvas.style.cursor = 'default';
        }}
    }});
    barCanvas.addEventListener('mouseleave', function() {{
        vidTipActive = false;
        vidTipEl.style.display = 'none';
        // Clear chart marker highlight on leave
        if (barChartInstance._annHighlight) {{
            barChartInstance._annHighlight = 0;
            barChartInstance.draw();
        }}
        document.querySelectorAll('.dl-entry.dl-highlight').forEach(el => el.classList.remove('dl-highlight'));
        // Reset collapsed summary
        const _sumEl = document.getElementById('annSummaryText');
        if (_sumEl && _sumEl.dataset.default) _sumEl.textContent = _sumEl.dataset.default;
    }});

    // ── Annotation cross-highlight & click ──
    // Hit-test helper: find annotation marker under cursor
    function annHitTest(cx, cy) {{
        const positions = barChartInstance._annPositions;
        if (!positions) return null;
        const rect = barCanvas.getBoundingClientRect();
        const x = cx - rect.left;
        const y = cy - rect.top;
        for (const p of positions) {{
            const dx = x - p.x, dy = y - p.y;
            if (dx * dx + dy * dy <= (p.r + 4) * (p.r + 4)) return p;
        }}
        return null;
    }}

    // Chart hover → highlight legend entry + update collapsed summary
    const annSummaryEl = document.getElementById('annSummaryText');
    const annLegend = document.getElementById('annLegend');
    const annDefaultText = annSummaryEl ? annSummaryEl.textContent : '';
    if (annSummaryEl) annSummaryEl.dataset.default = annDefaultText;
    barCanvas.addEventListener('mousemove', function(evt) {{
        const hit = annHitTest(evt.clientX, evt.clientY);
        const num = hit ? hit.num : 0;
        if (barChartInstance._annHighlight !== num) {{
            barChartInstance._annHighlight = num;
            barChartInstance.draw();
            document.querySelectorAll('.dl-entry.dl-highlight').forEach(el => el.classList.remove('dl-highlight'));
            if (num) {{
                const row = document.querySelector('.dl-entry[data-ann="' + num + '"]');
                if (row) row.classList.add('dl-highlight');
                // Update collapsed summary with hovered annotation
                if (annSummaryEl && annLegend && !annLegend.open) {{
                    const d = row.querySelector('.dl-date');
                    const t = row.querySelector('.dl-text');
                    if (d && t) annSummaryEl.innerHTML =
                        '<span class="dl-num">' + num + '</span> '
                        + d.textContent + '  ' + t.textContent;
                }}
            }} else if (annSummaryEl) {{
                annSummaryEl.textContent = annDefaultText;
            }}
        }}
        if (hit && videoDays[hit.di]) barCanvas.style.cursor = 'pointer';
    }});

    // Chart click → open video
    barCanvas.addEventListener('click', function(evt) {{
        const hit = annHitTest(evt.clientX, evt.clientY);
        if (hit && videoDays[hit.di]) {{
            videoDays[hit.di].forEach(v => window.open(v.url, '_blank'));
        }}
    }});

    // Legend hover → highlight chart marker
    document.querySelectorAll('.dl-entry[data-ann]').forEach(el => {{
        el.addEventListener('mouseenter', function() {{
            const num = parseInt(this.getAttribute('data-ann'));
            barChartInstance._annHighlight = num;
            barChartInstance.draw();
        }});
        el.addEventListener('mouseleave', function() {{
            barChartInstance._annHighlight = 0;
            barChartInstance.draw();
            this.classList.remove('dl-highlight');
        }});
    }});

    // Legend click → open video
    document.querySelectorAll('.dl-entry.dl-has-video').forEach(el => {{
        el.addEventListener('click', function() {{
            const di = parseInt(this.getAttribute('data-di'));
            if (videoDays[di]) videoDays[di].forEach(v => window.open(v.url, '_blank'));
        }});
    }});
}}


// ── Scatter (Timeline) Chart ──
let scatterChartInstance = null;
{{
    const scatterEl = document.getElementById('scatterChart');
    const scatterWrap = scatterEl.parentElement;
    scatterWrap.style.position = 'relative';
    // Dynamic height: ~18px per day row, min 250
    const scatterHeight = Math.max(250, scatterDateLabels.length * 18 + 60);
    scatterWrap.style.height = scatterHeight + 'px';
    scatterEl.style.height = scatterHeight + 'px';

    const scatterTipEl = document.createElement('div');
    scatterTipEl.className = 'bar-tooltip';
    scatterWrap.appendChild(scatterTipEl);

    // Build p6 → list of matching point coords for cross-highlight
    const p6Map = {{}};
    scatterDatasets.forEach((ds, di) => {{
        ds.data.forEach((pt, pi) => {{
            if (pt.p6) {{
                if (!p6Map[pt.p6]) p6Map[pt.p6] = [];
                p6Map[pt.p6].push({{ di, pi }});
            }}
        }});
    }});

    let lastHighlightP6 = null;

    // Parse hex to "r,g,b" string for rgba usage
    function hexToRgb(hex) {{
        const r = parseInt(hex.slice(1,3),16);
        const g = parseInt(hex.slice(3,5),16);
        const b = parseInt(hex.slice(5,7),16);
        return r + ',' + g + ',' + b;
    }}

    // Days without a DTCP or DCRP recording get translucent dots
    const coveredDaySet = new Set([...dtcpDayIndices, ...dcrpDayIndices]);
    const noCoverageAlpha = 0.4;
    // Resting color for a point: disregarded > uncovered-day translucency > solid
    function restingDotColor(pt, baseHex, rgb) {{
        if (pt.dq) return 'rgba(' + rgb + ',0.35)';
        if (!coveredDaySet.has(pt.y)) return 'rgba(' + rgb + ',' + noCoverageAlpha + ')';
        return baseHex;
    }}

    function highlightMatchingDots(p6) {{
        if (!scatterChartInstance || p6 === lastHighlightP6) return;
        lastHighlightP6 = p6;
        const matches = p6 ? (p6Map[p6] || []) : [];
        const matchSet = new Set(matches.map(m => m.di + ':' + m.pi));
        const highlighting = p6 && matches.length > 1;
        scatterChartInstance.data.datasets.forEach((ds, di) => {{
            const baseHex = ds._baseColor || ds.backgroundColor;
            if (!ds._baseColor) ds._baseColor = baseHex;
            const rgb = hexToRgb(baseHex);
            const dqAlpha = 0.35;
            const dimAlpha = 0.25;
            if (!highlighting) {{
                // No highlight: full opacity, disregarded always faded
                ds.pointRadius = ds.data.map(() => 3);
                ds.pointBackgroundColor = ds.data.map(pt =>
                    restingDotColor(pt, baseHex, rgb)
                );
                ds.borderColor = ds.data.map(() => 'transparent');
                ds.borderWidth = ds.data.map(() => 0);
            }} else {{
                ds.pointRadius = ds.data.map((pt, pi) => matchSet.has(di + ':' + pi) ? 5 : 3);
                ds.pointBackgroundColor = ds.data.map((pt, pi) => {{
                    if (matchSet.has(di + ':' + pi)) return '#fff';
                    if (pt.dq) return 'rgba(' + rgb + ',' + dqAlpha * 0.6 + ')';
                    return 'rgba(' + rgb + ',' + dimAlpha + ')';
                }});
                ds.borderColor = ds.data.map((pt, pi) => matchSet.has(di + ':' + pi) ? baseHex : 'transparent');
                ds.borderWidth = ds.data.map((pt, pi) => matchSet.has(di + ':' + pi) ? 2.5 : 0);
            }}
        }});
        scatterChartInstance.update('none');
    }}

    function scatterTooltipHandler(context) {{
        const tooltip = context.tooltip;
        if (tooltip.opacity === 0 || !tooltip.dataPoints || !tooltip.dataPoints.length) {{
            scatterTipEl.style.display = 'none';
            highlightMatchingDots(null);
            return;
        }}
        let lines = '';
        let firstP6 = null;
        tooltip.dataPoints.forEach(pt => {{
            const raw = pt.raw || {{}};
            const h = Math.floor(pt.parsed.x / 60);
            const m = pt.parsed.x % 60;
            const timeStr = String(h).padStart(2,'0') + ':' + String(m).padStart(2,'0');
            const dateLabel = scatterDateLabels[pt.parsed.y] || '';
            const dateCode = dateLabel.split(' ')[0];
            const p6 = raw.p6 || '';
            if (!firstP6 && p6) firstP6 = p6;
            const cl = raw.cl || 0;
            const g = raw.g;
            const isStd = (cl === 30 && (g === 1 || g === 2));
            let detail = p6;
            if (raw.rc) {{
                detail += ' > ' + raw.rc;
            }} else if (!isStd && cl > 0) {{
                detail += ' [' + cl + ' CHAR]';
            }}
            const dqCls = raw.dq ? ' bt-disregard' : '';
            lines += '<div class="bt-row' + dqCls + '"><span class="bt-swatch" style="background:' + pt.dataset.backgroundColor + '"></span>'
                + dateCode + ' ' + timeStr + ' UTC – ' + detail + '</div>';
        }});
        const matchCount = firstP6 ? (p6Map[firstP6] || []).length : 0;
        let matchNote = '';
        if (firstP6 && matchCount > 1) {{
            matchNote = '<div class="bt-match">' + firstP6 + ' broadcast ' + matchCount + ' times</div>';
        }}
        scatterTipEl.innerHTML = lines + matchNote;
        scatterTipEl.style.display = 'block';
        // Horizontal: clamp to viewport so tooltip doesn't clip or line-break
        const tipW = scatterTipEl.offsetWidth;
        const wrapRect = scatterWrap.getBoundingClientRect();
        const vpW = document.documentElement.clientWidth;
        let tipX = tooltip.caretX - tipW / 2;
        // Convert to viewport coords, clamp, then convert back to wrapper-relative
        const absLeft = wrapRect.left + tipX;
        const absRight = absLeft + tipW;
        if (absRight > vpW - 4) tipX -= (absRight - (vpW - 4));
        if (wrapRect.left + tipX < 4) tipX = 4 - wrapRect.left;
        scatterTipEl.style.left = tipX + 'px';
        scatterTipEl.style.transform = 'none';
        // Vertical: above the dot with buffer; flip below if constrained
        const tipH = scatterTipEl.offsetHeight;
        const gapAbove = 16;
        const gapBelow = 24;
        const above = tooltip.caretY - tipH - gapAbove;
        if (above >= 0) {{
            scatterTipEl.style.top = above + 'px';
        }} else {{
            scatterTipEl.style.top = (tooltip.caretY + gapBelow) + 'px';
        }}
        highlightMatchingDots(firstP6);
    }}

    // Unmonitored-day row rules: near-invisible at rest; hovering a row
    // reveals its rule (still fainter than a monitored day's solid rule)
    let hoveredRuleRow = null;
    const uncoveredRulePlugin = {{
        id: 'uncoveredRules',
        beforeDatasetsDraw(chart) {{
            const yScale = chart.scales.y;
            const area = chart.chartArea;
            if (!yScale || !area) return;
            const ctx = chart.ctx;
            ctx.save();
            ctx.lineWidth = 1;
            for (let i = 0; i < scatterDateLabels.length; i++) {{
                if (coveredDaySet.has(i)) continue;
                ctx.strokeStyle = (i === hoveredRuleRow)
                    ? 'rgba(34,42,53,0.4)' : 'rgba(34,42,53,0.1)';
                const y = Math.round(yScale.getPixelForValue(i)) + 0.5;
                ctx.beginPath();
                ctx.moveTo(area.left, y);
                ctx.lineTo(area.right, y);
                ctx.stroke();
            }}
            ctx.restore();
        }}
    }};

    if (scatterDatasets.length > 0) {{
        // Set initial per-point colors: disregarded dots start faded
        scatterDatasets.forEach(ds => {{
            const hex = ds.backgroundColor;
            const rgb = hexToRgb(hex);
            ds.pointBackgroundColor = ds.data.map(pt =>
                restingDotColor(pt, hex, rgb)
            );
        }});
        const scatterCtx = scatterEl.getContext('2d');
        scatterChartInstance = new Chart(scatterCtx, {{
            type: 'scatter',
            data: {{ datasets: scatterDatasets }},
            options: {{
                responsive: true,
                maintainAspectRatio: false,
                plugins: {{
                    legend: {{ display: false }},
                    tooltip: {{ enabled: false, external: scatterTooltipHandler }},
                }},
                scales: {{
                    x: {{
                        min: 0,
                        max: 1440,
                        grid: {{ color: 'rgba(34,42,53,0.65)' }},
                        ticks: {{
                            color: '#7d8590',
                            stepSize: 60,
                            font: {{ size: 9, family: "'SF Mono','Fira Code','Cascadia Code','JetBrains Mono',monospace" }},
                            callback: function(val) {{
                                return String(Math.floor(val / 60)).padStart(2, '0') + ':00';
                            }}
                        }},
                    }},
                    y: {{
                        reverse: true,
                        min: 0,
                        max: scatterDateLabels.length - 1,
                        offset: true,
                        // Row rule encodes coverage: solid = comprehensively
                        // monitored day; unmonitored rows are drawn by
                        // uncoveredRulePlugin (near-invisible, revealed on hover)
                        grid: {{
                            color: function(ctx) {{
                                if (!ctx.tick) return 'transparent';
                                return coveredDaySet.has(ctx.tick.value) ? '#222a35' : 'transparent';
                            }}
                        }},
                        ticks: {{
                            autoSkip: false,
                            color: function(ctx) {{
                                const label = scatterDateLabels[ctx.tick.value] || '';
                                if (label.includes('(SAT)') || label.includes('(SUN)')) return '#546170';
                                return '#7d8590';
                            }},
                            font: {{ size: 10, family: "'SF Mono','Fira Code','Cascadia Code','JetBrains Mono',monospace" }},
                            stepSize: 1,
                            callback: function(val) {{
                                if (val < 0 || val >= scatterDateLabels.length) return '';
                                return scatterDateLabels[val] || '';
                            }}
                        }},
                    }},
                }},
            }},
            plugins: [uncoveredRulePlugin],
        }});

        scatterEl.addEventListener('mousemove', function(e) {{
            if (!scatterChartInstance) return;
            const area = scatterChartInstance.chartArea;
            const yScale = scatterChartInstance.scales.y;
            if (!area || !yScale) return;
            const rect = scatterEl.getBoundingClientRect();
            const mx = e.clientX - rect.left;
            const my = e.clientY - rect.top;
            let row = null;
            if (mx >= area.left && mx <= area.right && my >= area.top && my <= area.bottom) {{
                const v = Math.round(yScale.getValueForPixel(my));
                if (v >= 0 && v < scatterDateLabels.length && !coveredDaySet.has(v)) row = v;
            }}
            if (row !== hoveredRuleRow) {{
                hoveredRuleRow = row;
                scatterChartInstance.update('none');
            }}
        }});
        scatterEl.addEventListener('mouseleave', function() {{
            if (hoveredRuleRow !== null) {{
                hoveredRuleRow = null;
                if (scatterChartInstance) scatterChartInstance.update('none');
            }}
        }});
    }} else {{
        scatterEl.parentElement.innerHTML =
            '<p style="color: #7d8590; text-align: center; padding: 3rem 0;">No message data for this month.</p>';
    }}
}}



// ── Weekday × Hour Heatmap ──
(function() {{
    const grid = {dow_hour_json};  // 7 rows (Mon..Sun) × 24 cols (00..23)
    const canvas = document.getElementById('dowHeatmap');
    if (!canvas) return;

    const maxVal = Math.max(1, ...grid.flat());
    if (grid.flat().every(function(v) {{ return v === 0; }})) {{
        const sec = canvas.closest('.chart-section');
        if (sec) sec.style.display = 'none';
        return;
    }}
    const dayLabels = ['MON','TUE','WED','THU','FRI','SAT','SUN'];
    const monoFont = "'SF Mono','Fira Code','Cascadia Code','JetBrains Mono',monospace";

    function draw() {{
        const dpr = window.devicePixelRatio || 1;
        const rect = canvas.parentElement.getBoundingClientRect();
        const W = rect.width;
        const H = rect.height;

        // Layout metrics
        const labelW = 28;     // left labels
        const labelH = 14;     // bottom hour labels
        const topPad = 2;
        const gridW = W - labelW - 4;
        const cellW = gridW / 24;
        const cellH = (H - labelH - topPad - 4) / 7;
        const gridH = cellH * 7;

        canvas.width = W * dpr;
        canvas.height = H * dpr;
        canvas.style.width = W + 'px';
        canvas.style.height = H + 'px';

        const ctx = canvas.getContext('2d');
        ctx.scale(dpr, dpr);
        ctx.clearRect(0, 0, W, H);

        // Draw cells
        for (let d = 0; d < 7; d++) {{
            for (let h = 0; h < 24; h++) {{
                const v = grid[d][h];
                const t = v / maxVal;
                const x = labelW + h * cellW;
                const y = topPad + d * cellH;

                // Color: dark bg → green glow
                if (v === 0) {{
                    ctx.fillStyle = 'rgba(125,133,144,0.05)';
                }} else {{
                    const alpha = 0.15 + t * 0.7;
                    const lightness = 35 + t * 20;
                    ctx.fillStyle = 'hsla(145, 70%, ' + lightness + '%, ' + alpha + ')';
                }}
                ctx.fillRect(x + 0.5, y + 0.5, cellW - 1, cellH - 1);
            }}
        }}

        // Day labels
        ctx.fillStyle = '#7d8590';
        ctx.font = '0.55rem ' + monoFont;
        ctx.textAlign = 'right';
        ctx.textBaseline = 'middle';
        for (let d = 0; d < 7; d++) {{
            ctx.fillText(dayLabels[d], labelW - 4, topPad + d * cellH + cellH / 2);
        }}

        // Hour labels (every 3h)
        ctx.textAlign = 'center';
        ctx.textBaseline = 'top';
        for (let h = 0; h < 24; h += 3) {{
            const x = labelW + h * cellW + cellW / 2;
            ctx.fillText(String(h).padStart(2, '0'), x, topPad + gridH + 3);
        }}
    }}

    draw();

    // Tooltip on hover
    let heatTipEl = null;
    canvas.addEventListener('mousemove', function(e) {{
        const rect = canvas.getBoundingClientRect();
        const dpr = window.devicePixelRatio || 1;
        const mx = e.clientX - rect.left;
        const my = e.clientY - rect.top;

        const labelW = 28, topPad = 2;
        const gridW = rect.width - labelW - 4;
        const cellW = gridW / 24;
        const cellH = Math.max(12, Math.min(20, (rect.height - 14 - topPad) / 7));

        const col = Math.floor((mx - labelW) / cellW);
        const row = Math.floor((my - topPad) / cellH);

        if (col < 0 || col >= 24 || row < 0 || row >= 7) {{
            if (heatTipEl) heatTipEl.style.display = 'none';
            return;
        }}

        if (!heatTipEl) {{
            heatTipEl = document.createElement('div');
            heatTipEl.className = 'chart-tooltip';
            document.body.appendChild(heatTipEl);
        }}

        const v = grid[row][col];
        const hEnd = (col + 1) % 24;
        heatTipEl.innerHTML = '<strong>' + dayLabels[row] + '</strong> '
            + String(col).padStart(2,'0') + ':00–' + String(hEnd).padStart(2,'0') + ':00 UTC<br>'
            + v + ' message' + (v !== 1 ? 's' : '');
        heatTipEl.style.display = 'block';

        const tipW = heatTipEl.offsetWidth;
        const tipH = heatTipEl.offsetHeight;
        const vpW = document.documentElement.clientWidth;
        // Use viewport coords (position:fixed)
        let tx = e.clientX - tipW / 2;
        let ty = e.clientY - tipH - 10;
        if (tx < 4) tx = 4;
        if (tx + tipW > vpW - 4) tx = vpW - tipW - 4;
        if (ty < 4) ty = e.clientY + 14;
        heatTipEl.style.left = tx + 'px';
        heatTipEl.style.top = ty + 'px';
    }});

    canvas.addEventListener('mouseleave', function() {{
        if (heatTipEl) heatTipEl.style.display = 'none';
    }});

    // Redraw on resize
    let resizeTimer;
    window.addEventListener('resize', function() {{
        clearTimeout(resizeTimer);
        resizeTimer = setTimeout(draw, 150);
    }});
}})();
</script>

</body>
</html>'''


def generate_index_html(all_months, monitored_days, monthly_counts,
                        dtcp_entries, dcrp_entries, df, assignments):
    """Generate the index page as a calendar-style grid."""

    gold_overrides = {(2025, 7)}
    month_abbrs = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
                   'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']

    # Compute per-month metadata including per-group counts
    month_data = {}
    max_count = 1
    for y, m in all_months:
        month_start = date(y, m, 1)
        month_end = date(y, m, monthrange(y, m)[1])
        count = monthly_counts.get((y, m), 0)
        coverage = get_month_coverage_level(monitored_days, month_start, month_end)
        dtcp_days = get_dtcp_for_month(dtcp_entries, month_start, month_end)
        dtcp_count = len(dtcp_days)
        total_days = (month_end - month_start).days + 1
        days_with_data = sum(
            1 for i in range(total_days)
            if (month_start + timedelta(days=i)) in monitored_days
        )
        is_gold = (
            (dtcp_count > 0 and days_with_data > 0 and dtcp_count >= days_with_data)
            or (y, m) in gold_overrides
        )

        # Per-group counts (Group is tenure-aware, inherited from df)
        df_month = df[(df['Year'] == y) & (df['Month'] == m)]
        group_counts = {
            g: int((df_month['Group'] == g).sum()) for g in [1, 2, 3, 4, 5]
        }

        month_data[(y, m)] = {
            'count': count, 'coverage': coverage, 'is_gold': is_gold,
            'days_with_data': days_with_data, 'group_counts': group_counts,
        }
        if count > max_count:
            max_count = count

    # Also find max per-group count for scaling
    max_group = max(
        (gc for md in month_data.values() for gc in md['group_counts'].values()),
        default=1
    ) or 1

    # Build year rows
    years = sorted(set(y for y, m in all_months))
    year_blocks = []
    for y in years:
        cells = []
        for m in range(1, 13):
            if (y, m) in month_data:
                md = month_data[(y, m)]
                count = md['count']
                coverage = md['coverage']
                is_gold = md['is_gold']
                gc = md['group_counts']
                total_pct = int((count / max_count) * 100) if count > 0 else 0

                classes = ['cell']
                if is_gold:
                    classes.append('cell-verified')
                elif coverage == 'none':
                    classes.append('cell-none')
                elif coverage == 'sparse':
                    classes.append('cell-dim')
                if not is_gold and coverage != 'none':
                    classes.append('cell-hatched')

                count_str = f'{count:,}' if count > 0 else '—'
                cls_str = ' '.join(classes)

                # Build group bars
                group_bars = ''
                for g in [1, 2, 3, 4]:
                    gpct = int((gc[g] / max_count) * 100) if gc[g] > 0 else 0
                    group_bars += (
                        f'<span class="cell-gbar" style="'
                        f'height:{gpct}%;background:{GROUP_COLORS[g]}'
                        f'"></span>'
                    )

                cells.append(
                    f'<a href="{month_filename(y, m)}" class="{cls_str}">'
                    f'<span class="cell-month">{month_abbrs[m-1]}</span>'
                    f'<span class="cell-bar-wrap">'
                    f'<span class="cell-bar" style="height:{total_pct}%"></span>'
                    f'<span class="cell-gap"></span>'
                    f'{group_bars}'
                    f'</span>'
                    f'<span class="cell-count">{count_str}</span>'
                    f'</a>'
                )
            else:
                cells.append(
                    f'<span class="cell cell-future">'
                    f'<span class="cell-month">{month_abbrs[m-1]}</span>'
                    f'</span>'
                )
        year_blocks.append(
            f'<div class="year-row">'
            f'<div class="year-label">{y}</div>'
            f'<div class="year-grid">{"".join(cells)}</div>'
            f'</div>'
        )

    return f'''<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Message Traffic — Monthly Index</title>
<style>
:root {{
    --bg: #01060b;
    --surface: #0d1117;
    --border: #222a35;
    --fg: #c9d1d9;
    --muted: #7d8590;
    --link: #58a6ff;
    --hover: #79c0ff;
}}
* {{ margin: 0; padding: 0; box-sizing: border-box; }}
body {{
    font-family: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
    background: var(--bg);
    color: var(--fg);
    line-height: 1.5;
}}
.container {{
    max-width: 960px;
    margin: 0 auto;
    padding: 2rem 1.5rem 3rem;
}}
h1 {{
    font-size: 1.4rem;
    font-weight: 600;
    margin-bottom: 0.5rem;
}}
.subtitle {{
    color: var(--muted);
    font-size: 0.85rem;
    margin-bottom: 1.5rem;
    line-height: 1.6;
}}
/* Calendar grid */
.year-row {{
    display: flex;
    align-items: stretch;
    margin-bottom: 3px;
}}
.year-label {{
    width: 3.5rem;
    flex-shrink: 0;
    display: flex;
    align-items: center;
    justify-content: flex-end;
    padding-right: 0.6rem;
    font-size: 0.82rem;
    font-weight: 600;
    color: var(--muted);
}}
.year-grid {{
    display: grid;
    grid-template-columns: repeat(12, 1fr);
    gap: 3px;
    flex: 1;
}}
.cell {{
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: flex-end;
    position: relative;
    padding: 0.3rem 0.15rem;
    border-radius: 6px;
    background: var(--surface);
    border: 1px solid var(--border);
    text-decoration: none;
    color: var(--fg);
    min-height: 4.5rem;
    transition: border-color 0.15s, background 0.15s;
    overflow: hidden;
}}
a.cell:hover {{
    border-color: var(--link);
    background: rgba(88,166,255,0.08);
}}
.cell-month {{
    font-size: 0.68rem;
    font-weight: 600;
    color: var(--muted);
    text-transform: uppercase;
    letter-spacing: 0.03em;
    position: relative;
    z-index: 1;
}}
.cell-bar-wrap {{
    flex: 1;
    width: 90%;
    display: flex;
    align-items: flex-end;
    justify-content: center;
    gap: 1px;
    margin: 0.15rem 0;
    position: relative;
    z-index: 1;
}}
.cell-bar {{
    flex: 1;
    border-radius: 1px 1px 0 0;
    min-height: 0;
    background: rgba(230,237,243,0.55);
}}
.cell-gap {{
    flex: 0 0 2px;
}}
.cell-gbar {{
    flex: 1;
    border-radius: 1px 1px 0 0;
    min-height: 0;
}}
.cell-count {{
    font-size: 0.68rem;
    font-variant-numeric: tabular-nums;
    color: var(--muted);
    position: relative;
    z-index: 1;
}}
/* Verified/comprehensive: slightly transparent, opaque on hover */
.cell-verified {{
    border-color: rgba(88,166,255,0.3);
    opacity: 0.8;
    transition: opacity 0.15s, border-color 0.15s, background 0.15s;
}}
.cell-verified:hover {{
    border-color: var(--link);
    opacity: 1;
}}
/* Hatched overlay for non-comprehensive months */
.cell-hatched {{
    transition: opacity 0.15s, border-color 0.15s, background 0.15s;
}}
.cell-hatched::before {{
    content: '';
    position: absolute;
    inset: 0;
    background: repeating-linear-gradient(
        45deg,
        transparent,
        transparent 3px,
        rgba(255,255,255,0.03) 3px,
        rgba(255,255,255,0.03) 4px
    );
    border-radius: 5px;
    pointer-events: none;
    z-index: 0;
}}
.cell-hatched .cell-bar {{
    background: rgba(230,237,243,0.3);
}}
.cell-hatched .cell-gbar {{
    opacity: 0.45;
}}
.cell-hatched:hover .cell-bar {{
    background: rgba(230,237,243,0.5);
}}
.cell-hatched:hover .cell-gbar {{
    opacity: 0.7;
}}
/* Dim for sparse */
.cell-dim {{
    opacity: 0.6;
}}
.cell-dim:hover {{
    opacity: 0.8;
}}
/* No data */
.cell-none {{
    opacity: 0.35;
}}
.cell-none .cell-count {{
    color: rgba(125,133,144,0.7);
}}
/* Future months */
.cell-future {{
    opacity: 0.15;
    pointer-events: none;
    border-style: dashed;
}}
/* Legend */
.legend {{
    display: flex;
    flex-wrap: wrap;
    gap: 1.2rem;
    margin-bottom: 1.5rem;
    font-size: 0.76rem;
    color: var(--muted);
}}
.legend-item {{
    display: flex;
    align-items: center;
    gap: 0.35rem;
}}
.legend-swatch {{
    width: 14px;
    height: 14px;
    border-radius: 3px;
    border: 1px solid var(--border);
    background: var(--surface);
    position: relative;
    overflow: hidden;
}}
.legend-swatch-bar {{
    position: absolute;
    bottom: 0;
    left: 2px;
    right: 2px;
    height: 60%;
    border-radius: 1px 1px 0 0;
}}
.swatch-verified {{
    border-color: rgba(88,166,255,0.3);
}}
.swatch-verified .legend-swatch-bar {{
    background: var(--fg);
}}
.swatch-hatched::before {{
    content: '';
    position: absolute;
    inset: 0;
    background: repeating-linear-gradient(
        45deg, transparent, transparent 2px,
        rgba(255,255,255,0.05) 2px, rgba(255,255,255,0.05) 3px
    );
}}
.swatch-hatched .legend-swatch-bar {{
    background: rgba(230,237,243,0.45);
}}
.about {{
    margin-top: 2rem;
    padding-top: 1rem;
    border-top: 1px solid var(--border);
    font-size: 0.82rem;
    color: var(--muted);
    line-height: 1.6;
}}
.about p {{ margin-bottom: 0.6rem; }}
@media (max-width: 600px) {{
    .cell {{ min-height: 3.5rem; padding: 0.2rem 0.1rem; }}
    .cell-month {{ font-size: 0.58rem; }}
    .cell-count {{ font-size: 0.58rem; }}
    .year-label {{ width: 2.5rem; font-size: 0.72rem; padding-right: 0.4rem; }}
}}
</style>
</head>
<body>
<div class="container">

<h1>Message Traffic</h1>
<p class="subtitle">
    Monthly traffic charts for monitored broadcasts.
    Bar heights represent relative message volume.
</p>

<div class="legend">
    <span class="legend-item"><span class="legend-swatch swatch-verified"><span class="legend-swatch-bar"></span></span> Comprehensive</span>
    <span class="legend-item"><span class="legend-swatch swatch-hatched"><span class="legend-swatch-bar"></span></span> Unverified</span>
</div>

{''.join(year_blocks)}

<div class="about">
    <p>
        Months with solid bars have independently verified comprehensive monitoring (DTCP/DCRP).
        Hatched months lack full verification — message counts may be incomplete.
        Dimmed months had little or no active monitoring.
        The network transmits continuously; gaps in the data reflect
        gaps in monitoring coverage, not in actual transmissions.
    </p>
</div>

</div>
</body>
</html>'''


# =====================================================================
#  MAIN
# =====================================================================

def main():
    print("Loading data...")
    df, confirmed_quiet_days = load_data()
    assignments = load_groups()
    df = assign_groups(df, assignments)  # tenure-aware 'Group' column
    monitored_days = compute_monitored_days(df)
    dtcp_entries = load_dtcp_entries()
    dcrp_entries = load_dcrp_entries()
    confirmed_monitored = load_confirmed_monitored_dates(dtcp_entries, dcrp_entries)

    print(f"Loaded {len(df):,} messages")
    print(f"Date range: {df['DateOnly'].min()} to {df['DateOnly'].max()}")

    os.makedirs(OUTPUT_DIR, exist_ok=True)

    all_months = list(month_iter(START_YEAR, 1, END_YEAR, 12))
    total = len(all_months)

    # Pre-compute monthly counts for index
    monthly_counts = {}
    for y, m in all_months:
        df_month = df[(df['Year'] == y) & (df['Month'] == m)]
        monthly_counts[(y, m)] = len(df_month)

    # Generate each month's page
    for i, (y, m) in enumerate(all_months):
        month_start = date(y, m, 1)
        month_end = date(y, m, monthrange(y, m)[1])
        month_name = month_start.strftime('%B %Y')

        df_month = df[(df['Year'] == y) & (df['Month'] == m)].copy()
        msg_count = len(df_month)

        # Prepare chart data
        bar_labels, bar_day_abbrs, bar_datasets, all_dates = prepare_bar_data(
            df_month, assignments, month_start, month_end)
        scatter_date_labels, scatter_datasets, week_seps = prepare_scatter_data(
            df_month, assignments, month_start, month_end)
        prefix_groups = prepare_prefixes_by_group(df_month, assignments)
        dtcp_days = get_dtcp_for_month(dtcp_entries, month_start, month_end)
        dcrp_days = get_dcrp_for_month(dcrp_entries, month_start, month_end)
        prefix_tl = prepare_prefix_timeline(df, assignments, month_start, month_end)
        force_days = prepare_force_data(df_month, month_start, month_end)
        region_days = prepare_region_data(df_month, month_start, month_end)

        has_prev = i > 0
        has_next = i < total - 1

        html = generate_page_html(
            y, m, bar_labels, bar_day_abbrs, bar_datasets,
            scatter_date_labels, scatter_datasets, week_seps, all_dates,
            prefix_groups, monitored_days, confirmed_quiet_days,
            confirmed_monitored, msg_count, df_month,
            has_prev, has_next, dtcp_days, dcrp_days, prefix_tl,
            force_days, region_days)

        filepath = os.path.join(OUTPUT_DIR, month_filename(y, m))
        with open(filepath, 'w', encoding='utf-8') as f:
            f.write(html)

        coverage = get_month_coverage_level(monitored_days, month_start, month_end)
        print(f"  [{i+1}/{total}] {month_name}: {msg_count} msgs, coverage={coverage}")

    # Generate index
    index_html = generate_index_html(all_months, monitored_days, monthly_counts,
                                     dtcp_entries, dcrp_entries, df, assignments)
    with open(os.path.join(OUTPUT_DIR, 'index.html'), 'w', encoding='utf-8') as f:
        f.write(index_html)

    print(f"\nDone. Generated {total} month pages + index.html in {OUTPUT_DIR}")


if __name__ == '__main__':
    main()
1