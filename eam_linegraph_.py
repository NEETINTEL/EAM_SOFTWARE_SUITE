import pandas as pd
import eam_data
import matplotlib.pyplot as plt
from datetime import datetime
from matplotlib.text import Text
from matplotlib.lines import Line2D
import matplotlib.colors as mcolors

# Configuration Constants
FONT_CONFIG = {
    'title': {'family': ['IBM Plex Sans Condensed', 'IBM Plex Sans'], 'size': '24', 'weight': 'bold'},
    'tick': {'family': ['AvantGarde LT'], 'weight': 'bold'}
}

# Group visual configuration (colors, markers, hatches)
GROUP_VISUAL_CONFIG = {
    'Group 1': {'base_hex': '#06b050', 'marker': 'o', 'hatch': None},
    'Group 2': {'base_hex': '#ff9000', 'marker': 's', 'hatch': '//'},
    'Group 3': {'base_hex': '#ffcc00', 'marker': '^', 'hatch': '\\\\'},
    'Group 4': {'base_hex': '#ff0467', 'marker': '*', 'hatch': '.....'},
    'Group 5': {'base_hex': '#9063cd', 'marker': 'D', 'hatch': 'xx'},
    'Uncategorized': {'base_hex': '#121930', 'marker': '.', 'hatch': None}
}

VALID_MARKERS = {'.', ',', 'o', 'v', '^', '<', '>', '1', '2', '3', '4', '8', 's', 'p', 'P', '*',
                 'h', 'H', '+', 'x', 'X', 'D', 'd', '|', '_'}
SHORT_PERIOD_THRESHOLD_DAYS = 31
INTERMEDIATE_PERIOD_THRESHOLD_DAYS = 90
ALPHA_STEP = 0.4

plt.style.use('dark_background')


class PrefixGroupManager:
    """Manages temporal prefix-to-group assignments loaded from Excel."""

    def __init__(self, excel_path=None, sheet_name='PR_GROUPS'):
        """Load prefix groups from Excel with temporal support."""
        self.assignments = self._load_assignments(excel_path, sheet_name)

    def _load_assignments(self, excel_path, sheet_name):
        """Load and structure prefix assignments from Excel."""
        try:
            df = eam_data.read_groups()

            # Validate required columns
            required_cols = ['PREFIX', 'YEAR', 'GROUP']
            if not all(col in df.columns for col in required_cols):
                raise ValueError(f"PR_GROUPS sheet must have columns: {required_cols}")

            # Structure: {prefix: [(year, group), ...]} sorted by year
            assignments = {}
            for _, row in df.iterrows():
                prefix = str(row['PREFIX']).strip()
                year = int(row['YEAR'])
                group = int(row['GROUP'])

                if prefix not in assignments:
                    assignments[prefix] = []
                assignments[prefix].append((year, group))

            # Sort each prefix's assignments by year
            for prefix in assignments:
                assignments[prefix].sort(key=lambda x: x[0])

            print(f"Loaded {len(assignments)} prefixes from {sheet_name}")
            return assignments

        except Exception as e:
            print(f"Error loading prefix groups: {e}")
            print("Falling back to empty assignments (all prefixes will be Uncategorized)")
            return {}

    def get_group(self, prefix, year):
        """
        Get group assignment for a prefix in a given year using temporal logic.

        Args:
            prefix: Two-character prefix (e.g., 'ZM')
            year: Year of the message

        Returns:
            Group number (1-5) or 0 for Uncategorized
        """
        if prefix not in self.assignments:
            return 0  # Uncategorized

        # Find all assignments where YEAR <= message year
        valid_assignments = [(y, g) for y, g in self.assignments[prefix] if y <= year]

        if not valid_assignments:
            return 0  # No assignment valid for this year

        # Take the most recent assignment
        _, group = max(valid_assignments, key=lambda x: x[0])
        return group

    def get_all_prefixes(self):
        """Get set of all known prefixes."""
        return set(self.assignments.keys())

    def get_prefixes_by_group(self, df_data, is_short_period, is_intermediate_period=False):
        """
        Organize prefixes by group for visualization, accounting for temporal assignments.

        Returns dict: {group_num: [prefixes]} sorted by recency
        """
        if df_data.empty:
            return {1: [], 2: [], 3: [], 4: [], 5: [], 0: []}

        # Get all unique (prefix, year) combinations in the data
        df_data['year'] = df_data['Datetime'].dt.year
        prefix_years = df_data[['Prefix', 'year']].drop_duplicates()

        # Map each prefix to its group(s) as seen in the data
        prefix_to_groups = {}
        for _, row in prefix_years.iterrows():
            prefix = row['Prefix']
            year = row['year']
            group = self.get_group(prefix, year)

            if prefix not in prefix_to_groups:
                prefix_to_groups[prefix] = set()
            prefix_to_groups[prefix].add(group)

        # Organize into group buckets
        groups = {1: [], 2: [], 3: [], 4: [], 5: [], 0: []}
        for prefix, group_set in prefix_to_groups.items():
            # If a prefix has been in multiple groups, assign to most recent
            # Get the most recent year for this prefix in the data
            prefix_data = df_data[df_data['Prefix'] == prefix]
            most_recent_year = prefix_data['year'].max()
            current_group = self.get_group(prefix, most_recent_year)
            groups[current_group].append(prefix)

        # Sort each group's prefixes by most recent appearance
        for group_num in groups:
            if groups[group_num]:
                groups[group_num] = self._sort_prefixes_by_recency(groups[group_num], df_data)

        return groups

    def _sort_prefixes_by_recency(self, prefixes, df_data):
        """Sort prefixes by most recent appearance in data."""
        if not prefixes or df_data.empty:
            return prefixes

        prefix_dates = {}
        for prefix in prefixes:
            prefix_data = df_data[df_data['Prefix'] == prefix]
            if not prefix_data.empty:
                prefix_dates[prefix] = prefix_data['Datetime'].max()
            else:
                prefix_dates[prefix] = pd.to_datetime('1900-01-01')

        return sorted(prefixes, key=lambda x: prefix_dates[x], reverse=True)


