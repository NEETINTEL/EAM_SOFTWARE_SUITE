# HFGCS EAM Analysis Toolkit

A suite of Python scripts for analyzing and contextualizing transcriptions of Emergency Action Messages (EAMs) as broadcast by the US military on the HFGCS. This toolkit provides baseline statistical analysis, visualization, pattern detection, and replication analysis capabilities. A sample dataset of transcriptions is provided for testing and to indicate expected format.

## Overview

There are two kinds of script here. The console scripts ask questions in the terminal and print or plot their answer. The page generators take no input and write a self-contained HTML page or an image into `output/`.

| Script | Kind | What it makes |
|---|---|---|
| `eam_characterfreqanalysis_.py` | console | Character statistics for message content, with charts |
| `eam_linegraph_.py` | console | Timeline plots and daily traffic charts, colored by prefix group |
| `eam_replicate_.py` | console | Repeating character sequences within messages |
| `eam_slider_.py` | console | Pseudo-BLAST comparison that finds local alignments between messages |
| `eam_last24h_.py` | generator | `output/last24h_activity.png`, an hourly bar chart of the most recent 72 hours |
| `eam_rebroadcast_timeline_.py` | generator | `output/rebroadcast_timeline.html`, every message that aired more than once, drawn on a time axis |
| `eam_callsigns_.py` | generator | `output/callsign_calendar.html` and `output/callsign_index.html` |
| `eam_messages_calendar_.py` | generator | `output/messages_calendar_2022_2026.html`, a wall calendar of daily traffic |
| `eam_linegraph_html_.py` | generator | `output/linegraph/`, one interactive traffic page per month |

## Usage

1. Install the dependencies: `pip install -r requirements.txt`
2. Run any script directly, for example `python3 eam_last24h_.py`

Every script runs against the sample data as it is. The console scripts have fairly robust instructions and printouts to walk you through usage.

## Details

### Character Frequency Analysis (`eam_characterfreqanalysis_.py`)
- Analyze character frequencies in message content
- Filter out specific digits (0, 1, 8, 9) and problematic characters
- Interactive analysis modes for digits, letters, and character combinations
- Consecutive character detection
- Statistical analysis with outlier detection

### Traffic Visualization (`eam_linegraph_.py`)
- Timeline scatter plots showing message distribution over time
- Stacked bar charts for daily message counts by prefix
- Date range processing for short, intermediate and long periods
- Prefix groups read from the group table, by year, so a prefix that is reused in a later year can belong to a different group
- Black & white mode for printing
- Flexible date input formats (YYMMDD, ranges, etc.)

### Pattern Replication (`eam_replicate_.py`)
- Detect repeating character sequences within messages
- Process the latest date's entries automatically
- Clipboard integration for ad-hoc analysis
- Analysis of a specific date

### Pseudo-BLAST Analysis (`eam_slider_.py`)
- Compare messages with a sliding window
- Find matching patterns between different messages of one prefix
- Configurable offset and minimum match threshold
- Results written to dated files with the alignment shown

### Last 72 hours (`eam_last24h_.py`)
An hourly bar chart of traffic by group, with messages sent by an E-6B hatched. With a live workbook the window ends at the current time. With the sample data it ends at the last message in the sample.

### Rebroadcast timeline (`eam_rebroadcast_timeline_.py`)
Finds every message that was aired at two or more distinct minutes and draws each one as a row of airings. The page markup and styling are in `rebroadcast_timeline_template.html`, and the script fills in the data.

### Callsigns (`eam_callsigns_.py`)
Builds a month-by-month calendar of the daily HFGCS callsign and an index of every callsign in the log, with the dates each was used and pairs of callsigns that are nearly the same. Run it with `--dictionary` to also check each callsign against Merriam-Webster. That makes one web request per callsign and keeps the results in `output/data/mw_cache.json`.

### Messages calendar (`eam_messages_calendar_.py`)
A wall calendar for 2022 to 2026 where each day shows its traffic by group. `calendar_day_mode.py` adds the light theme.

### Monthly traffic pages (`eam_linegraph_html_.py`)
The interactive version of the line graph: one page per month from 2022 to 2026 with a daily bar chart and a timeline, plus an index page.

The calendar and the monthly pages can link each day to a video if `output/data/dtcp_playlist_data.json` is present. Without it they print a warning and build the pages with no links.

## Data

`eam_data.py` is the one place the newer scripts load data from. It reads three CSV files from this folder:

| File | Contents |
|---|---|
| `shortwaves.csv` | The message log, one row per broadcast. The sample covers July to November 2023 |
| `pr_groups.csv` | Which group each prefix belongs to, by year. A row means the prefix is in that group from that year on |
| `callsigns.csv` | The daily callsign list for the sample months. It has no header row: the second column is the date, the third is the HFGCS callsign, and the fourth is the comm test callsign |

If you keep your log in an Excel workbook instead, name it `SHORTWAVES.xlsx` and put it beside the scripts, or set the `EAM_WORKBOOK` environment variable to its path. The scripts then read its `SET-ALL`, `PR_GROUPS` and `CALLSIGNS` sheets instead of the CSV files.

The message log has these columns:

| Column | Description |
|--------|-------------|
| DAY | Day of the week |
| DATE | Date in YYYY.MM.DD format |
| UTC | UTC time in HH:MM format |
| CALLSIGN | Station callsign |
| PR | Message prefix, the first two characters |
| MESSAGE | Message content |
| Q | Qualifier. `\` marks a disregarded broadcast, `*` a partial copy, `+` a message that is not 30 characters long, `>` a message directed to a named addressee |
| LN | Message length |
| SPECIFICATION | Addressee or other detail read with the message |
| E6 | Filled in when an E-6B is involved in the broadcast |
| NOTES, SOURCE, SET | Transcriber's notes, where the copy came from, and the collection period |

`eam_characterfreqanalysis_.py` reads `shortwaves.csv` directly.

## License

MIT. See [LICENSE](LICENSE).
