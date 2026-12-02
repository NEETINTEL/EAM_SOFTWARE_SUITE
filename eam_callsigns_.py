#!/usr/bin/env python3
"""
HFGCS Callsigns — unified generator.

Builds BOTH callsign artifacts from one run:

    output/callsign_calendar.html   month-by-month grid of daily callsigns
    output/callsign_index.html      full index of every documented callsign

(Formerly two scripts: eam_callsign_calendar_.py and eam_callsign_index_.py.)
    python3 eam_callsigns_.py                 build both pages
    python3 eam_callsigns_.py --dictionary    also look each callsign up in Merriam-Webster
"""

import pandas as pd
import html as html_module
import os
import json
import re
import sys
import eam_data
from datetime import date, timedelta
from urllib.parse import quote
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed

EXCEL_PATH = eam_data.source()


# ===========================================================================
# CALENDAR  (was eam_callsign_calendar_.py)
# ===========================================================================

def load_unified_callsigns():
    """Load and merge HFGCS daily callsigns (primary) with NCS from SET-ALL (fallback)."""
    excel_path = EXCEL_PATH

    # HFGCS daily callsigns from CALLSIGNS sheet, col C
    raw = eam_data.read_callsigns()
    hf = raw[[1, 2]].copy()
    hf.columns = ['DATE_DT', 'CALLSIGN']
    hf = hf[hf['DATE_DT'].notna() & hf['CALLSIGN'].notna()]
    hf['DATE_DT'] = pd.to_datetime(hf['DATE_DT'], errors='coerce')
    hf = hf[hf['DATE_DT'].notna()]
    hf = hf[~hf['CALLSIGN'].isin(['HFGCS', '???'])]
    hf['CALLSIGN'] = hf['CALLSIGN'].str.rstrip('*')
    print(f"Loaded {len(hf):,} HFGCS daily entries")

    # NCS from SET-ALL (non-E6 rows)
    df = eam_data.read_log()
    df['DATE_DT'] = pd.to_datetime(df['DATE'], format='%Y.%m.%d', errors='coerce')
    ncs = df[df['CALLSIGN'].notna() & ~df['CALLSIGN'].isin(['%', '<unknown>', '???'])].copy()
    ncs['_e6_src'] = (
        ncs['E6'].notna() &
        ~ncs['E6'].astype(str).str.contains('FOR', case=False, na=False)
    )
    ncs = ncs[~ncs['_e6_src']]
    print(f"Loaded {len(ncs):,} NCS rows from SET-ALL")

    # Merge: HFGCS takes priority, NCS fills gaps
    hfgcs_by_date = dict(zip(hf['DATE_DT'], hf['CALLSIGN']))
    ncs_by_date = ncs.groupby('DATE_DT')['CALLSIGN'].first().to_dict()
    unified = {}
    for d in sorted(set(list(hfgcs_by_date.keys()) + list(ncs_by_date.keys()))):
        unified[d] = hfgcs_by_date.get(d, ncs_by_date.get(d))

    # Collect callsigns used in other roles (E6, comm test, or NCS on different dates)
    valid = df[df['CALLSIGN'].notna() & ~df['CALLSIGN'].isin(['%', '<unknown>', '???'])].copy()
    valid['_e6_src'] = (
        valid['E6'].notna() &
        ~valid['E6'].astype(str).str.contains('FOR', case=False, na=False)
    )

    # E6-source callsigns are always "other usage" (different role)
    e6_callsigns = set(valid[valid['_e6_src']]['CALLSIGN'].unique())

    # NCS callsigns that appear on dates where unified has a DIFFERENT callsign
    # (same-date/same-callsign NCS entries are the same event, not extra usage)
    ncs_rows = valid[~valid['_e6_src']]
    ncs_extra = set()
    for _, row in ncs_rows.iterrows():
        d = row['DATE_DT']
        cs = row['CALLSIGN']
        if d not in unified or unified[d] != cs:
            ncs_extra.add(cs)

    # Comm test callsigns are always "other usage"
    ct = raw[[1, 3]].copy()
    ct.columns = ['DATE_DT', 'CALLSIGN']
    ct = ct[ct['CALLSIGN'].notna()]
    ct = ct[~ct['CALLSIGN'].isin(['COMM TEST', '???'])]
    all_ct_callsigns = set(ct['CALLSIGN'].unique())

    other_usage = e6_callsigns | ncs_extra | all_ct_callsigns
    print(f"  {len(other_usage):,} callsigns in other roles (E6/comm test/extra NCS)")

    print(f"Unified: {len(unified):,} days")
    return unified, other_usage


def find_uniques(by_ymd, other_usage):
    """Find callsigns that appear only once in the calendar
    AND are never used as NCS or comm test."""
    cs_count = defaultdict(int)
    for cs in by_ymd.values():
        cs_count[cs] += 1

    unique_cells = set()
    for (y, m, d), cs in by_ymd.items():
        if cs_count[cs] == 1 and cs not in other_usage:
            unique_cells.add((y, m, d))

    return unique_cells


def _extract_dates_from_title(title, keyword):
    """Extract dates from a video title after the keyword."""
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
    dates = []
    for code in codes:
        try:
            dates.append(f'{2000 + int(code[:2])}-{int(code[2:4]):02d}-{int(code[4:6]):02d}')
        except (ValueError, IndexError):
            continue
    return dates


def load_video_dates():
    """Load DTCP and DCRP playlists, return dict mapping (y,m,d) -> {url, title, id}."""
    base = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'output', 'data')
    video_map = {}

    for filename, keyword, src in [('dtcp_playlist_data.json', r'TIMECARD', 'dtcp'),
                                    ('dcrp_playlist_data.json', r'RECORDING[S]?', 'dcrp')]:
        path = os.path.join(base, filename)
        try:
            with open(path) as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    obj = json.loads(line)
                    title = obj.get('title', '')
                    url = obj.get('url', '')
                    # Link into the series playlist, not the standalone video.
                    playlist_id = obj.get('playlist_id', '')
                    playlist_index = obj.get('playlist_index', '')
                    if url and playlist_id and playlist_index:
                        url = f"{url}&list={playlist_id}&index={playlist_index}"
                    vid_id = obj.get('id', '')
                    date_keys = _extract_dates_from_title(title, keyword)
                    entry = {'url': url, 'title': title, 'id': vid_id, 'src': src}
                    for dk in date_keys:
                        parts = dk.split('-')
                        key = (int(parts[0]), int(parts[1]), int(parts[2]))
                        if key not in video_map:
                            video_map[key] = entry
        except FileNotFoundError:
            print(f"Warning: {filename} not found")

    print(f"Loaded {len(video_map):,} video dates (DTCP+DCRP)")
    return video_map