class DateProcessor:
    """Handles all date-related operations"""

    @staticmethod
    def is_short_period(start_date, end_date):
        return (end_date - start_date).days <= SHORT_PERIOD_THRESHOLD_DAYS

    @staticmethod
    def is_intermediate_period(start_date, end_date):
        days = (end_date - start_date).days
        return SHORT_PERIOD_THRESHOLD_DAYS < days <= INTERMEDIATE_PERIOD_THRESHOLD_DAYS

    @staticmethod
    def parse_compact_date(date_string):
        """Parse compact date formats: '24', '2401', '240115'"""
        if len(date_string) == 2:
            return 2000 + int(date_string), None, None
        elif len(date_string) == 4:
            return 2000 + int(date_string[:2]), int(date_string[2:]), None
        elif len(date_string) == 6:
            return 2000 + int(date_string[:2]), int(date_string[2:4]), int(date_string[4:])
        else:
            raise ValueError(f"Invalid date format: {date_string}")

    @staticmethod
    def format_date_label(date_obj, label_type='chart'):
        """Format date for different chart types"""
        if label_type == 'yaxis':
            day_abbr = date_obj.strftime('%a').upper()
            date_formatted = date_obj.strftime('%y%m%d')
            return Text(text=f"{day_abbr} {date_formatted}", fontweight='bold', color='white')
        else:  # chart
            day_abbr = date_obj.strftime('%a').upper()
            date_formatted = date_obj.strftime('%m%d')
            return f"{day_abbr}\n{date_formatted}"

    @staticmethod
    def get_month_boundaries(start_date, end_date):
        """Get the first day of each month within the date range"""
        current_date = pd.to_datetime(f"{start_date.year}-{start_date.month}-01").date()
        boundaries = []

        while current_date <= end_date:
            if current_date >= start_date:
                boundaries.append(current_date)
            if current_date.month == 12:
                current_date = current_date.replace(year=current_date.year + 1, month=1)
            else:
                current_date = current_date.replace(month=current_date.month + 1)

        return boundaries

    @staticmethod
    def get_week_boundaries(start_date, end_date):
        """Get Monday of each week within the date range with ISO week numbers"""
        current_date = start_date - pd.Timedelta(days=start_date.weekday())
        boundaries = []

        while current_date <= end_date:
            if current_date >= start_date:
                iso_year, iso_week, _ = current_date.isocalendar()
                month_abbr = current_date.strftime('%b').upper()
                boundaries.append((current_date, f"W{iso_week:02d}\n{month_abbr}"))
            current_date += pd.Timedelta(days=7)

        return boundaries


class DataProcessor:
    """Handles data loading, filtering, and preprocessing"""

    @staticmethod
    def process_datetime_columns(df_input):
        """Extract and standardize datetime processing with robust error handling"""
        df_processed = df_input.copy()
        original_count = len(df_processed)

        # Convert Date to string format if it's not already
        if df_processed['Date'].dtype == 'datetime64[ns]':
            df_processed['Date_str'] = df_processed['Date'].dt.strftime('%Y.%m.%d')
        else:
            df_processed['Date_str'] = df_processed['Date'].astype(str)

        # Convert Time to string format with improved error handling
        def safe_time_format(time_val):
            """Safely format time values to HH:MM string format"""
            if pd.isna(time_val):
                return ''

            # If it's already a string, return as-is (assuming it's in correct format)
            if isinstance(time_val, str):
                return str(time_val)

            # If it has strftime method (datetime-like object)
            if hasattr(time_val, 'strftime'):
                try:
                    return time_val.strftime('%H:%M')
                except:
                    return str(time_val)

            # For other types, convert to string
            return str(time_val)

        time_column = df_processed['Time']
        if hasattr(time_column, 'dt'):
            # Pandas datetime series
            df_processed['Time_str'] = time_column.dt.strftime('%H:%M')
        else:
            # Apply safe formatting for mixed or string types
            df_processed['Time_str'] = time_column.apply(safe_time_format)

        # Combine date and time strings, then convert to datetime with error handling
        df_processed['DateTime_combined'] = df_processed['Date_str'] + ' ' + df_processed['Time_str']

        # Function to safely parse datetime
        def safe_datetime_parse(datetime_str):
            try:
                # First try the expected format (with seconds)
                return pd.to_datetime(datetime_str, format='%Y.%m.%d %H:%M:%S')
            except (ValueError, TypeError):
                try:
                    # Try without seconds (legacy format)
                    return pd.to_datetime(datetime_str, format='%Y.%m.%d %H:%M')
                except (ValueError, TypeError):
                    try:
                        # Try pandas' flexible parsing
                        return pd.to_datetime(datetime_str, errors='coerce')
                    except:
                        return pd.NaT

        # Apply safe parsing
        df_processed['Datetime'] = df_processed['DateTime_combined'].apply(safe_datetime_parse)

        # Remove rows with invalid datetime entries
        invalid_datetime_mask = df_processed['Datetime'].isna()
        invalid_count = invalid_datetime_mask.sum()

        if invalid_count > 0:
            print(f"Warning: Found {invalid_count} rows with invalid DATE/UTC entries - these will be skipped.")
            df_processed = df_processed[~invalid_datetime_mask].copy()

        # Only proceed with datetime operations on valid entries
        if len(df_processed) > 0:
            df_processed['Date'] = df_processed['Datetime'].dt.date
            df_processed['Time_minutes'] = df_processed['Datetime'].dt.hour * 60 + df_processed['Datetime'].dt.minute
            df_processed['DateOnly'] = df_processed['Datetime'].dt.date
            df_processed['Year'] = df_processed['Datetime'].dt.year
            df_processed['Month'] = df_processed['Datetime'].dt.month
        else:
            print("Error: No valid datetime entries found in the data.")
            # Return empty dataframe with required columns
            return pd.DataFrame(columns=['Date', 'Time', 'Callsign', 'Prefix', 'Q', 'Message',
                                       'Datetime', 'Time_minutes', 'DateOnly', 'Year', 'Month'])

        # Clean up temporary columns
        df_processed = df_processed.drop(['Date_str', 'Time_str', 'DateTime_combined'], axis=1, errors='ignore')

        final_count = len(df_processed)
        if invalid_count > 0:
            print(f"Successfully processed {final_count} rows (skipped {invalid_count} invalid entries).")

        return df_processed

    @staticmethod
    def apply_filtering(df_input, exclude_percent=True, exclude_backslash_entries=False, exclude_duplicate_entries=False, e6_filter='all'):
        """
        Apply all filtering operations in one pass

        e6_filter options:
            'all' - Show all messages (default)
            'exclude' - Exclude E6B traffic
            'only' - Show only E6B traffic
        """
        original_count = len(df_input)
        df_filtered = df_input.copy()

        # Filter out % messages by default
        if exclude_percent:
            prefix_mask = (
                ~df_filtered['Prefix'].astype(str).str.contains('%', na=False) &
                (df_filtered['Prefix'].astype(str) != '_') &
                (df_filtered['Prefix'].astype(str) != '__')
            )
            df_filtered = df_filtered[prefix_mask].copy()

        # Filter backslashes
        if exclude_backslash_entries:
            backslash_mask = ~df_filtered['Q'].astype(str).str.contains('\\\\', na=False)
            df_filtered = df_filtered[backslash_mask].copy()

        # Filter E6 traffic
        # E6 column logic:
        #   - Empty/NaN = no E6B involvement
        #   - Contains "(FOR)" = message TO E6B (not FROM E6B)
        #   - Other value = message FROM E6B
        if e6_filter == 'exclude':
            # Exclude messages FROM E6Bs (keep empty and "(FOR)" messages)
            e6_mask = df_filtered['E6'].isna() | df_filtered['E6'].astype(str).str.contains('\\(FOR\\)', na=False)
            df_filtered = df_filtered[e6_mask].copy()
        elif e6_filter == 'only':
            # Only messages FROM E6Bs (has value but NOT "(FOR)")
            e6_mask = df_filtered['E6'].notna() & ~df_filtered['E6'].astype(str).str.contains('\\(FOR\\)', na=False)
            df_filtered = df_filtered[e6_mask].copy()
        # else: 'all' - no filtering

        # Filter duplicates
        if exclude_duplicate_entries:
            df_filtered['CallsignMessage'] = df_filtered['Callsign'].astype(str) + '|' + df_filtered['Message'].astype(str)
            df_filtered['DuplicateKey'] = df_filtered['DateOnly'].astype(str) + '|' + df_filtered['CallsignMessage']
            duplicate_mask = df_filtered.duplicated(subset=['DuplicateKey'], keep='first')
            df_filtered = df_filtered[~duplicate_mask].copy()
            df_filtered = df_filtered.drop(['CallsignMessage', 'DuplicateKey'], axis=1, errors='ignore')

        print(f"\nFiltered from {original_count} lines to {len(df_filtered)} lines.")
        return df_filtered


