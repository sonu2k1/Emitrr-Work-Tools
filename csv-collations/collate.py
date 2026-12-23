#!/usr/bin/env python3
"""
CSV Collation & Consolidation Tool
==================================
Automatically merges all CSV files in the folder into a single consolidated master CSV file.
Key Features:
  - Any number of CSV files (1 to 1000+)
  - Automatically adds 'Source File' column indicating which CSV file each row came from
  - Dynamic schema alignment (different or missing columns handled safely)
  - String preservation (preserves leading zeros, ZIP codes, NPIs, and phone numbers)
  - Automatic encoding detection (UTF-8, UTF-8-BOM, Latin1, CP1252)
  - Self-exclusion (never re-merges previously generated output files)
  - Produces both:
      1. merged_master_all.csv (All rows with source file tag)
      2. merged_master_unique.csv (Deduplicated rows)
"""

import os
import sys
import glob
import time
import argparse
import pandas as pd

# Files to ignore (previous outputs or temporary files)
IGNORE_PREFIXES = ('merged_', 'combined_', 'output_', 'collated_', '.')
IGNORE_NAMES = {'temp.csv', 'test.csv', 'sample.csv'}

def get_csv_files(folder):
    """Find all valid CSV files in folder, excluding previous merged outputs."""
    all_csvs = glob.glob(os.path.join(folder, '*.csv'))
    valid_csvs = []
    for f in all_csvs:
        base = os.path.basename(f)
        if base.startswith(IGNORE_PREFIXES) or base.lower() in IGNORE_NAMES:
            continue
        valid_csvs.append(f)
    return sorted(valid_csvs)

def read_csv_safely(file_path):
    """Reads a CSV ensuring all data types remain strings and encodings are handled."""
    encodings_to_try = ['utf-8-sig', 'utf-8', 'latin1', 'cp1252', 'iso-8859-1']
    for enc in encodings_to_try:
        try:
            df = pd.read_csv(
                file_path,
                dtype=str,
                keep_default_na=False,
                encoding=enc,
                low_memory=False
            )
            return df, enc
        except (UnicodeDecodeError, UnicodeError):
            continue
        except Exception:
            try:
                df = pd.read_csv(
                    file_path,
                    dtype=str,
                    keep_default_na=False,
                    encoding=enc,
                    engine='python',
                    on_bad_lines='skip'
                )
                return df, enc
            except Exception:
                continue
    raise RuntimeError(f"Unable to read {file_path} with supported encodings.")