def generate_calendar_html(unified, unique_cells, video_urls=None):
    """Generate the calendar HTML."""
    month_names = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
                   'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']

    # Build continuous range of months from first to last
    data_months = sorted(set((d.year, d.month) for d in unified.keys()))
    first_y, first_m = data_months[0]
    last_y, last_m = data_months[-1]
    months = []
    y, m = first_y, first_m
    while (y, m) <= (last_y, last_m):
        months.append((y, m))
        m += 1
        if m > 12:
            m = 1
            y += 1

    by_ymd = {}
    for d, cs in unified.items():
        by_ymd[(d.year, d.month, d.day)] = cs

    # Header
    header_cells = '<th class="day-col">Day</th>'
    for y, m in months:
        header_cells += f'<th>{y}.{m:02d}</th>'

    # Rows
    if video_urls is None:
        video_urls = {}
    rows_html = ''
    n_video = {'dtcp': 0, 'dcrp': 0}
    for day in range(1, 32):
        cells = f'<td class="day-col">{day:02d}</td>'
        for y, m in months:
            cs = by_ymd.get((y, m, day), '')
            is_unique = cs and (y, m, day) in unique_cells
            vid = video_urls.get((y, m, day))
            classes = (['unique'] if is_unique else []) + (['video', vid['src']] if vid else [])
            cls = f' class="{" ".join(classes)}"' if classes else ''
            if vid:
                n_video[vid['src']] += 1
                esc_title = vid['title'].replace('&', '&amp;').replace('"', '&quot;')
                thumb = f'https://i.ytimg.com/vi/{vid["id"]}/mqdefault.jpg'
                cells += (f'<td{cls} data-title="{esc_title}" data-thumb="{thumb}">'
                          f'<a class="vid" href="{vid["url"]}" target="_blank">{cs}</a></td>')
            else:
                cells += f'<td{cls}>{cs}</td>'
        rows_html += f'<tr>{cells}</tr>\n'

    html = f'''<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>HFGCS Daily Callsign Calendar</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
  :root {{
    --bg: #0f1220;
    --fg: #e6e6eb;
    --muted: #9aa0b4;
    --border: #2a2f4a;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    font-family: "SF Mono", "Fira Code", "Consolas", monospace;
    background: var(--bg);
    color: var(--fg);
    font-size: 0.72rem;
    line-height: 1.3;
  }}
  main {{ padding: 0.6rem 1.5rem 1.5rem; }}
  h1 {{ font-size: 1.2rem; margin: 0 0 0.2rem; }}
  .subtitle {{ color: var(--muted); font-size: 0.66rem; margin: 0 0 0.7rem; }}
  .table-wrap {{ overflow-x: auto; }}
  table {{ border-collapse: collapse; white-space: nowrap; table-layout: fixed; }}
  th, td {{
    padding: 0.2rem 0.5rem;
    border-bottom: 1px solid rgba(42,47,74,0.4);
    text-align: left;
    width: calc(9ch + 1rem);
    min-width: calc(9ch + 1rem);
    max-width: calc(9ch + 1rem);
    overflow: hidden;
    text-overflow: ellipsis;
  }}
  th {{
    position: sticky; top: 0;
    background: var(--bg);
    border-bottom: 2px solid var(--border);
    color: var(--muted);
    font-size: 0.7rem;
    font-weight: 600;
    padding: 0.4rem 0.5rem;
  }}
  .day-col {{
    font-weight: 700;
    color: var(--muted);
    text-align: right;
    padding-right: 0.8rem;
    position: sticky; left: 0;
    background: var(--bg);
    z-index: 1;
    width: auto;
    min-width: auto;
    max-width: none;
  }}
  th.day-col {{ z-index: 2; }}
  body.mode-unique td.unique {{
    background: rgba(240, 173, 78, 0.15);
    color: #f0ad4e;
    font-weight: 700;
  }}
  body.mode-video td.dtcp {{
    background: rgba(255, 122, 198, 0.15);
    color: #ff7ac6;
    font-weight: 700;
  }}
  body.mode-video td.dcrp {{
    background: rgba(92, 207, 230, 0.15);
    color: #5ccfe6;
    font-weight: 700;
  }}
  .sub-dtcp {{ color: #ff7ac6; }}
  .sub-dcrp {{ color: #5ccfe6; }}
  .sub-uniq {{ color: #f0ad4e; }}
  body.mode-unique .sub-video, body.mode-video .sub-unique {{ display: none; }}
  td:has(> a.vid) {{
    padding: 0;
  }}
  a.vid {{
    color: inherit;
    text-decoration: none;
    font: inherit;
    cursor: pointer;
    display: block;
    padding: 0.2rem 0.5rem;
    min-height: 1.3em;
  }}
  #tooltip {{
    display: none;
    position: fixed;
    z-index: 100;
    background: #1a1f35;
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 0;
    overflow: hidden;
    box-shadow: 0 4px 20px rgba(0,0,0,0.5);
    pointer-events: none;
    max-width: 324px;
  }}
  #tooltip img {{
    display: block;
    width: 320px;
    height: 180px;
    object-fit: cover;
    border-bottom: 1px solid var(--border);
  }}
  #tooltip .tt-title {{
    padding: 0.5rem 0.65rem;
    font-size: 0.7rem;
    color: var(--fg);
    line-height: 1.4;
    white-space: normal;
  }}
  tr:hover td {{ background: rgba(122,162,255,0.06); }}
  tr:hover td.day-col {{ background: var(--bg); }}

  @media (max-width: 768px) {{
    body {{ font-size: 0.62rem; }}
    main {{ padding: 0.75rem; }}
    h1 {{ font-size: 1rem; }}
    .subtitle {{ font-size: 0.65rem; margin-bottom: 0.5rem; }}
    th, td {{
      padding: 0.15rem 0.3rem;
    }}
    th {{ font-size: 0.58rem; padding: 0.3rem 0.3rem; }}
    .day-col {{ padding-right: 0.4rem; }}
    a.vid {{ padding: 0.15rem 0.3rem; }}
    #tooltip {{ max-width: 260px; }}
    #tooltip img {{ width: 256px; height: 144px; }}
    #tooltip .tt-title {{ font-size: 0.6rem; padding: 0.4rem 0.5rem; }}
  }}

  @media (max-width: 480px) {{
    body {{ font-size: 0.55rem; }}
    main {{ padding: 0.5rem; }}
    h1 {{ font-size: 0.85rem; }}
    .subtitle {{ font-size: 0.55rem; }}
    th, td {{
      padding: 0.1rem 0.2rem;
    }}
    th {{ font-size: 0.5rem; padding: 0.2rem 0.2rem; }}
    .day-col {{ padding-right: 0.3rem; }}
    a.vid {{ padding: 0.1rem 0.2rem; min-height: 1.5em; }}
    #tooltip {{ max-width: 200px; }}
    #tooltip img {{ width: 196px; height: 110px; }}
    #tooltip .tt-title {{ font-size: 0.5rem; }}
  }}
</style>
</head>
<body class="mode-video">
<main>
  <h1>HFGCS Daily Callsign Calendar</h1>
  <p class="subtitle">{len(months)} months &middot; {len(unified)} days logged &middot; <span class="sub-unique"><span class="sub-uniq">{len(unique_cells)} unique callsigns</span> highlighted</span><span class="sub-video"><span class="sub-dtcp">{n_video['dtcp']} DTCP</span> &middot; <span class="sub-dcrp">{n_video['dcrp']} DCRP</span> days highlighted</span></p>
  <div class="table-wrap">
    <table>
      <thead><tr>{header_cells}</tr></thead>
      <tbody>{rows_html}</tbody>
    </table>
  </div>
</main>
<div id="tooltip"><img id="tt-img" src="" alt=""><div class="tt-title" id="tt-title"></div></div>
<script>
(function() {{
  const tip = document.getElementById('tooltip');
  const img = document.getElementById('tt-img');
  const ttl = document.getElementById('tt-title');
  let activeTd = null;
  const isTouch = 'ontouchstart' in window;

  function showTip(td, x, y) {{
    ttl.textContent = td.dataset.title || '';
    img.src = td.dataset.thumb || '';
    tip.style.display = 'block';
    const pad = 12;
    const tw = tip.offsetWidth;
    const th_ = tip.offsetHeight;
    let tx = x + pad;
    let ty = y + pad;
    if (tx + tw > window.innerWidth - pad) tx = x - tw - pad;
    if (ty + th_ > window.innerHeight - pad) ty = y - th_ - pad;
    if (tx < pad) tx = pad;
    if (ty < pad) ty = pad;
    tip.style.left = tx + 'px';
    tip.style.top = ty + 'px';
  }}

  function hideTip() {{
    tip.style.display = 'none';
    img.src = '';
    activeTd = null;
  }}

  /* Desktop: hover events */
  document.addEventListener('mouseover', function(e) {{
    if (isTouch) return;
    const td = e.target.closest('td[data-title]');
    if (!td) return;
    activeTd = td;
    showTip(td, e.clientX, e.clientY);
  }});
  document.addEventListener('mouseout', function(e) {{
    if (isTouch) return;
    const td = e.target.closest('td[data-title]');
    if (!td) return;
    if (!td.contains(e.relatedTarget)) hideTip();
  }});
  document.addEventListener('mousemove', function(e) {{
    if (isTouch || tip.style.display !== 'block') return;
    const pad = 12;
    let x = e.clientX + pad;
    let y = e.clientY + pad;
    const tw = tip.offsetWidth;
    const th_ = tip.offsetHeight;
    if (x + tw > window.innerWidth - pad) x = e.clientX - tw - pad;
    if (y + th_ > window.innerHeight - pad) y = e.clientY - th_ - pad;
    tip.style.left = x + 'px';
    tip.style.top = y + 'px';
  }});

  /* Mobile: tap to show, tap elsewhere to dismiss */
  document.addEventListener('touchstart', function(e) {{
    const td = e.target.closest('td[data-title]');
    if (td) {{
      if (activeTd === td && tip.style.display === 'block') {{
        /* Second tap on same cell: let the link through */
        return;
      }}
      e.preventDefault();
      activeTd = td;
      const touch = e.touches[0];
      showTip(td, touch.clientX, touch.clientY);
    }} else if (tip.style.display === 'block') {{
      hideTip();
    }}
  }}, {{ passive: false }});

  /* Up/down arrows flip the highlight: unique callsigns <-> DTCP/DCRP days. */
  document.addEventListener('keydown', function(e) {{
    if (e.key !== 'ArrowUp' && e.key !== 'ArrowDown') return;
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    e.preventDefault();
    const b = document.body;
    const toVideo = b.classList.contains('mode-unique');
    b.classList.toggle('mode-unique', !toVideo);
    b.classList.toggle('mode-video', toVideo);
  }});

  /* The wide month grid scrolls horizontally inside .table-wrap. Let a normal
     wheel anywhere on the page pan across months — but don't steal a genuine
     vertical page scroll when the page is actually taller than the viewport. */
  const wrap = document.querySelector('.table-wrap');
  document.addEventListener('wheel', function(e) {{
    if (!wrap) return;
    if (wrap.scrollWidth <= wrap.clientWidth + 1) return;   // nothing to pan
    const pageScrollsY = document.documentElement.scrollHeight > window.innerHeight + 1;
    const vertical = Math.abs(e.deltaY) > Math.abs(e.deltaX);
    if (pageScrollsY && vertical) return;                   // leave page scroll alone
    const delta = vertical ? e.deltaY : e.deltaX;
    const factor = e.deltaMode === 1 ? 16 : (e.deltaMode === 2 ? wrap.clientWidth : 1);
    wrap.scrollLeft += delta * factor;
    e.preventDefault();
  }}, {{ passive: false }});
}})();
</script>
</body>
</html>'''

    return html