class StyleProcessor:
    """Handles styling and grouping operations"""

    @staticmethod
    def setup_prefix_styling(df_data, prefix_manager, is_short_period, is_intermediate_period=False):
        """
        Setup prefix-to-group mapping and alpha values using PrefixGroupManager.

        Returns:
            - prefix_to_group: {prefix: group_name}
            - prefix_color: {prefix: hex_color}
            - prefix_alpha_timeline: {prefix: alpha_value}
            - prefix_alpha_bar: {prefix: alpha_value}
        """
        if df_data.empty:
            return {}, {}, {}, {}

        # Get prefixes organized by group
        groups_dict = prefix_manager.get_prefixes_by_group(df_data, is_short_period, is_intermediate_period)

        # Build mappings
        prefix_to_group = {}
        prefix_color = {}
        prefix_alpha_timeline = {}
        prefix_alpha_bar = {}

        for group_num, prefixes in groups_dict.items():
            if group_num == 0:
                group_name = 'Uncategorized'
            else:
                group_name = f'Group {group_num}'

            group_config = GROUP_VISUAL_CONFIG[group_name]

            for idx, prefix in enumerate(prefixes):
                prefix_to_group[prefix] = group_name
                prefix_color[prefix] = group_config['base_hex']

                if group_name == 'Uncategorized':
                    prefix_alpha_timeline[prefix] = 0.799
                    prefix_alpha_bar[prefix] = 1.0
                else:
                    # Progressive alpha based on recency
                    if is_short_period or is_intermediate_period:
                        alpha_timeline = 0.799 - idx * ALPHA_STEP
                        prefix_alpha_timeline[prefix] = max(0.1, alpha_timeline)

                        alpha_bar = 1.0 - idx * ALPHA_STEP
                        prefix_alpha_bar[prefix] = max(0.1, alpha_bar)
                    else:
                        prefix_alpha_timeline[prefix] = 0.8
                        prefix_alpha_bar[prefix] = 1.0

        return prefix_to_group, prefix_color, prefix_alpha_timeline, prefix_alpha_bar

    @staticmethod
    def create_legend_handles(prefix_to_group_mapping, prefix_manager, df_data, daily_counts=None,
                             bw_mode=False, is_bar_chart=False):
        """Create legend handles with consistent formatting"""
        legend_handles = []

        # Organize prefixes by group
        groups_dict = prefix_manager.get_prefixes_by_group(df_data, False, False)

        for group_num in sorted(groups_dict.keys()):
            prefixes = groups_dict[group_num]

            if not prefixes:
                continue

            if group_num == 0:
                group_name = 'Uncategorized'
                group_title = 'Uncategorized'
            else:
                group_name = f'Group {group_num}'
                group_title = f'Group {group_num}'

            # Filter prefixes for legend based on data availability
            if is_bar_chart and daily_counts is not None:
                group_prefixes_with_data = [
                    p for p in prefixes
                    if p in daily_counts.columns and daily_counts[p].sum() > 0 and '%' not in str(p)
                ]
            else:
                group_prefixes_with_data = [p for p in prefixes if '%' not in str(p)]

            if not group_prefixes_with_data:
                continue

            # Reverse for legend display (most recent last)
            group_prefixes_with_data.reverse()

            # Wrap prefix text
            wrapped_lines = []
            for i in range(0, len(group_prefixes_with_data), 4):
                line_text = ', '.join(group_prefixes_with_data[i:i+4])
                if i + 4 < len(group_prefixes_with_data):
                    line_text += ','
                wrapped_lines.append(line_text)
            prefix_text = '\n'.join(wrapped_lines)
            label_text = f'{group_title}\n{prefix_text}'

            # Create legend handle
            group_config = GROUP_VISUAL_CONFIG[group_name]
            legend_marker = group_config['marker'] if bw_mode else 's'
            legend_edge_color = 'white' if bw_mode else None
            legend_line_width = 0.5 if bw_mode else 0

            legend_handles.append(
                Line2D([], [], marker=legend_marker, linestyle='',
                       color=group_config['base_hex'], label=label_text,
                       markeredgecolor=legend_edge_color,
                       markeredgewidth=legend_line_width,
                       markersize=15)
            )

        return legend_handles

    @staticmethod
    def apply_font_styling(plot_obj):
        """Apply consistent font styling to plot elements"""
        for label in plot_obj.gca().get_xticklabels():
            label.set_fontfamily(FONT_CONFIG['tick']['family'])
            label.set_fontweight(FONT_CONFIG['tick']['weight'])
        for label in plot_obj.gca().get_yticklabels():
            label.set_fontfamily(FONT_CONFIG['tick']['family'])
            label.set_fontweight(FONT_CONFIG['tick']['weight'])


