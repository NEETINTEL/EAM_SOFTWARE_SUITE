import pandas as pd
import pyperclip
import eam_data
from datetime import datetime

def find_repeating_sets(input_strings):
    """Find repeating character sets in a list of strings."""
    repeating_sets_by_index = {}
    
    for i, input_string in enumerate(input_strings):
        if len(input_string) < 4 or len(input_string) > 9000:
            continue
            
        repeating_sets = []
        for set_length in range(2, len(input_string) // 2 + 1):
            for j in range(len(input_string) - set_length * 2 + 1):
                set_to_check = input_string[j:j + set_length]
                if input_string.count(set_to_check) >= 2:
                    repeating_sets.append(set_to_check)
        
        if repeating_sets:
            repeating_sets_by_index[i] = repeating_sets
    
    return repeating_sets_by_index

def format_time(utc_time):
    """Format UTC time to show only hours and minutes."""
    if pd.isna(utc_time):
        return "Unknown"
    
    time_str = str(utc_time)
    if ':' in time_str:
        try:
            time_parts = time_str.split(':')
            if len(time_parts) >= 2:
                return f"{time_parts[0]}:{time_parts[1]}"
        except:
            pass
    return time_str

def clean_date_column(df):
    """Clean and convert the DATE column to handle mixed types."""
    # Create a copy to avoid SettingWithCopyWarning
    df = df.copy()
    
    # Drop rows where DATE is NaN
    df = df.dropna(subset=['DATE'])
    
    # Convert all dates to string first, then to datetime
    df['DATE'] = df['DATE'].astype(str)
    
    # Try to convert to datetime, handling various formats
    date_formats = ['%Y.%m.%d', '%Y-%m-%d', '%m/%d/%Y', '%d/%m/%Y']
    
    for fmt in date_formats:
        try:
            df['DATE'] = pd.to_datetime(df['DATE'], format=fmt, errors='coerce')
            break
        except:
            continue
    
    # If still not converted, try pandas' flexible parser
    if df['DATE'].dtype == 'object':
        df['DATE'] = pd.to_datetime(df['DATE'], errors='coerce')
    
    # Drop rows where date conversion failed
    df = df.dropna(subset=['DATE'])
    
    return df

def analyze_messages(messages, source_description, utc_times=None):
    """Analyze messages for repeating sets and '46' occurrences."""
    print(f"\n=== Processing {source_description} ===")
    
    # Prepare valid data
    valid_data = []
    for i, msg in enumerate(messages):
        if pd.notna(msg) and str(msg).strip():
            if utc_times and i < len(utc_times):
                time_info = format_time(utc_times[i])
                valid_data.append((str(msg).strip(), time_info, i + 1))
            else:
                valid_data.append((str(msg).strip(), f"line {i + 1}", i + 1))
    
    if not valid_data:
        print("No valid messages found.")
        return
    
    print(f"Found {len(valid_data)} messages to analyze.\n")
    
    # Find repeating sets
    valid_messages = [data[0] for data in valid_data]
    repeating_sets_by_index = find_repeating_sets(valid_messages)
    
    # Process results
    messages_with_46 = 0
    
    for i, (message, time_info, line_num) in enumerate(valid_data):
        has_repeating_sets = i in repeating_sets_by_index
        has_46 = "46" in message
        
        # Only print if there are repeating sets or contains "46"
        if has_repeating_sets or has_46:
            time_label = "Message at" if utc_times else "Message at"
            print(f"{time_label} {time_info}: {message}")
            
            if has_repeating_sets:
                print(f"Repeating sets found: {', '.join(repeating_sets_by_index[i])}")
            
            if has_46:
                messages_with_46 += 1
                print("★★★ 46 is in this message!")
            
            print()
    
    # Print summary
    if not repeating_sets_by_index and messages_with_46 == 0:
        print("No repeating sets or '46' occurrences found.\n")
    elif messages_with_46 > 0:
        print(f"★★★ 46 was found in {messages_with_46} messages.")

def main():
    """Main execution function."""
    try:
        # Read Excel file
        print(f"Reading {eam_data.source()}...")
        df = eam_data.read_log()
        
        # Clean the DATE column
        print("Cleaning date data...")
        df = clean_date_column(df)
        
        if df.empty:
            print("No valid data found after cleaning dates.")
            return
        
        # Process latest date first
        latest_date = df['DATE'].max()
        latest_df = df[df['DATE'] == latest_date]
        
        messages = latest_df['MESSAGE'].tolist()
        utc_times = latest_df['UTC'].tolist()
        description = f"latest date ({latest_date.strftime('%Y.%m.%d')}) - {len(messages)} entries"
        
        print(f"Processing messages from latest date: {latest_date.strftime('%Y.%m.%d')}")
        analyze_messages(messages, description, utc_times)
        
        # Interactive processing loop
        while True:
            user_input = input("\nInput Y for clipboard, YYMMDD for specific date, or Enter to terminate: ").strip()
            
            if not user_input:  # Enter pressed - terminate
                break
            elif user_input.lower() == 'y':  # Process clipboard
                try:
                    clipboard_content = pyperclip.paste().strip()
                    if not clipboard_content:
                        print("Clipboard is empty.")
                        continue
                    
                    clipboard_lines = [line.strip() for line in clipboard_content.split('\n') if line.strip()]
                    analyze_messages(clipboard_lines, f"clipboard content - {len(clipboard_lines)} lines")
                    
                except Exception as e:
                    print(f"Error reading clipboard: {e}")
            else:  # Assume it's a date in YYMMDD format
                try:
                    # Parse YYMMDD format and convert to datetime for comparison
                    parsed_date = datetime.strptime(user_input, '%y%m%d')
                    target_date = pd.to_datetime(parsed_date)
                    
                    # Find matching date (exact match)
                    target_df = df[df['DATE'].dt.date == target_date.date()]
                    
                    if target_df.empty:
                        print(f"No data found for date: {user_input} ({target_date.strftime('%Y.%m.%d')})")
                        continue
                    
                    messages = target_df['MESSAGE'].tolist()
                    utc_times = target_df['UTC'].tolist()
                    description = f"date {user_input} ({target_date.strftime('%Y.%m.%d')}) - {len(messages)} entries"
                    
                    print(f"Processing messages from specified date: {user_input} ({target_date.strftime('%Y.%m.%d')})")
                    analyze_messages(messages, description, utc_times)
                    
                except ValueError:
                    print(f"Invalid input: {user_input}. Please use Y for clipboard or YYMMDD for date.")
                except Exception as e:
                    print(f"Error processing date {user_input}: {e}")
        
        print("\nScript has been terminated.")
        
    except FileNotFoundError:
        print(f"Error: Could not find Excel file at {excel_file_path}")
    except Exception as e:
        print(f"Error processing Excel file: {e}")

if __name__ == "__main__":
    main()