# ===========================================================================
# INDEX  (was eam_callsign_index_.py)
# ===========================================================================

def load_data():
    """Load and lightly filter the dataset."""
    excel_path = EXCEL_PATH
    print(f"Loading data from: {excel_path}")
    df = eam_data.read_log()
    print(f"Loaded {len(df):,} rows")

    # Parse dates
    df['DATE_DT'] = pd.to_datetime(df['DATE'], format='%Y.%m.%d', errors='coerce')

    return df


def load_comm_tests():
    """Load comm test callsigns and HFGCS daily callsigns from the CALLSIGNS sheet.
    Col B=date, Col C=HFGCS daily callsign, Col D=comm test callsign."""
    excel_path = EXCEL_PATH
    raw = eam_data.read_callsigns()

    # Comm tests (cols B, D)
    ct = raw[[1, 3]].copy()
    ct.columns = ['DATE_DT', 'CALLSIGN']
    ct = ct[ct['DATE_DT'].notna() & ct['CALLSIGN'].notna()]
    ct['DATE_DT'] = pd.to_datetime(ct['DATE_DT'], errors='coerce')
    ct = ct[ct['DATE_DT'].notna()]
    ct = ct[~ct['CALLSIGN'].isin(['COMM TEST', '???'])]
    ct['CALLSIGN'] = ct['CALLSIGN'].str.rstrip('*')
    print(f"Loaded {len(ct):,} comm test entries")

    # HFGCS daily callsigns (cols B, C)
    hf = raw[[1, 2]].copy()
    hf.columns = ['DATE_DT', 'CALLSIGN']
    hf = hf[hf['DATE_DT'].notna() & hf['CALLSIGN'].notna()]
    hf['DATE_DT'] = pd.to_datetime(hf['DATE_DT'], errors='coerce')
    hf = hf[hf['DATE_DT'].notna()]
    hf = hf[~hf['CALLSIGN'].isin(['HFGCS', '???'])]
    hf['CALLSIGN'] = hf['CALLSIGN'].str.rstrip('*')
    print(f"Loaded {len(hf):,} HFGCS daily entries")

    return ct, hf