class PlotCreator:
    """Handles plot creation"""

    @staticmethod
    def create_timeline_plot(df_data, dates_sorted, date_to_y, prefix_manager,
                           prefix_color_mapping, prefix_alpha_timeline_mapping, is_short_period,
                           bw_mode, period_start, period_end, include_percent, secret_marker=None,
                           is_intermediate_period=False):
        """Create the timeline scatter plot"""
        plt.figure(figsize=(16, 10))

        if df_data.empty:
            print("No data to plot")
            return

        # Get prefixes organized by group
        groups_dict = prefix_manager.get_prefixes_by_group(df_data, is_short_period, is_intermediate_period)

        # Plot data points grouped by group number
        for group_num in sorted(groups_dict.keys()):
            prefixes = groups_dict[group_num]
            if not prefixes:
                continue

            if group_num == 0:
                group_name = 'Uncategorized'
            else:
                group_name = f'Group {group_num}'

            group_config = GROUP_VISUAL_CONFIG[group_name]

            for prefix in prefixes:
                subset_data = df_data[df_data['Prefix'] == prefix]
                if subset_data.empty:
                    continue

                # Determine marker shape
                if secret_marker is not None:
                    marker_shape = secret_marker
                else:
                    if bw_mode:
                        marker_shape = group_config['marker']
                    elif not is_short_period and not is_intermediate_period:
                        marker_shape = '_'
                    else:
                        marker_shape = 'd'

                # Plot with appropriate styling
                if bw_mode:
                    plt.scatter(
                        subset_data['Time_minutes'], subset_data['y'],
                        color=prefix_color_mapping[prefix], s=150,
                        alpha=prefix_alpha_timeline_mapping[prefix],
                        marker=marker_shape, edgecolors='black', linewidths=0.6
                    )
                else:
                    plt.scatter(
                        subset_data['Time_minutes'], subset_data['y'],
                        color=prefix_color_mapping[prefix], s=50,
                        alpha=prefix_alpha_timeline_mapping[prefix],
                        marker=marker_shape
                    )

        PlotCreator._setup_timeline_styling(dates_sorted, date_to_y, is_short_period,
                                          period_start, period_end, include_percent, bw_mode, is_intermediate_period)

        # Add legend
        prefix_to_group = {p: (f'Group {prefix_manager.get_group(p, df_data["Year"].max())}' if prefix_manager.get_group(p, df_data["Year"].max()) > 0 else 'Uncategorized') for p in df_data['Prefix'].unique()}
        legend_handles = StyleProcessor.create_legend_handles(prefix_to_group, prefix_manager, df_data, bw_mode=bw_mode)
        plt.legend(handles=legend_handles, title='Groups', bbox_to_anchor=(1.05, 1),
                   loc='upper left', facecolor='black', edgecolor='white',
                   labelcolor='white', title_fontsize=12, fontsize=10)

        plt.tight_layout()
        plt.show()

    @staticmethod
    def create_bar_chart(df_data, complete_dates, prefix_manager, prefix_color_mapping,
                        prefix_alpha_bar_mapping, is_short_period, bw_mode, period_start,
                        period_end, include_percent, is_intermediate_period=False):
        """Create the stacked bar chart"""
        # Prepare data efficiently
        if len(df_data) > 0:
            daily_counts_raw = df_data.groupby(['Date', 'Prefix']).size().unstack(fill_value=0)
            daily_counts = daily_counts_raw.reindex(complete_dates, fill_value=0)
            all_prefixes_in_data = set(df_data['Prefix'].unique())
            for prefix in all_prefixes_in_data:
                if prefix not in daily_counts.columns:
                    daily_counts[prefix] = 0
        else:
            daily_counts = pd.DataFrame(index=complete_dates)
            all_prefixes_in_data = set()

        plt.figure(figsize=(16, 10))

        # Draw bars in chronological order (most recent first within each group)
        bottom_values = [0] * len(daily_counts)
        bar_width = 1
        use_edges = is_short_period or is_intermediate_period

        # Get prefixes organized by group
        groups_dict = prefix_manager.get_prefixes_by_group(df_data, is_short_period, is_intermediate_period)

        # Process groups in order
        for group_num in sorted(groups_dict.keys()):
            prefixes = groups_dict[group_num]
            if not prefixes:
                continue

            if group_num == 0:
                group_name = 'Uncategorized'
            else:
                group_name = f'Group {group_num}'

            group_config = GROUP_VISUAL_CONFIG[group_name]

            for prefix in prefixes:
                if prefix not in daily_counts.columns:
                    continue

                values = daily_counts[prefix].values

                if values.sum() == 0:
                    continue

                # Prepare styling
                hatch_pattern = group_config['hatch'] if bw_mode else None
                face_color = mcolors.to_rgba(prefix_color_mapping[prefix], alpha=prefix_alpha_bar_mapping[prefix])

                bar_kwargs = {
                    'color': face_color,
                    'width': bar_width,
                    'hatch': hatch_pattern
                }

                if use_edges:
                    bar_kwargs.update({'edgecolor': 'black', 'linewidth': 1.5})

                plt.bar(range(len(daily_counts)), values, bottom=bottom_values, **bar_kwargs)
                bottom_values = [b + v for b, v in zip(bottom_values, values)]

        PlotCreator._setup_bar_chart_styling(daily_counts, is_short_period, period_start,
                                           period_end, include_percent, bw_mode, complete_dates, is_intermediate_period)

        # Add legend
        prefix_to_group = {p: (f'Group {prefix_manager.get_group(p, df_data["Year"].max())}' if prefix_manager.get_group(p, df_data["Year"].max()) > 0 else 'Uncategorized') for p in all_prefixes_in_data}
        legend_handles = StyleProcessor.create_legend_handles(prefix_to_group, prefix_manager, df_data,
                                                             daily_counts, bw_mode, is_bar_chart=True)
        plt.legend(handles=legend_handles, title='Groups', bbox_to_anchor=(1.05, 1), loc='upper left',
                   facecolor='black', edgecolor='white', labelcolor='white', title_fontsize=12, fontsize=10)

        plt.tight_layout()
        plt.show()

    @staticmethod
    def _setup_timeline_styling(dates_sorted, date_to_y, is_short_period, period_start,
                              period_end, include_percent, bw_mode, is_intermediate_period=False):
        """Setup styling for timeline plot"""
        plt.xlabel('Time (UTC)', color='white', fontsize=12, fontproperties=FONT_CONFIG['title'])
        plt.ylabel('Date', color='white', fontsize=12, fontproperties=FONT_CONFIG['title'])

        title_text = 'HFGCS Daily Traffic Timeline'
        if include_percent:
            title_text += ' (% Mode)'
        if bw_mode:
            title_text += ' (BW Mode)'

        plot_title = plt.title(title_text, color='white', fontproperties=FONT_CONFIG['title'])
        plot_title.set_fontstretch('condensed')

        # Smart y-axis labeling
        if is_intermediate_period:
            # Week-based labeling for intermediate periods
            week_boundaries = DateProcessor.get_week_boundaries(period_start, period_end)
            y_positions = []
            y_labels = []

            for boundary_date, week_label in week_boundaries:
                if boundary_date in date_to_y:
                    y_positions.append(date_to_y[boundary_date])
                    y_labels.append(Text(text=week_label, fontweight='bold', color='white'))

            plt.yticks(y_positions, y_labels)

            for pos in y_positions:
                plt.axhline(y=pos, color='grey', linestyle=':', alpha=0.3)
        elif not is_short_period:
            month_boundaries = DateProcessor.get_month_boundaries(period_start, period_end)
            y_positions = []
            y_labels = []

            for boundary_date in month_boundaries:
                if boundary_date in date_to_y:
                    y_positions.append(date_to_y[boundary_date])
                    month_label = boundary_date.strftime('%b %Y').upper()
                    y_labels.append(Text(text=month_label, fontweight='bold', color='white'))

            plt.yticks(y_positions, y_labels)

            for pos in y_positions:
                plt.axhline(y=pos, color='grey', linestyle=':', alpha=0.3)
        else:
            y_tick_labels = [DateProcessor.format_date_label(d, 'yaxis') for d in dates_sorted[::-1]]
            plt.yticks(range(len(dates_sorted)), y_tick_labels)

            reversed_dates_timeline = dates_sorted[::-1]
            for i, date_val in enumerate(reversed_dates_timeline):
                if date_val.weekday() >= 5:
                    plt.gca().get_yticklabels()[i].set_color('#ffffff')
                    plt.gca().get_yticklabels()[i].set_alpha(0.8)

        plt.xlim(-30, 1470)
        plt.xticks(ticks=range(0, 1441, 60), labels=[f'{h:02d}:00' for h in range(0, 25, 1)], color='white')

        if len(dates_sorted) > 0:
            y_padding = 1.0
            plt.ylim(-y_padding, len(dates_sorted) - 1 + y_padding)
        else:
            plt.ylim(-0.5, 0.5)

        StyleProcessor.apply_font_styling(plt)
        plt.gca().tick_params(axis='both', which='both', length=0)
        plt.grid(True, which='both', linestyle='--', alpha=0.5, color='grey')

    @staticmethod
    def _setup_bar_chart_styling(daily_counts, is_short_period, period_start, period_end,
                               include_percent, bw_mode, complete_dates, is_intermediate_period=False):
        """Setup styling for bar chart"""
        plt.xlabel('Date', color='white', fontsize=12, fontproperties=FONT_CONFIG['title'])
        plt.ylabel('Number of Messages', color='white', fontsize=12, fontproperties=FONT_CONFIG['title'])

        if len(daily_counts) > 0:
            max_total = daily_counts.sum(axis=1).max()
            plt.ylim(0, max_total * 1.1)

        title_text = 'HFGCS Messages per Day by Group'
        if include_percent:
            title_text += ' (% Mode)'
        if bw_mode:
            title_text += ' (BW Mode)'

        plot_title = plt.title(title_text, color='white', fontproperties=FONT_CONFIG['title'])
        plot_title.set_fontstretch('condensed')

        # Smart x-axis labeling
        num_bars = len(daily_counts)
        plt.xlim(-0.5, num_bars - 0.5)

        if is_intermediate_period:
            # Week-based labeling for intermediate periods
            week_boundaries = DateProcessor.get_week_boundaries(period_start, period_end)
            x_positions = []
            x_labels = []

            for boundary_date, week_label in week_boundaries:
                if boundary_date in complete_dates:
                    x_position = complete_dates.index(boundary_date)
                    x_positions.append(x_position)
                    x_labels.append(week_label)

            plt.xticks(x_positions, x_labels, color='white')

            for pos in x_positions:
                plt.axvline(x=pos, color='grey', linestyle=':', alpha=0.3)
        elif not is_short_period:
            month_boundaries = DateProcessor.get_month_boundaries(period_start, period_end)
            x_positions = []
            x_labels = []

            for boundary_date in month_boundaries:
                if boundary_date in complete_dates:
                    x_position = complete_dates.index(boundary_date)
                    x_positions.append(x_position)
                    month_label = boundary_date.strftime('%b\n%Y').upper()
                    x_labels.append(month_label)

            plt.xticks(x_positions, x_labels, color='white')

            for pos in x_positions:
                plt.axvline(x=pos, color='grey', linestyle=':', alpha=0.3)
        else:
            date_labels_chart = [DateProcessor.format_date_label(date_val, 'chart') for date_val in daily_counts.index]
            plt.xticks(range(num_bars), date_labels_chart, color='white')

            for i, date_val in enumerate(daily_counts.index):
                if date_val.weekday() >= 5:
                    plt.gca().get_xticklabels()[i].set_color('#ffffff')
                    plt.gca().get_xticklabels()[i].set_alpha(0.8)

        StyleProcessor.apply_font_styling(plt)
        plt.grid(True, axis='y', linestyle='--', alpha=0.5, color='grey')

        for spine in plt.gca().spines.values():
            spine.set_visible(False)
        plt.gca().tick_params(axis='both', which='both', length=0)


