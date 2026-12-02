"""Generate a 24-hour HFGCS activity bar chart from the most recent data.

Stacked bars by PR group, with E6B broadcasts (E6 column == '?') hatched.
"""

from datetime import datetime, timezone

import pandas as pd
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
from matplotlib.patches import Patch
from pathlib import Path

import eam_data

OUT_PATH = Path(eam_data.OUTPUT_DIR) / 'last24h_activity.png'

GROUP_COLORS = {
    1: '#06b050',
    2: '#ff9000',
    3: '#ffcc00',
    4: '#ff0467',
    5: '#9063cd',
    0: '#8a8a8a',
}
E6_HATCH = '////'


def load_pr_groups():
    df = eam_data.read_groups()
    df['PREFIX'] = df['PREFIX'].astype(str).str.strip()
    df['YEAR'] = df['YEAR'].astype(int)
    df['GROUP'] = df['GROUP'].astype(int)
    return df.sort_values(['PREFIX', 'YEAR'])


def resolve_group(pr_df, prefix, year):
    rows = pr_df[(pr_df['PREFIX'] == prefix) & (pr_df['YEAR'] <= year)]
    if rows.empty:
        return 0
    return int(rows.iloc[-1]['GROUP'])


def main():
    df = eam_data.read_log()
    df['DT'] = pd.to_datetime(
        df['DATE'].astype(str) + ' ' + df['UTC'].astype(str),
        format='%Y.%m.%d %H:%M:%S', errors='coerce')
    df = df.dropna(subset=['DT'])
    df['PR'] = df['PR'].astype(str).str.strip()

    # Anchor the window to the actual wall-clock time (UTC) at script run,
    # not the timestamp of the most recent message. Empty hours at the right
    # edge then legitimately represent "nothing heard yet".
    now_utc = pd.Timestamp(datetime.now(timezone.utc)).tz_localize(None)
    latest_msg = df['DT'].max()
    if eam_data.workbook() is None:          # the sample log is old: end the window at its last message
        now_utc = latest_msg.ceil('h')
    start = now_utc - pd.Timedelta(hours=72)
    latest = now_utc
    win = df[(df['DT'] >= start) & (df['DT'] <= latest)].copy()
    win = win[~win['PR'].str.contains('%', na=False)]
    win = win[~win['PR'].isin(['_', '__', 'nan'])]

    pr_df = load_pr_groups()
    win['Group'] = win.apply(
        lambda r: resolve_group(pr_df, r['PR'], r['DT'].year), axis=1)
    win['E6B'] = win['E6'].astype(str).str.strip() == '?'

    plt.style.use('dark_background')
    plt.rcParams['hatch.color'] = 'black'
    plt.rcParams['hatch.linewidth'] = 1.2

    fig, ax = plt.subplots(figsize=(16, 6))

    # Hourly counts split by (Group, E6B)
    hourly = (win.set_index('DT').groupby(
        [pd.Grouper(freq='h'), 'Group', 'E6B']).size()
        .unstack(['Group', 'E6B'], fill_value=0))
    full_idx = pd.date_range(
        start.floor('h'), latest.ceil('h'), freq='h', inclusive='left')
    hourly = hourly.reindex(full_idx, fill_value=0)

    bar_width = pd.Timedelta(hours=1).total_seconds() / 86400 * 0.9
    bottom = [0] * len(hourly)
    # Stack: non-E6B first (solid), then E6B on top (hatched), per group
    for g in sorted({c[0] for c in hourly.columns}):
        for is_e6b in (False, True):
            if (g, is_e6b) not in hourly.columns:
                continue
            vals = hourly[(g, is_e6b)].values
            if vals.sum() == 0:
                continue
            ax.bar(hourly.index, vals, width=bar_width, bottom=bottom,
                   color=GROUP_COLORS.get(g, GROUP_COLORS[0]),
                   edgecolor='black', linewidth=0.6,
                   hatch=E6_HATCH if is_e6b else None, align='edge')
            bottom = [b + v for b, v in zip(bottom, vals)]

    ax.set_xlim(start, latest)
    # Pick a tick cadence that keeps labels readable for any window size
    span_hours = (latest - start).total_seconds() / 3600
    if span_hours <= 24:
        major_step, minor_step = 2, 1
    elif span_hours <= 48:
        major_step, minor_step = 4, 1
    elif span_hours <= 96:
        major_step, minor_step = 6, 2
    elif span_hours <= 168:  # 1 week
        major_step, minor_step = 12, 3
    else:
        major_step, minor_step = 24, 6
    ax.xaxis.set_major_locator(mdates.HourLocator(interval=major_step))
    ax.xaxis.set_minor_locator(mdates.HourLocator(interval=minor_step))
    # ConciseDateFormatter shows HH:MM on every tick and adds the date
    # as a second-line offset only when the day changes (at midnight).
    concise = mdates.ConciseDateFormatter(
        ax.xaxis.get_major_locator(),
        formats=['%Y', '%b', '%d %b', '%H:%M', '%H:%M', '%S.%f'],
        zero_formats=['', '%Y', '%b', '%d %b', '%H:%M', '%H:%M'],
        offset_formats=['', '%Y', '%b %Y', '%d %b %Y', '%d %b %Y', '%d %b %Y %H:%M'],
    )
    ax.xaxis.set_major_formatter(concise)
    ax.tick_params(colors='white')
    ax.set_xlabel('UTC', color='white', fontsize=11)
    ax.set_ylabel('messages / hour', color='white', fontsize=11)
    ax.grid(True, axis='y', linestyle='--', alpha=0.35, color='grey')
    ax.set_axisbelow(True)
    for s in ax.spines.values():
        s.set_visible(False)

    title = (f"HFGCS — Last {int(round(span_hours))}h of EAM activity  "
             f"({start.strftime('%Y-%m-%d %H:%M')}Z → "
             f"{latest.strftime('%Y-%m-%d %H:%M')}Z)")
    ax.set_title(title, color='white', fontsize=14, fontweight='bold', pad=10)

    # Legend: one entry per group + an E6B indicator
    present_groups = sorted(win['Group'].unique())
    handles = []
    for g in present_groups:
        prefixes = sorted(win[win['Group'] == g]['PR'].unique())
        label = (f'Group {g}: {", ".join(prefixes)}' if g
                 else f'Uncategorized: {", ".join(prefixes)}')
        handles.append(Patch(facecolor=GROUP_COLORS.get(g, GROUP_COLORS[0]),
                             edgecolor='black', label=label))
    handles.append(Patch(facecolor='white', edgecolor='black',
                         hatch=E6_HATCH, label='E6B broadcast'))
    ax.legend(handles=handles, loc='upper left', bbox_to_anchor=(1.002, 1),
              facecolor='#111', edgecolor='white', labelcolor='white',
              fontsize=9, framealpha=0.9)

    e6_count = int(win['E6B'].sum())
    # A transmission = one callsign sending at one timestamp (may carry multiple messages)
    tx_count = win.groupby(['DT', 'CALLSIGN']).ngroups
    if pd.notna(latest_msg):
        gap = now_utc - latest_msg
        gap_hours = gap.total_seconds() / 3600
        if gap_hours < 1:
            gap_str = f"{int(gap.total_seconds() // 60)} min"
        elif gap_hours < 24:
            gap_str = f"{gap_hours:.1f} h"
        else:
            gap_str = f"{gap_hours / 24:.1f} d"
        last_seen = f"last msg {latest_msg.strftime('%Y-%m-%d %H:%M')}Z ({gap_str} ago)"
    else:
        last_seen = "no messages in window"
    summary = (f"{len(win)} messages   |   {tx_count} transmissions   |   "
               f"{e6_count} messages from E6Bs   |   "
               f"{win['MESSAGE'].nunique()} unique EAMs   |   "
               f"{win['CALLSIGN'].nunique()} callsigns   |   {last_seen}")
    fig.text(0.5, 0.01, summary, ha='center', color='#cfcfcf', fontsize=10)

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    plt.savefig(OUT_PATH, dpi=160, bbox_inches='tight',
                facecolor=fig.get_facecolor())
    plt.close(fig)
    print(f"Wrote {OUT_PATH}")
    print(f"Window: {start} → {latest}")
    print(f"Rows: {len(win)}   E6B: {e6_count}")


if __name__ == '__main__':
    main()