def build_callsign_index(df, comm_tests, hfgcs):
    """Build the main callsign index from the CALLSIGN column."""
    valid = df[df['CALLSIGN'].notna()].copy()
    valid = valid[~valid['CALLSIGN'].isin(['%', '<unknown>', '???'])]

    # Flag E6 source rows (E6 present, no FOR)
    valid['_e6_src'] = (
        valid['E6'].notna() &
        ~valid['E6'].astype(str).str.contains('FOR', case=False, na=False)
    )

    # NCS days: dates where the callsign was used by a ground station (not E6)
    ncs_dates = (valid[~valid['_e6_src']]
                 .groupby('CALLSIGN')['DATE_DT']
                 .apply(lambda x: sorted(x.dropna().unique()))
                 .rename('ncs_dates'))

    # E6 days: dates where an E6 was the source
    e6_dates = (valid[valid['_e6_src']]
                .groupby('CALLSIGN')['DATE_DT']
                .apply(lambda x: sorted(x.dropna().unique()))
                .rename('e6_dates'))

    # Combine — use all unique callsigns as the index
    all_cs = pd.Index(valid['CALLSIGN'].unique()).sort_values()
    grouped = pd.DataFrame(index=all_cs)
    grouped.index.name = 'CALLSIGN'
    grouped = grouped.join(ncs_dates, how='left')
    grouped = grouped.join(e6_dates, how='left')
    grouped['ncs_dates'] = grouped['ncs_dates'].apply(lambda x: x if isinstance(x, list) else [])
    grouped['e6_dates'] = grouped['e6_dates'].apply(lambda x: x if isinstance(x, list) else [])

    # Comm test days
    ct_dates = (comm_tests.groupby('CALLSIGN')['DATE_DT']
                .apply(lambda x: sorted(x.dropna().unique()))
                .rename('ct_dates'))
    grouped = grouped.join(ct_dates, how='left')
    grouped['ct_dates'] = grouped['ct_dates'].apply(lambda x: x if isinstance(x, list) else [])

    # HFGCS daily callsign dates
    hf_dates = (hfgcs.groupby('CALLSIGN')['DATE_DT']
                .apply(lambda x: sorted(x.dropna().unique()))
                .rename('hfgcs_dates'))
    grouped = grouped.join(hf_dates, how='left')
    grouped['hfgcs_dates'] = grouped['hfgcs_dates'].apply(lambda x: x if isinstance(x, list) else [])

    # Include callsigns that only appear in comm tests or HFGCS
    extras = set()
    for src in [comm_tests, hfgcs]:
        extras.update(src[~src['CALLSIGN'].isin(grouped.index)]['CALLSIGN'].unique())
    if extras:
        extra_rows = []
        for cs in sorted(extras):
            extra_rows.append({
                'CALLSIGN': cs,
                'ncs_dates': [],
                'e6_dates': [],
                'ct_dates': list(sorted(
                    comm_tests[comm_tests['CALLSIGN'] == cs]['DATE_DT'].dropna().unique()
                )) if cs in comm_tests['CALLSIGN'].values else [],
                'hfgcs_dates': list(sorted(
                    hfgcs[hfgcs['CALLSIGN'] == cs]['DATE_DT'].dropna().unique()
                )) if cs in hfgcs['CALLSIGN'].values else [],
            })
        extra_df = pd.DataFrame(extra_rows).set_index('CALLSIGN')
        grouped = pd.concat([grouped, extra_df]).sort_index()

    return grouped.reset_index()


def levenshtein(a, b):
    """Compute Levenshtein edit distance between two strings."""
    if len(a) < len(b):
        return levenshtein(b, a)
    if len(b) == 0:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a):
        curr = [i + 1]
        for j, cb in enumerate(b):
            curr.append(min(
                prev[j + 1] + 1,
                curr[j] + 1,
                prev[j] + (0 if ca == cb else 1)
            ))
        prev = curr
    return prev[-1]


def find_similar_callsigns(callsigns, max_dist=2):
    """Find pairs of callsigns within edit distance max_dist."""
    cs_list = sorted(callsigns)
    pairs = []
    for i in range(len(cs_list)):
        for j in range(i + 1, len(cs_list)):
            # Quick length check to skip obvious mismatches
            if abs(len(cs_list[i]) - len(cs_list[j])) > max_dist:
                continue
            d = levenshtein(cs_list[i], cs_list[j])
            if d <= max_dist:
                pairs.append((cs_list[i], cs_list[j], d))
    return pairs


def lookup_dictionary(callsigns, fetch=False):
    """Check Merriam-Webster for each callsign. Returns dict of callsign -> MW URL or None.
    Results are cached to avoid re-checking on every run. Nothing is fetched unless
    the script is run with --dictionary (one request per callsign not yet cached)."""

    cache_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'output', 'data', 'mw_cache.json')
    cache = {}
    if os.path.exists(cache_path):
        with open(cache_path, 'r') as f:
            cache = json.load(f)

    # Determine which callsigns still need checking
    to_check = [cs for cs in callsigns if cs not in cache] if fetch else []
    print(f"  {len(cache):,} cached, {len(to_check):,} to check")

    if to_check:
        import requests
        session = requests.Session()
        session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) '
                          'AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
        })

        def check_word(cs):
            word = cs.strip().lower()
            url = f'https://www.merriam-webster.com/dictionary/{quote(word)}'
            try:
                r = session.get(url, timeout=8, allow_redirects=True)
                if r.status_code == 200:
                    # Check if MW redirected to a different word
                    final_path = r.url.split('/dictionary/')[-1] if '/dictionary/' in r.url else ''
                    requested_path = quote(word)
                    redirected = final_path.lower() != requested_path.lower()
                    return cs, {'url': r.url, 'redirect': redirected}
                return cs, None
            except Exception:
                return cs, None

        done = 0
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = {pool.submit(check_word, cs): cs for cs in to_check}
            for future in as_completed(futures):
                cs, url = future.result()
                cache[cs] = url
                done += 1
                if done % 50 == 0 or done == len(to_check):
                    print(f"    checked {done:,}/{len(to_check):,}")

        # Save updated cache
        os.makedirs(os.path.dirname(cache_path), exist_ok=True)
        with open(cache_path, 'w') as f:
            json.dump(cache, f, indent=2)

    found = sum(1 for v in cache.values() if v is not None)
    redirects = sum(1 for v in cache.values() if v is not None and v.get('redirect'))
    print(f"  {found:,} callsigns found in Merriam-Webster ({redirects:,} redirected)")
    return cache


def fmt(val):
    """HTML-escape a value."""
    return html_module.escape(str(val))