class UserInterface:
    """Handles user input and interaction"""

    @staticmethod
    def parse_user_input(user_input_str):
        """Parse user input for special modes and markers"""
        secret_marker_found = None
        initial_date_found = None

        # Check for date + marker combinations (e.g., "2507 x")
        choice_parts = user_input_str.split()
        if len(choice_parts) == 2:
            potential_date, potential_marker = choice_parts
            if potential_marker in VALID_MARKERS:
                try:
                    DateProcessor.parse_compact_date(potential_date)
                    secret_marker_found = potential_marker
                    initial_date_found = potential_date
                    return "", False, False, secret_marker_found, initial_date_found, False
                except ValueError:
                    pass

        # Check for marker with exclamation mark only (e.g., "d!")
        if len(user_input_str) == 2 and user_input_str.endswith('!') and user_input_str[0] in VALID_MARKERS:
            secret_marker_found = user_input_str[0]
            return "", False, False, secret_marker_found, None, False

        # Parse special modes
        include_percent_flag = user_input_str == "%"
        bw_mode_flag = user_input_str.lower() == "bw"
        use_detailed_flag = user_input_str not in ["", "%", "bw"]

        return user_input_str, include_percent_flag, bw_mode_flag, secret_marker_found, initial_date_found, use_detailed_flag