def collate_csvs(folder, output_filename=None, no_source=False, dedup_col=None):
    folder = os.path.abspath(folder)
    print("=" * 72)
    print(" 📂 CSV COLLATION & CONSOLIDATION TOOL (WITH SOURCE FILE TRACKING)")
    print("=" * 72)
    print(f"Target Directory: {folder}\n")

    files = get_csv_files(folder)
    if not files:
        print("❌ No CSV files found to collate in this folder!")
        print(f"👉 Drop your CSV files into '{folder}' and run this command again.\n")
        return None

    print(f"Found {len(files)} CSV file(s) to collate:\n")
    
    dfs = []
    total_raw_rows = 0
    start_time = time.time()
    source_col_name = "Source File"

    for idx, f in enumerate(files, 1):
        filename = os.path.basename(f)
        try:
            df, enc = read_csv_safely(f)
            row_count = len(df)
            col_count = len(df.columns)
            total_raw_rows += row_count
            
            # Add Source File column by default as the first column
            if not no_source:
                df.insert(0, source_col_name, filename)
                
            dfs.append(df)
            print(f"  [{idx:>2}/{len(files)}] {filename:<48} ➜ {row_count:>6} rows ({enc})")
        except Exception as e:
            print(f"  [{idx:>2}/{len(files)}] ⚠️ SKIPPED {filename}: {e}")

    if not dfs:
        print("\n❌ Failed to read any valid CSV data.")
        return None

    print("\n" + "-" * 72)
    print("🔄 Consolidating datasets and aligning columns...")
    
    # Concatenate all DataFrames with union of columns
    merged_df = pd.concat(dfs, ignore_index=True)
    merged_df.fillna("", inplace=True)
    
    # Ensure 'Source File' is column 0 if enabled
    if not no_source and source_col_name in merged_df.columns:
        other_cols = [c for c in merged_df.columns if c != source_col_name]
        merged_df = merged_df[[source_col_name] + other_cols]
    
    total_merged = len(merged_df)
    unique_cols = list(merged_df.columns)

    # 1. Save Full Master File (All records with source file tag)
    master_name = output_filename or "merged_master_all.csv"
    master_path = os.path.join(folder, master_name)
    merged_df.to_csv(master_path, index=False, encoding='utf-8-sig')
    master_size_mb = os.path.getsize(master_path) / (1024 * 1024)

    # 2. Generate Deduplicated Version
    # When deduplicating, compare on data columns (excluding 'Source File')
    data_cols = [c for c in unique_cols if c != source_col_name]
    
    if dedup_col and dedup_col in merged_df.columns:
        non_empty = merged_df[merged_df[dedup_col] != ""]
        empty = merged_df[merged_df[dedup_col] == ""]
        dedup_df = pd.concat([non_empty.drop_duplicates(subset=[dedup_col], keep='first'), empty], ignore_index=True)
        dedup_type = f"by '{dedup_col}'"
    elif data_cols:
        # Deduplicate on all original data columns (ignoring Source File)
        dedup_df = merged_df.drop_duplicates(subset=data_cols, keep='first')
        dedup_type = "content-matching rows across all files"
    else:
        dedup_df = merged_df.drop_duplicates(keep='first')
        dedup_type = "exact row duplicates"

    unique_count = len(dedup_df)
    duplicates_removed = total_merged - unique_count

    dedup_name = "merged_master_unique.csv"
    dedup_path = os.path.join(folder, dedup_name)
    dedup_df.to_csv(dedup_path, index=False, encoding='utf-8-sig')
    dedup_size_mb = os.path.getsize(dedup_path) / (1024 * 1024)

    elapsed = time.time() - start_time

    print("=" * 72)
    print("🎉 COLLATION COMPLETE!")
    print("=" * 72)
    print(f"⏱️ Time Taken:         {elapsed:.2f} seconds")
    print(f"📁 Files Combined:      {len(dfs)} CSVs")
    print(f"📋 Total Columns:       {len(unique_cols)} (including '{source_col_name}')")
    print(f"📊 Total Rows (All):    {total_merged:,} rows")
    print(f"✨ Unique Rows:         {unique_count:,} rows ({duplicates_removed:,} duplicates filtered {dedup_type})")
    print("-" * 72)
    print("💾 Generated Output Files:")
    print(f"  1. Master (All Rows):    {master_path}")
    print(f"     ↳ Size: {master_size_mb:.2f} MB | {total_merged:,} rows")
    print(f"  2. Unique (Deduplicated):{dedup_path}")
    print(f"     ↳ Size: {dedup_size_mb:.2f} MB | {unique_count:,} rows")
    print("=" * 72)

    return {
        'total_files': len(dfs),
        'total_rows': total_merged,
        'unique_rows': unique_count,
        'master_path': master_path,
        'dedup_path': dedup_path
    }

def main():
    parser = argparse.ArgumentParser(description="Collate all CSV files in a folder into a single CSV.")
    parser.add_argument(
        '-d', '--dir',
        default=os.path.dirname(os.path.abspath(__file__)),
        help="Directory containing CSV files (default: current script directory)"
    )
    parser.add_argument(
        '-o', '--output',
        default="merged_master_all.csv",
        help="Custom output filename for all merged rows (default: merged_master_all.csv)"
    )
    parser.add_argument(
        '--no-source',
        action='store_true',
        help="Do NOT add the 'Source File' column"
    )
    parser.add_argument(
        '--dedup-col',
        default=None,
        help="Column name to deduplicate on (e.g. --dedup-col Email)"
    )
    args = parser.parse_args()

    collate_csvs(
        folder=args.dir,
        output_filename=args.output,
        no_source=args.no_source,
        dedup_col=args.dedup_col
    )

if __name__ == '__main__':
    main()