def generate_index_html(callsigns_df, total_rows, date_range, similar_pairs, mw_dict):
    """Generate the callsign index HTML page."""

    def make_details(dates):
        n = len(dates)
        if n == 0:
            return ''
        stacked = '<br>'.join(pd.Timestamp(d).strftime('%y%m%d') for d in dates)
        return f'<details><summary>{n}</summary>{stacked}</details>'

    def make_ncs_combined(ncs_dates, hfgcs_dates):
        """Merge NCS and HFGCS dates. HFGCS-only dates are highlighted yellow."""
        ncs_set = set(pd.Timestamp(d) for d in ncs_dates)
        hfgcs_set = set(pd.Timestamp(d) for d in hfgcs_dates)
        all_dates = sorted(ncs_set | hfgcs_set)
        n = len(all_dates)
        if n == 0:
            return ''
        lines = []
        ncs_count = 0
        hfgcs_only = 0
        for d in all_dates:
            ds = d.strftime('%y%m%d')
            if d in ncs_set:
                lines.append(ds)
                ncs_count += 1
            else:
                lines.append(f'<span class="hfgcs-only">{ds}</span>')
                hfgcs_only += 1
        stacked = '<br>'.join(lines)
        if hfgcs_only > 0 and ncs_count == 0:
            cls = ' hfgcs-only-summary'
        elif hfgcs_only > 0:
            cls = ' hfgcs-mixed-summary'
        else:
            cls = ''
        return f'<details><summary class="{cls}">{n}</summary>{stacked}</details>'

    cs_rows_html = []
    for _, row in callsigns_df.iterrows():
        cs = row['CALLSIGN']
        ncs_cell = make_ncs_combined(row['ncs_dates'], row['hfgcs_dates'])
        ct_cell = make_details(row['ct_dates'])
        e6_cell = make_details(row['e6_dates'])
        # Dictionary link
        entry = mw_dict.get(cs)
        if entry and isinstance(entry, dict):
            url = entry['url']
            if entry.get('redirect'):
                dict_cell = f'<a href="{url}" target="_blank" class="mw-pill redirect">redirect</a>'
            else:
                dict_cell = f'<a href="{url}" target="_blank" class="mw-pill direct">define</a>'
        else:
            dict_cell = ''
        cs_rows_html.append(f'''<tr>
  <td class="cs-name">{fmt(cs)}</td>
  <td class="days-col">{ncs_cell}</td>
  <td class="days-col">{ct_cell}</td>
  <td class="days-col">{e6_cell}</td>
  <td class="dict-col">{dict_cell}</td>
</tr>''')

    # Build similar pairs rows
    sim_rows_html = []
    for a, b, d in similar_pairs:
        sim_rows_html.append(f'''<tr>
  <td class="cs-name">{fmt(a)}</td>
  <td class="cs-name">{fmt(b)}</td>
  <td class="num">{d}</td>
</tr>''')

    html = f'''<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <title>HFGCS Callsign Index</title>
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <style>
    :root {{
      --bg: #0f1220;
      --fg: #e6e6eb;
      --muted: #9aa0b4;
      --link: #7aa2ff;
      --hover: #a5b9ff;
      --border: #2a2f4a;
      --card-bg: #171b2e;
    }}

    * {{ box-sizing: border-box; }}

    html, body {{ height: 100%; }}

    body {{
      margin: 0;
      font-family: "SF Mono", "Fira Code", "Cascadia Code", "Consolas", "Liberation Mono", monospace;
      background: var(--bg);
      color: var(--fg);
      line-height: 1.4;
      /* Page itself doesn't scroll — the table body scrolls inside its tab,
         which keeps the title, tabs, search bar and column headers frozen. */
      height: 100dvh;
      overflow: hidden;
    }}

    main {{
      max-width: 1100px;
      padding: 1rem 1.5rem 0.75rem;
      margin: 0 auto;
      height: 100dvh;
      display: flex;
      flex-direction: column;
    }}

    /* Title and stats share one line to save vertical space. */
    .page-head {{
      display: flex;
      align-items: baseline;
      flex-wrap: wrap;
      gap: 0.2rem 0.75rem;
      margin-bottom: 0.6rem;
    }}

    h1 {{
      font-size: 1.25rem;
      font-weight: 600;
      margin: 0;
    }}

    .subtitle {{
      color: var(--muted);
      font-size: 0.8rem;
      margin: 0;
    }}

    /* Tabs */
    .tabs {{
      display: flex;
      gap: 0;
      margin-bottom: 0.6rem;
      border-bottom: 1px solid var(--border);
    }}

    .tab {{
      padding: 0.5rem 1.2rem;
      background: transparent;
      color: var(--muted);
      border: none;
      border-bottom: 2px solid transparent;
      cursor: pointer;
      font-family: inherit;
      font-size: 0.875rem;
      font-weight: 500;
      transition: all 0.15s;
    }}

    .tab:hover {{ color: var(--hover); }}
    .tab.active {{ color: var(--link); border-bottom-color: var(--link); }}

    .tab-content {{ display: none; }}
    /* Active tab fills the leftover height; only its table body scrolls. */
    .tab-content.active {{ display: flex; flex-direction: column; flex: 1; min-height: 0; }}

    /* Search */
    .search-bar {{
      display: flex;
      align-items: center;
      flex-wrap: wrap;
      gap: 0.5rem 1rem;
      margin-bottom: 0.6rem;
      position: relative;  /* anchors the ? help popover */
    }}

    /* Search help "?" + popover — same component as the DTCP gallery. */
    .search-help {{
      width: 1.15rem;
      height: 1.15rem;
      border-radius: 50%;
      border: 1px solid var(--muted);
      background: transparent;
      color: var(--muted);
      font-size: 0.7rem;
      font-family: inherit;
      line-height: 1;
      display: flex;
      align-items: center;
      justify-content: center;
      cursor: pointer;
      flex-shrink: 0;
      padding: 0;
      margin-left: -0.6rem;  /* sit close to the input, not a full gap away */
    }}
    .search-help:hover {{ color: var(--fg); border-color: var(--fg); }}

    .search-info {{
      display: none;
      position: absolute;
      top: calc(100% + 8px);
      left: 0;
      width: 330px;
      max-width: calc(100vw - 2rem);
      background: #141728;
      border: 1px solid var(--border);
      border-radius: 6px;
      padding: 0.65rem 0.8rem;
      font-size: 0.75rem;
      line-height: 1.55;
      color: var(--muted);
      box-shadow: 0 12px 40px rgba(0,0,0,0.5);
      z-index: 20;
      /* The rest of this page is monospace; the hint prose is not, so the
         <code> bits stand out the way they do in the DTCP gallery. */
      font-family: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
    }}
    .search-info.open {{ display: block; }}
    /* Show instantly on hover of the ? (and stay while reading) */
    .search-help:hover + .search-info,
    .search-info:hover {{ display: block; }}
    /* Invisible bridge over the 8px gap so the pointer can travel into the box */
    .search-info::before {{
      content: '';
      position: absolute;
      top: -9px;
      left: 0;
      right: 0;
      height: 9px;
    }}
    .search-info code {{
      white-space: nowrap;
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
      color: var(--fg);
    }}
    .search-info p {{ margin: 0; }}
    .search-info p + p {{ margin-top: 0.45rem; }}

    .search-bar input {{
      flex: 1 1 220px;
      max-width: 400px;
      padding: 0.5rem 0.75rem;
      background: var(--card-bg);
      border: 1px solid var(--border);
      border-radius: 4px;
      color: var(--fg);
      font-family: inherit;
      font-size: 0.85rem;
      outline: none;
    }}

    .search-bar input:focus {{
      border-color: var(--link);
    }}

    .search-bar input::placeholder {{
      color: var(--muted);
    }}

    /* Table */
    table {{
      width: 100%;
      border-collapse: collapse;
      font-size: 0.82rem;
    }}

    thead th {{
      text-align: left;
      padding: 0.5rem 0.6rem;
      color: var(--muted);
      font-weight: 600;
      font-size: 0.75rem;
      text-transform: uppercase;
      letter-spacing: 0.04em;
      user-select: none;
      white-space: nowrap;
      /* Freeze the column-header row at the top of the scrolling table body.
         box-shadow stands in for the bottom border, which sticky + collapsed
         borders would otherwise drop on scroll. */
      position: sticky;
      top: 0;
      z-index: 2;
      background: var(--bg);
      box-shadow: inset 0 -2px 0 var(--border);
    }}

    thead th.sortable {{
      cursor: pointer;
    }}

    thead th:hover {{
      color: var(--fg);
    }}

    thead th .sort-arrow {{
      margin-left: 0.3em;
      opacity: 0.4;
    }}

    thead th.sorted .sort-arrow {{
      opacity: 1;
      color: var(--link);
    }}

    tbody tr {{
      border-bottom: 1px solid rgba(42, 47, 74, 0.5);
    }}

    tbody tr:hover {{
      background: rgba(122, 162, 255, 0.04);
    }}

    /* Whole Index row is a click target (expands all its date lists). */
    #cs-table tbody tr {{
      cursor: pointer;
    }}

    td {{
      padding: 0.45rem 0.6rem;
      vertical-align: top;
    }}

    .num {{
      text-align: center;
      font-variant-numeric: tabular-nums;
    }}

    .cs-name {{
      font-weight: 600;
      white-space: nowrap;
    }}

    .days-col {{
      color: var(--muted);
      font-size: 0.75rem;
      white-space: nowrap;
      line-height: 1.6;
    }}

    .days-col summary {{
      cursor: pointer;
      list-style: none;
      display: flex;
      align-items: center;
      background: var(--card-bg);
      border: 1px solid var(--border);
      border-radius: 4px;
      padding: 0.25em 0.8em;
      color: var(--link);
      font-size: 0.75rem;
      width: 11em;
      justify-content: space-between;
    }}

    .days-col summary::-webkit-details-marker {{
      display: none;
    }}

    .days-col summary::after {{
      content: "\\25B6";
      font-size: 0.55em;
      opacity: 0.6;
      transition: transform 0.15s;
    }}

    .days-col details[open] summary::after {{
      transform: rotate(90deg);
    }}

    .days-col details[open] summary {{
      margin-bottom: 0.3em;
    }}

    /* Sits at the right end of the search row rather than on its own line. */
    .count-display {{
      color: var(--muted);
      font-size: 0.78rem;
      margin-left: auto;
      white-space: nowrap;
    }}

    /* HFGCS-only dates (in the CALLSIGNS sheet but never observed in traffic).
       These are the weaker evidence, so they recede below the confirmed dates
       rather than outshouting them — faded grey, no bold. */
    .hfgcs-only {{
      color: #6e7488;
    }}

    .days-col summary.hfgcs-only-summary {{
      background: rgba(154, 160, 180, 0.07);
      border-color: rgba(154, 160, 180, 0.25);
      color: #7d8397;
    }}

    .days-col summary.hfgcs-mixed-summary {{
      background: rgba(154, 160, 180, 0.04);
      border-color: var(--border);
      color: var(--link);
    }}

    /* Dictionary column */
    .dict-col {{
      vertical-align: top;
      white-space: nowrap;
    }}

    .mw-pill {{
      display: inline-block;
      text-decoration: none;
      font-size: 0.75rem;
      padding: 0.25em 0.8em;
      width: 7em;
      text-align: center;
      border-radius: 4px;
      border: 1px solid;
      transition: opacity 0.15s;
    }}

    .mw-pill:hover {{
      opacity: 0.75;
    }}

    .mw-pill.direct {{
      background: rgba(92, 184, 92, 0.15);
      border-color: rgba(92, 184, 92, 0.4);
      color: #5cb85c;
    }}

    .mw-pill.redirect {{
      background: rgba(240, 173, 78, 0.15);
      border-color: rgba(240, 173, 78, 0.4);
      color: #f0ad4e;
    }}

    /* Distance toggle */
    .dist-toggle {{
      display: flex;
      gap: 0;
      border: 1px solid var(--border);
      border-radius: 4px;
      overflow: hidden;
    }}

    .dist-btn {{
      background: transparent;
      color: var(--muted);
      border: none;
      border-right: 1px solid var(--border);
      padding: 0.35em 0.9em;
      font-family: inherit;
      font-size: 0.78rem;
      cursor: pointer;
      transition: all 0.15s;
    }}

    .dist-btn:last-child {{
      border-right: none;
    }}

    .dist-btn:hover {{
      color: var(--fg);
    }}

    .dist-btn.active {{
      background: var(--link);
      color: #0f1220;
      font-weight: 600;
    }}

    /* Responsive */
    .table-wrap {{
      flex: 1;
      min-height: 0;
      overflow: auto;
      -webkit-overflow-scrolling: touch;
    }}

    @media (max-width: 768px) {{
      main {{ padding: 1rem; }}
      h1 {{ font-size: 1.1rem; }}
      .subtitle {{ font-size: 0.72rem; }}
      table {{ font-size: 0.72rem; }}
      td, th {{ padding: 0.3rem 0.4rem; }}
      .tab {{ padding: 0.4rem 0.8rem; font-size: 0.78rem; }}
      .search-bar input {{ max-width: 100%; font-size: 0.78rem; }}
      .days-col summary {{ width: 8em; padding: 0.2em 0.6em; font-size: 0.68rem; }}
      .mw-pill {{ width: 5.5em; font-size: 0.68rem; padding: 0.2em 0.5em; }}
      .dist-btn {{ padding: 0.3em 0.7em; font-size: 0.72rem; }}
      .count-display {{ font-size: 0.7rem; }}
    }}

    @media (max-width: 480px) {{
      main {{ padding: 0.6rem; }}
      h1 {{ font-size: 0.95rem; }}
      .subtitle {{ font-size: 0.62rem; }}
      table {{ font-size: 0.65rem; }}
      td, th {{ padding: 0.25rem 0.3rem; }}
      thead th {{ font-size: 0.6rem; letter-spacing: 0; }}
      .tab {{ padding: 0.35rem 0.6rem; font-size: 0.7rem; }}
      .search-bar input {{ font-size: 0.72rem; padding: 0.4rem 0.6rem; }}
      .days-col summary {{ width: 6.5em; padding: 0.15em 0.5em; font-size: 0.6rem; }}
      .days-col {{ font-size: 0.62rem; }}
      .mw-pill {{ width: 4.5em; font-size: 0.6rem; padding: 0.15em 0.4em; }}
      .dist-btn {{ padding: 0.25em 0.5em; font-size: 0.65rem; }}
      .count-display {{ font-size: 0.62rem; }}
      .cs-name {{ font-size: 0.65rem; }}
    }}
  </style>
</head>
<body>
<main>
  <div class="page-head">
    <h1>HFGCS Callsign Index</h1>
    <p class="subtitle">{len(callsigns_df):,} callsigns across {total_rows:,} messages &middot; {date_range}</p>
  </div>

  <div class="tabs">
    <button class="tab active" onclick="switchTab('index')">Index</button>
    <button class="tab" onclick="switchTab('similar')">Similar ({len(similar_pairs)})</button>
  </div>

  <!-- INDEX TAB -->
  <div id="tab-index" class="tab-content active">
    <div class="search-bar">
      <input type="text" id="cs-search" placeholder="Callsign or date (YYMMDD)..." autocomplete="off" spellcheck="false" oninput="filterTable('cs-table', 'cs-search', 'cs-count', 'callsigns')">
      <button class="search-help" id="search-help" title="Search help">?</button>
      <div class="search-info" id="search-info">
        <p><code>CALLSIGN</code> — any part of a name: <code>ACID</code> lists every ACID callsign. <code>_</code> stands in for a space, so <code>ACID_RAIN</code> and <code>ACID RAIN</code> are the same search.</p>
        <p><code>YYMMDD</code> — the date lists are searchable too. <code>2404</code> finds every callsign used in April 2024, <code>260715</code> singles out that day. Four digits (<code>YYMM</code>) is the reliable partial; shorter ones can land mid-date.</p>
        <p>A date matches whether it came from the NCS, Comm Test or E6 column — it does not tell you which.</p>
        <p><code>define</code> / <code>redirect</code> — filter by dictionary result, e.g. <code>redirect</code> lists the callsigns Merriam-Webster sends somewhere else.</p>
        <p>Searches work as URL parameters too: <code>?MEDALLION</code>, <code>?ACID_RAIN</code>, <code>?2404</code>. The address bar tracks whatever you type, so any search is a link.</p>
        <p>Just start typing — no click needed. <code>Esc</code> clears, and clicking a row opens all of its date lists at once.</p>
      </div>
      <div class="count-display" id="cs-count">Showing {len(callsigns_df):,} callsigns</div>
    </div>
    <div class="table-wrap">
    <table id="cs-table">
      <thead>
        <tr>
          <th class="sortable sorted" onclick="sortTable('cs-table', 0, 'str')">Callsign <span class="sort-arrow">&#9650;</span></th>
          <th>NCS</th>
          <th>Comm Test</th>
          <th>E6</th>
          <th>Dict</th>
        </tr>
      </thead>
      <tbody>
        {"".join(cs_rows_html)}
      </tbody>
    </table>
    </div>
  </div>

  <!-- SIMILAR TAB -->
  <div id="tab-similar" class="tab-content">
    <div class="search-bar">
      <input type="text" id="sim-search" placeholder="Search pairs..." oninput="filterSimilar()">
      <div class="dist-toggle">
        <button class="dist-btn active" data-dist="all" onclick="setDistFilter('all')">All</button>
        <button class="dist-btn" data-dist="1" onclick="setDistFilter('1')">Dist 1</button>
        <button class="dist-btn" data-dist="2" onclick="setDistFilter('2')">Dist 2</button>
      </div>
      <div class="count-display" id="sim-count">Showing {len(similar_pairs):,} pairs</div>
    </div>
    <div class="table-wrap">
    <table id="sim-table">
      <thead>
        <tr>
          <th class="sortable sorted" onclick="sortTable('sim-table', 0, 'str')">Callsign A <span class="sort-arrow">&#9650;</span></th>
          <th class="sortable" onclick="sortTable('sim-table', 1, 'str')">Callsign B <span class="sort-arrow">&#9650;</span></th>
          <th class="sortable" onclick="sortTable('sim-table', 2, 'num')">Dist <span class="sort-arrow">&#9650;</span></th>
        </tr>
      </thead>
      <tbody>
        {"".join(sim_rows_html)}
      </tbody>
    </table>
    </div>
  </div>

</main>

<script>
function switchTab(name) {{
  // Carry the current search term across tabs so Index and Similar behave as
  // one shared search rather than two independent boxes.
  const prev = activeSearchInput();
  const term = prev ? prev.value : '';
  document.querySelectorAll('.tab-content').forEach(el => el.classList.remove('active'));
  document.querySelectorAll('.tab').forEach(el => el.classList.remove('active'));
  document.getElementById('tab-' + name).classList.add('active');
  event.target.classList.add('active');
  const next = activeSearchInput();
  if (next && next.value !== term) {{
    next.value = term;
    next.dispatchEvent(new Event('input'));  // run the new tab's filter (+ URL sync)
  }}
}}

let currentDistFilter = 'all';

function setDistFilter(val) {{
  currentDistFilter = val;
  document.querySelectorAll('.dist-btn').forEach(b => {{
    b.classList.toggle('active', b.dataset.dist === val);
  }});
  filterSimilar();
}}

function filterSimilar() {{
  // A typed '_' matches a space, same convention as the Index search.
  const raw = document.getElementById('sim-search').value;
  const query = raw.toLowerCase().replace(/_/g, ' ');
  const rows = document.querySelectorAll('#sim-table tbody tr');
  let visible = 0;
  rows.forEach(row => {{
    const text = row.textContent.toLowerCase();
    const dist = row.cells[2].textContent.trim();
    const matchText = text.includes(query);
    const matchDist = currentDistFilter === 'all' || dist === currentDistFilter;
    const show = matchText && matchDist;
    row.style.display = show ? '' : 'none';
    if (show) visible++;
  }});
  document.getElementById('sim-count').textContent = 'Showing ' + visible.toLocaleString() + ' pairs';
  // Shared search: mirror the term to the URL from this tab too.
  syncSearchURL(raw);
}}

function filterTable(tableId, inputId, countId, label) {{
  const raw = document.getElementById(inputId).value;
  // A typed '_' matches a space, mirroring the URL convention (ACID_RAIN -> ACID RAIN).
  const query = raw.toLowerCase().replace(/_/g, ' ');
  const rows = document.querySelectorAll('#' + tableId + ' tbody tr');
  let visible = 0;
  rows.forEach(row => {{
    const text = row.textContent.toLowerCase();
    const match = text.includes(query);
    row.style.display = match ? '' : 'none';
    if (match) visible++;
  }});
  document.getElementById(countId).textContent = 'Showing ' + visible.toLocaleString() + ' ' + label;
  // Mirror the Index search into the URL so the current search stays shareable.
  if (inputId === 'cs-search') syncSearchURL(raw);
}}

function sortTable(tableId, colIdx, type) {{
  const table = document.getElementById(tableId);
  const tbody = table.querySelector('tbody');
  const rows = Array.from(tbody.querySelectorAll('tr'));
  const th = table.querySelectorAll('thead th.sortable')[
    Array.from(table.querySelectorAll('thead th')).filter(h => h.classList.contains('sortable')).indexOf(
      table.querySelectorAll('thead th')[colIdx]
    )
  ] || table.querySelectorAll('thead th')[colIdx];

  const asc = !th.classList.contains('sorted-asc');

  table.querySelectorAll('thead th').forEach(h => {{
    h.classList.remove('sorted', 'sorted-asc', 'sorted-desc');
  }});
  th.classList.add('sorted', asc ? 'sorted-asc' : 'sorted-desc');
  const arrow = th.querySelector('.sort-arrow');
  if (arrow) arrow.innerHTML = asc ? '&#9650;' : '&#9660;';

  rows.sort((a, b) => {{
    let va = a.cells[colIdx].textContent.trim();
    let vb = b.cells[colIdx].textContent.trim();
    if (type === 'num') {{
      va = parseFloat(va) || 0;
      vb = parseFloat(vb) || 0;
      return asc ? va - vb : vb - va;
    }}
    return asc ? va.localeCompare(vb) : vb.localeCompare(va);
  }});

  rows.forEach(row => tbody.appendChild(row));
}}

// Return the search input belonging to whichever tab is currently active.
function activeSearchInput() {{
  const tab = document.querySelector('.tab-content.active');
  return tab ? tab.querySelector('input[type="text"]') : null;
}}

// The active tab's table body is the only thing that scrolls. Forward wheel
// events that land anywhere else (title, tabs, search bar, page margins) into
// it, so the index scrolls no matter where the pointer sits.
document.addEventListener('wheel', e => {{
  const wrap = document.querySelector('.tab-content.active .table-wrap');
  if (!wrap) return;
  // Already over the scroller — let the browser handle it natively.
  if (e.target.closest('.table-wrap') === wrap) return;
  const factor = e.deltaMode === 1 ? 16 : (e.deltaMode === 2 ? wrap.clientHeight : 1);
  wrap.scrollTop += e.deltaY * factor;
  wrap.scrollLeft += e.deltaX * factor;
  e.preventDefault();
}}, {{ passive: false }});

// Hijack Ctrl/Cmd+F to focus the active tab's search instead of the browser's,
// and route any bare printable keystroke straight into that search box —
// just start typing anywhere on the page. Esc clears the active search
// (same as the DTCP gallery), whether or not the box is focused.
document.addEventListener('keydown', e => {{
  const input = activeSearchInput();
  if (!input) return;
  if (e.key === 'Escape') {{
    e.preventDefault();
    _searchInfo.classList.remove('open');
    input.value = '';
    input.dispatchEvent(new Event('input'));
    input.blur();
    return;
  }}
  if (document.activeElement === input) return;
  const findCombo = (e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'f';
  const printable = e.key.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey;
  if (findCombo) {{
    e.preventDefault();
    input.focus();
    input.select();
  }} else if (printable) {{
    e.preventDefault();
    input.focus();
    input.value += e.key;
    input.dispatchEvent(new Event('input'));
  }} else if (e.key === 'Backspace') {{
    e.preventDefault();
    input.focus();
    input.value = input.value.slice(0, -1);
    input.dispatchEvent(new Event('input'));
  }}
}});

// Help popover: the ? shows on hover (CSS) and sticks open on click.
const _searchInfo = document.getElementById('search-info');
document.getElementById('search-help').addEventListener('click', e => {{
  e.stopPropagation();
  _searchInfo.classList.toggle('open');
}});
document.addEventListener('click', e => {{
  if (!e.target.closest('.search-bar')) _searchInfo.classList.remove('open');
}});

// Clicking anywhere on an Index row toggles every <details> in that row as
// one unit: open all if any is closed, else close all. A click on a count
// pill (<summary>) is treated the same — its native single-column toggle is
// suppressed so the row always moves together. Links keep navigating, and a
// drag that selects text doesn't toggle.
document.querySelector('#cs-table tbody').addEventListener('click', e => {{
  if (e.target.closest('a')) return;
  const row = e.target.closest('tr');
  if (!row) return;
  const sel = window.getSelection();
  if (sel && sel.type === 'Range') return;
  const dets = row.querySelectorAll('details');
  if (!dets.length) return;
  e.preventDefault();
  const openAll = Array.from(dets).some(d => !d.open);
  dets.forEach(d => d.open = openAll);
}});

// Keep the Index search mirrored in the URL as a bare query, matching the
// dtcp_gallery convention: callsign_index.html?MEDALLION. replaceState keeps
// each keystroke out of the Back history; an empty box drops the '?' again.
// encodeURIComponent covers callsigns with spaces, e.g. ?TEST%20CORD.
function syncSearchURL(raw) {{
  const v = raw.trim();
  // Spaces render as underscores for a clean link (?ACID_RAIN, not ?ACID%20RAIN);
  // no real callsign contains '_', so it round-trips unambiguously.
  const slug = encodeURIComponent(v).replace(/%20/g, '_');
  history.replaceState(null, '', v ? '?' + slug : location.pathname);
}}

// On load, preload the Index search from that bare ?VALUE and filter the
// table. Dispatching 'input' reuses the same handler a keystroke fires (which
// re-syncs the URL). Runs inline — the input and table above are already
// parsed — and a malformed %-escape is swallowed rather than thrown.
(function initSearchFromURL() {{
  let q;
  try {{ q = decodeURIComponent(location.search.slice(1)); }}
  catch (_) {{ return; }}
  q = q.replace(/_/g, ' ').trim();  // underscores in the URL stand in for spaces
  if (!q) return;
  const input = document.getElementById('cs-search');
  if (!input) return;
  input.value = q;
  input.dispatchEvent(new Event('input'));
}})();
</script>
</body>
</html>'''

    return html