def process_date_range_input(user_date_input, main_df, latest_year, latest_month,
                           include_percent_flag, exclude_backslashes_flag,
                           exclude_duplicates_flag, e6_filter_mode, df_raw):
    """Process user date input and return filtered dataframe and date range info"""
    secret_marker_detected = None

    # Handle % re-inclusion in expanded mode
    if '%' in user_date_input and not include_percent_flag:
        df_with_percent = df_raw[['DATE', 'UTC', 'CALLSIGN', 'PR', 'Q', 'MESSAGE', 'E6']].copy()
        df_with_percent.columns = ['Date', 'Time', 'Callsign', 'Prefix', 'Q', 'Message', 'E6']
        df_with_percent = DataProcessor.process_datetime_columns(df_with_percent)
        main_df = DataProcessor.apply_filtering(df_with_percent, exclude_percent=False,
                       exclude_backslash_entries=exclude_backslashes_flag,
                       exclude_duplicate_entries=exclude_duplicates_flag,
                       e6_filter=e6_filter_mode)
        include_percent_flag = True
        user_date_input = user_date_input.replace('%', '').strip()

    # Check for marker specification at the end of input
    input_parts = user_date_input.split()
    if len(input_parts) > 0:
        last_part = input_parts[-1]
        if len(last_part) == 2 and last_part.endswith('!') and last_part[0] in VALID_MARKERS:
            secret_marker_detected = last_part[0]
            print(f"Marker '{secret_marker_detected}' will be used for timeline plots.")
            user_date_input = ' '.join(input_parts[:-1]).strip()
            input_parts = user_date_input.split() if user_date_input else []
        elif len(last_part) == 1 and last_part in VALID_MARKERS:
            secret_marker_detected = last_part
            print(f"Marker '{secret_marker_detected}' will be used for timeline plots.")
            user_date_input = ' '.join(input_parts[:-1]).strip()
            input_parts = user_date_input.split() if user_date_input else []

    # Parse date input
    if not user_date_input:
        df_filtered = main_df[(main_df['Year'] == latest_year) & (main_df['Month'] == latest_month)].copy()
        period_start_date = pd.to_datetime(f"{latest_year}-{latest_month}-01").date()
        period_end_date = (pd.to_datetime(f"{latest_year}-{latest_month}-01") + pd.offsets.MonthEnd(0)).date()
        date_description = pd.to_datetime(f"{latest_year}-{latest_month}-01").strftime('%B %Y')
    else:
        input_parts = user_date_input.split()

        if len(input_parts) == 1:
            selected_year, selected_month, selected_day = DateProcessor.parse_compact_date(input_parts[0])

            if selected_month is None:
                df_filtered = main_df[main_df['Year'] == selected_year].copy()
                period_start_date = pd.to_datetime(f"{selected_year}-01-01").date()
                period_end_date = pd.to_datetime(f"{selected_year}-12-31").date()
                date_description = str(selected_year)
            elif selected_day is None:
                df_filtered = main_df[(main_df['Year'] == selected_year) & (main_df['Month'] == selected_month)].copy()
                period_start_date = pd.to_datetime(f"{selected_year}-{selected_month}-01").date()
                period_end_date = (pd.to_datetime(f"{selected_year}-{selected_month}-01") + pd.offsets.MonthEnd(0)).date()
                date_description = pd.to_datetime(f"{selected_year}-{selected_month}-01").strftime('%B %Y')
            else:
                target_date = pd.to_datetime(f"{selected_year}-{selected_month:02d}-{selected_day:02d}")
                df_filtered = main_df[main_df['Datetime'].dt.date == target_date.date()].copy()
                period_start_date = target_date.date()
                period_end_date = target_date.date()
                date_description = target_date.strftime('%B %d, %Y')

        elif len(input_parts) == 2:
            start_year, start_month, start_day = DateProcessor.parse_compact_date(input_parts[0])
            end_year, end_month, end_day = DateProcessor.parse_compact_date(input_parts[1])

            if start_day is not None:
                period_start_date = pd.to_datetime(f"{start_year}-{start_month:02d}-{start_day:02d}").date()
            elif start_month is not None:
                period_start_date = pd.to_datetime(f"{start_year}-{start_month:02d}-01").date()
            else:
                period_start_date = pd.to_datetime(f"{start_year}-01-01").date()

            if end_day is not None:
                period_end_date = pd.to_datetime(f"{end_year}-{end_month:02d}-{end_day:02d}").date()
            elif end_month is not None:
                period_end_date = (pd.to_datetime(f"{end_year}-{end_month:02d}-01") + pd.offsets.MonthEnd(0)).date()
            else:
                period_end_date = pd.to_datetime(f"{end_year}-12-31").date()

            df_filtered = main_df[(main_df['Datetime'].dt.date >= period_start_date) &
                           (main_df['Datetime'].dt.date <= period_end_date)].copy()

            if period_start_date == period_end_date:
                date_description = period_start_date.strftime('%B %d, %Y')
            elif period_start_date.year == period_end_date.year:
                if period_start_date.month == period_end_date.month:
                    date_description = f"{period_start_date.strftime('%B %d')} - {period_end_date.strftime('%d, %Y')}"
                else:
                    date_description = f"{period_start_date.strftime('%B %d')} - {period_end_date.strftime('%B %d, %Y')}"
            else:
                date_description = f"{period_start_date.strftime('%B %d, %Y')} - {period_end_date.strftime('%B %d, %Y')}"

    return df_filtered, period_start_date, period_end_date, date_description, secret_marker_detected, include_percent_flag


# =============================================================================
# MAIN EXECUTION
# =============================================================================

