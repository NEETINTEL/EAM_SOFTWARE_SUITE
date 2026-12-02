"""Where the scripts in this folder get their data.

If a workbook named SHORTWAVES.xlsx sits next to the scripts (or the EAM_WORKBOOK
environment variable points at one), its sheets are used: SET-ALL (the message log),
PR_GROUPS (which group each prefix belongs to, by year) and CALLSIGNS (the daily
callsign list). Otherwise the three sample CSV files in this folder are read:
shortwaves.csv, pr_groups.csv and callsigns.csv.
"""
import os

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
OUTPUT_DIR = os.path.join(HERE, 'output')


def workbook():
    """Path of the workbook, or None when the sample CSV files are in use"""
    for p in (os.environ.get('EAM_WORKBOOK'), os.path.join(HERE, 'SHORTWAVES.xlsx')):
        if p and os.path.isfile(p):
            return p
    return None


def source():
    return workbook() or os.path.join(HERE, 'shortwaves.csv')


def read_log():
    """The message log, one row per broadcast (the SET-ALL sheet)"""
    wb = workbook()
    if wb:
        return pd.read_excel(wb, sheet_name='SET-ALL', header=0)
    df = pd.read_csv(os.path.join(HERE, 'shortwaves.csv'), dtype=str, keep_default_na=True)
    df['LN'] = pd.to_numeric(df['LN'], errors='coerce')
    hhmm = df['UTC'].str.fullmatch(r'\d{1,2}:\d{2}', na=False)        # the workbook's times carry seconds
    df.loc[hhmm, 'UTC'] = df.loc[hhmm, 'UTC'] + ':00'
    return df


def read_groups():
    """Prefix groups: PREFIX, YEAR, GROUP, NOTES. A row means "from this year on, this prefix is in this group\""""
    wb = workbook()
    if wb:
        df = pd.read_excel(wb, sheet_name='PR_GROUPS')
    else:
        df = pd.read_csv(os.path.join(HERE, 'pr_groups.csv'), dtype={'PREFIX': str})
    df['PREFIX'] = df['PREFIX'].astype(str)
    return df


def read_callsigns():
    """The daily callsign list with no header row: column 1 is the date, 2 the HFGCS callsign, 3 the comm test callsign"""
    wb = workbook()
    if wb:
        return pd.read_excel(wb, sheet_name='CALLSIGNS', header=None)
    return pd.read_csv(os.path.join(HERE, 'callsigns.csv'), header=None, dtype=str)


def output_path(*parts):
    """A path under ./output, with its folder made"""
    p = os.path.join(OUTPUT_DIR, *parts)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    return p