# ===========================================================================
# MAIN — always builds BOTH artifacts
# ===========================================================================

def build_calendar(output_dir):
    """Build output/callsign_calendar.html."""
    print("\n=== CALENDAR ===")
    unified, other_usage = load_unified_callsigns()

    by_ymd = {}
    for d, cs in unified.items():
        by_ymd[(d.year, d.month, d.day)] = cs

    unique_cells = find_uniques(by_ymd, other_usage)
    print(f"{len(unique_cells)} unique callsigns found (appear only once)")

    video_urls = load_video_dates()
    html = generate_calendar_html(unified, unique_cells, video_urls)

    output_path = os.path.join(output_dir, 'callsign_calendar.html')
    with open(output_path, 'w', encoding='utf-8') as f:
        f.write(html)
    print(f"Calendar written to: {output_path}")


def build_index(output_dir):
    """Build output/callsign_index.html."""
    print("\n=== INDEX ===")
    df = load_data()

    total_rows = len(df)
    min_date = df['DATE_DT'].min().strftime('%Y-%m-%d')
    max_date = df['DATE_DT'].max().strftime('%Y-%m-%d')
    date_range = f"{min_date} to {max_date}"

    ct_df, hf_df = load_comm_tests()

    print("\nBuilding callsign index...")
    cs_df = build_callsign_index(df, ct_df, hf_df)
    print(f"  {len(cs_df):,} unique callsigns")

    print("\nLooking up dictionary entries...")
    mw_dict = lookup_dictionary(cs_df['CALLSIGN'].tolist(), fetch='--dictionary' in sys.argv)

    print("\nFinding similar callsigns (edit distance ≤ 2)...")
    similar_pairs = find_similar_callsigns(cs_df['CALLSIGN'].tolist())
    print(f"  {len(similar_pairs):,} similar pairs found")

    print("\nGenerating HTML...")
    html = generate_index_html(cs_df, total_rows, date_range, similar_pairs, mw_dict)

    output_path = os.path.join(output_dir, 'callsign_index.html')
    with open(output_path, 'w', encoding='utf-8') as f:
        f.write(html)
    print(f"Callsign index written to: {output_path}")
    print(f"  {len(cs_df):,} callsigns | {total_rows:,} messages")


def main():
    output_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'output')
    os.makedirs(output_dir, exist_ok=True)

    build_calendar(output_dir)
    build_index(output_dir)

    print("\nDone — both artifacts written.")


if __name__ == '__main__':
    main()