def main():
    # Step 1: Load the data with error handling
    excel_file_path = eam_data.source()
    sheet_name = 'SET-ALL'

    try:
        # Initialize prefix group manager
        prefix_manager = PrefixGroupManager(excel_file_path, 'PR_GROUPS')

        # Load main data
        df_raw = eam_data.read_log()
        main_df = df_raw[['DATE', 'UTC', 'CALLSIGN', 'PR', 'Q', 'MESSAGE', 'E6']].copy()
        main_df.columns = ['Date', 'Time', 'Callsign', 'Prefix', 'Q', 'Message', 'E6']
        print(f"Successfully loaded {len(main_df)} lines from {excel_file_path}")
    except Exception as e:
        print(f"Error loading data from {excel_file_path}: {e}")
        exit(1)

    # Step 2: Process user options
    print("\n" + "="*60)
    print("PROCESSING OPTIONS")
    print("="*60)
    print("Input NULL for express mode:")
    print("  • Processes most recent month in dataset")
    print("  • Includes all duplicate messages")
    print("  • Includes all disregards")
    print("")
    print("Input % or BW for special options:")
    print("  • % reincludes % lines and mangled prefixes")
    print("  • BW enables greyscale compatibility")
    print("")
    print("Input ANY for additional options:")
    print("  • Choosing whether to exclude duplicates")
    print("  • Choosing whether to exclude disregards")
    print("  • Specifying a date range for the report")
    print("="*60)

    user_input_raw = input("Input: ")

    # Parse user input
    parsed_result = UserInterface.parse_user_input(user_input_raw)
    parsed_input = parsed_result[0]
    include_percent_flag = parsed_result[1]
    bw_mode_flag = parsed_result[2]
    secret_marker_detected = parsed_result[3]
    initial_date_detected = parsed_result[4]
    use_detailed_options_flag = len(parsed_result) > 5 and parsed_result[5]

    if include_percent_flag or bw_mode_flag or secret_marker_detected or initial_date_detected:
        if secret_marker_detected:
            print(f"\nSpecial marker input detected: '{secret_marker_detected}' will be used for timeline plots.")
        if initial_date_detected:
            print(f"Date input detected: {initial_date_detected}")
        if include_percent_flag:
            print("Processing with % entries included.")
        if bw_mode_flag:
            print("Greyscale compatibility enabled.")
        parsed_input = ""

    if parsed_input == "":
        print(f"\nExpress mode activated{' with special options' if any([include_percent_flag, bw_mode_flag, secret_marker_detected, initial_date_detected]) else ''}.")
    else:
        print("\nDetailed options mode activated.")

    # Step 3: Process datetime columns
    main_df = DataProcessor.process_datetime_columns(main_df)

    # Check if we have any valid data after datetime processing
    if len(main_df) == 0:
        print("No valid data found after processing. Exiting.")
        exit(1)

    # Step 4: Apply filtering
    exclude_backslashes_flag = False
    exclude_duplicates_flag = False
    e6_filter_mode = 'all'

    if use_detailed_options_flag:
        # Check for backslashes
        backslash_count = main_df['Q'].astype(str).str.contains('\\\\', na=False).sum()
        if backslash_count > 0:
            print(f"\nFound {backslash_count} lines containing '\\' in Q column out of {len(main_df)} lines.")
            print(f"This represents {(backslash_count/len(main_df))*100:.1f}% of the data.")
            exclude_choice = input("Input NULL to include these lines, or input X to exclude them.\nInput: ").strip().lower()
            exclude_backslashes_flag = exclude_choice == 'x'
            if exclude_backslashes_flag:
                print(f"{backslash_count} lines excluded.")

        # Check for duplicates
        main_df_temp = main_df.copy()
        main_df_temp['CallsignMessage'] = main_df_temp['Callsign'].astype(str) + '|' + main_df_temp['Message'].astype(str)
        main_df_temp['DuplicateKey'] = main_df_temp['DateOnly'].astype(str) + '|' + main_df_temp['CallsignMessage']
        duplicate_count = main_df_temp.duplicated(subset=['DuplicateKey'], keep='first').sum()

        if duplicate_count > 0:
            print(f"\nFound {duplicate_count} lines with duplicate messages.")
            print(f"This represents {(duplicate_count/len(main_df))*100:.1f}% of the current data.")
            exclude_duplicates_choice = input("Input NULL to include these lines, or input X to exclude them.\nInput: ").strip().lower()
            exclude_duplicates_flag = exclude_duplicates_choice == 'x'
            if exclude_duplicates_flag:
                print(f"{duplicate_count} lines excluded.")

        # Check for E6 traffic
        e6_total = main_df['E6'].notna().sum()
        e6_from = (main_df['E6'].notna() & ~main_df['E6'].astype(str).str.contains('\\(FOR\\)', na=False)).sum()
        e6_for = main_df['E6'].astype(str).str.contains('\\(FOR\\)', na=False).sum()

        if e6_total > 0:
            print(f"\nFound {e6_total} lines with E6B aircraft involvement:")
            print(f"  {e6_from} messages FROM E6Bs (broadcasts by E6B)")
            print(f"  {e6_for} messages FOR E6Bs (sent to E6B)")
            print(f"This represents {(e6_total/len(main_df))*100:.1f}% of the current data.")
            print("\nE6B Filtering Options:")
            print("  NULL - Include all messages")
            print("  X    - Exclude messages FROM E6Bs")
            print("  O    - ONLY messages FROM E6Bs")
            e6_choice = input("Input: ").strip().lower()
            if e6_choice == 'x':
                e6_filter_mode = 'exclude'
                print(f"{e6_from} messages FROM E6Bs will be excluded.")
            elif e6_choice == 'o':
                e6_filter_mode = 'only'
                print(f"Filtering to show only {e6_from} messages FROM E6Bs.")

    # Apply all filtering
    main_df = DataProcessor.apply_filtering(main_df, exclude_percent=not include_percent_flag,
                        exclude_backslash_entries=exclude_backslashes_flag,
                        exclude_duplicate_entries=exclude_duplicates_flag,
                        e6_filter=e6_filter_mode)

    # Check if we have any data after filtering
    if len(main_df) == 0:
        print("No data remaining after filtering. Exiting.")
        exit(1)

    # Step 5: Date filtering and period selection
    try:
        available_months = main_df.groupby(['Year', 'Month']).size().reset_index(name='count').sort_values(['Year', 'Month'])
        latest_year = available_months['Year'].max()
        latest_month = available_months[available_months['Year'] == latest_year]['Month'].max()
    except Exception as e:
        print(f"Error determining available months: {e}")
        exit(1)

    # Default to latest month, but override with initial_date_detected if provided
    if initial_date_detected:
        try:
            selected_year, selected_month, selected_day = DateProcessor.parse_compact_date(initial_date_detected)
            if selected_month is None:
                period_start_date = pd.to_datetime(f"{selected_year}-01-01").date()
                period_end_date = pd.to_datetime(f"{selected_year}-12-31").date()
            elif selected_day is None:
                period_start_date = pd.to_datetime(f"{selected_year}-{selected_month}-01").date()
                period_end_date = (pd.to_datetime(f"{selected_year}-{selected_month}-01") + pd.offsets.MonthEnd(0)).date()
            else:
                target_date = pd.to_datetime(f"{selected_year}-{selected_month:02d}-{selected_day:02d}")
                period_start_date = target_date.date()
                period_end_date = target_date.date()
        except ValueError:
            period_start_date = pd.to_datetime(f"{latest_year}-{latest_month}-01").date()
            period_end_date = (pd.to_datetime(f"{latest_year}-{latest_month}-01") + pd.offsets.MonthEnd(0)).date()
    else:
        period_start_date = pd.to_datetime(f"{latest_year}-{latest_month}-01").date()
        period_end_date = (pd.to_datetime(f"{latest_year}-{latest_month}-01") + pd.offsets.MonthEnd(0)).date()

    if use_detailed_options_flag:
        print("\nAvailable data by month:")
        for _, row in available_months.iterrows():
            month_abbr = pd.to_datetime(f"{row['Year']}-{row['Month']}-01").strftime('%b').upper()
            marker_text = " (LATEST)" if (row['Year'] == latest_year and row['Month'] == latest_month) else ""
            print(f"{row['Year']} {row['Month']:02d} [{month_abbr}]: {row['count']:>3} messages{marker_text}")

        print(f"\nDefault: {str(latest_year)} {latest_month:02d} (latest available)")
        print("\nInput NULL to process latest month,")
        print("or else specify a TIME PERIOD (optionally followed by MARKER):")
        print("• Year: '24' (all of 2024)")
        print("• Month: '2401' (January 2024)")
        print("• Month range: '2401 2403' (January through March 2024)")
        print("• Date range: '240115 240424' (Jan 15 through Apr 24, 2024)")
        print("• With marker: '2407 d' or '2407 d!' (July 2024 with diamond markers)")

        # Date input processing
        while True:
            user_date_input = input("\nInput: ").strip()

            try:
                df_filtered, period_start_date, period_end_date, date_description, secret_marker_detected, include_percent_flag = process_date_range_input(
                    user_date_input, main_df, latest_year, latest_month,
                    include_percent_flag, exclude_backslashes_flag,
                    exclude_duplicates_flag, e6_filter_mode, df_raw)

                print(f"Processing {len(df_filtered)} messages for {date_description}.")
                break

            except (ValueError, IndexError):
                print("Invalid input. Try again.")
                continue
    else:
        # Express mode
        if initial_date_detected:
            try:
                selected_year, selected_month, selected_day = DateProcessor.parse_compact_date(initial_date_detected)
                if selected_month is None:
                    df_filtered = main_df[main_df['Year'] == selected_year].copy()
                    date_description = str(selected_year)
                elif selected_day is None:
                    df_filtered = main_df[(main_df['Year'] == selected_year) & (main_df['Month'] == selected_month)].copy()
                    date_description = pd.to_datetime(f"{selected_year}-{selected_month}-01").strftime('%B %Y')
                else:
                    target_date = pd.to_datetime(f"{selected_year}-{selected_month:02d}-{selected_day:02d}")
                    df_filtered = main_df[main_df['Datetime'].dt.date == target_date.date()].copy()
                    date_description = target_date.strftime('%B %d, %Y')
            except ValueError:
                df_filtered = main_df[(main_df['Year'] == latest_year) & (main_df['Month'] == latest_month)].copy()
                date_description = pd.to_datetime(f"{latest_year}-{latest_month}-01").strftime('%B %Y')
        else:
            df_filtered = main_df[(main_df['Year'] == latest_year) & (main_df['Month'] == latest_month)].copy()
            date_description = pd.to_datetime(f"{latest_year}-{latest_month}-01").strftime('%B %Y')
        print(f"Processing {len(df_filtered)} messages for {date_description}.")

    # Use filtered data for the rest of the processing
    main_df = df_filtered

    # Check if we have any data for the selected period
    if len(main_df) == 0:
        print(f"No data found for the selected period: {date_description}")
        exit(1)

    # Step 6: Setup data structures for plotting
    complete_date_range = pd.date_range(start=period_start_date, end=period_end_date, freq='D')
    complete_dates = [d.date() for d in complete_date_range]

    # Determine display mode
    is_short_period = DateProcessor.is_short_period(period_start_date, period_end_date)
    is_intermediate_period = DateProcessor.is_intermediate_period(period_start_date, period_end_date)

    # Setup date mapping for timeline plot
    dates_sorted = sorted(complete_dates)
    date_to_y_mapping = {date_val: i for i, date_val in enumerate(dates_sorted[::-1])}
    main_df['y'] = main_df['Date'].map(date_to_y_mapping)

    # Step 7: Setup prefix grouping and styling using temporal assignments
    prefix_to_group, prefix_color, prefix_alpha_timeline, prefix_alpha_bar = StyleProcessor.setup_prefix_styling(
        main_df, prefix_manager, is_short_period, is_intermediate_period)

    # Step 8: Create plots
    period_type = 'Short' if is_short_period else ('Intermediate' if is_intermediate_period else 'Long')
    print(f"Period type: {period_type} ({(period_end_date - period_start_date).days + 1} days)\n\nReports are now being generated.")

    # Timeline scatter plot
    PlotCreator.create_timeline_plot(main_df, dates_sorted, date_to_y_mapping, prefix_manager, prefix_color,
                        prefix_alpha_timeline, is_short_period,
                        bw_mode_flag, period_start_date, period_end_date,
                        include_percent_flag, secret_marker_detected, is_intermediate_period)
    print("\nReport (type 1) generated successfully.")

    # Stacked bar chart
    PlotCreator.create_bar_chart(main_df, complete_dates, prefix_manager, prefix_color,
                    prefix_alpha_bar, is_short_period,
                    bw_mode_flag, period_start_date, period_end_date, include_percent_flag, is_intermediate_period)
    print("Report (type 2) generated successfully.")
    print("Script has completed.")


if __name__ == '__main__':
    main()