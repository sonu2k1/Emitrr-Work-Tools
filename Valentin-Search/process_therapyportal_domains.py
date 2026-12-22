#!/usr/bin/env python3
"""
High-speed TherapyPortal Practice Domain Finder.

Reads `input_therapyportal_practices.csv` (columns: URL, Practice Name),
deduplicates unique Practice Names, checks existing Valentin-Search workspace
caches, runs `scraper.find_practice_domain` in parallel for uncached practices,
and writes:
  - output_therapyportal_domains.csv (all rows)
  - output_therapyportal_domains_found_only.csv (Found rows only)
"""

import argparse
import glob
import json
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import pandas as pd

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
import scraper  # noqa: E402

# Ensure EHR / portal / telehealth platform domains are never returned as a practice's own domain
scraper.IGNORED_DOMAINS.update({
    'therapyportal.com',
    'doxy.me',
    'psychologytoday.com',
    'simplepractice.com',
    'therapynotes.com',
    'therapynotes.org',
    'zocdoc.com',
    'healthgrades.com',
    'vitals.com',
    'webmd.com',
    'facebook.com',
    'instagram.com',
    'linkedin.com',
})

DEFAULT_INPUT = os.path.join(SCRIPT_DIR, 'input_therapyportal_practices.csv')
DEFAULT_OUTPUT = os.path.join(SCRIPT_DIR, 'output_therapyportal_domains.csv')
DEFAULT_CHECKPOINT = os.path.join(SCRIPT_DIR, 'checkpoint_therapyportal_domains.json')

SKIP_VALUES = {
    '',
    'nan',
    'none',
    'not found',
    'element not found',
    'invalid npi',
    'invalid npi (non-10 digit)',
}


def sanitize_query_name(raw_name: str) -> str:
    """Clean noisy suffixes/URLs/emojis from a scraped TherapyPortal practice name."""
    name = str(raw_name).strip()
    # Remove embedded "Virtual Waiting Room Link: https://..."
    name = re.sub(r'Virtual Waiting Room Link:\s*https?://\S+', '', name, flags=re.IGNORECASE)
    # Strip emojis / pictographs while keeping standard ASCII & common punctuation
    name = re.sub(r'[^\x00-\x7F]+', ' ', name)
    name = re.sub(r'\s+', ' ', name).strip()
    return name


def load_workspace_cache() -> dict:
    """Load already-resolved practice domains from existing output_*.csv files."""
    cache = {}
    pattern = os.path.join(SCRIPT_DIR, 'output_*.csv')
    for path in sorted(glob.glob(pattern)):
        base = os.path.basename(path)
        if 'therapyportal' in base:
            continue
        try:
            df = pd.read_csv(path, dtype=str).fillna('')
        except Exception:
            continue
        if 'Domain' not in df.columns or 'Domain Status' not in df.columns:
            continue
        name_col = None
        for col in ('Practice Name', 'practice_name', 'Business Name', 'Name'):
            if col in df.columns:
                name_col = col
                break
        if not name_col:
            continue
        for _, row in df.iterrows():
            if row.get('Domain Status', '').strip() != 'Found':
                continue
            domain = row.get('Domain', '').strip().lower()
            if not domain or domain in scraper.IGNORED_DOMAINS or domain in scraper.GENERIC_DOMAINS:
                continue
            key = str(row.get(name_col, '')).strip().lower()
            if key and key not in cache:
                cache[key] = {
                    'Cleaned Name': row.get('Cleaned Name', '') or scraper.clean_practice_name(row.get(name_col, '')),
                    'Country': row.get('Country', 'US') or 'US',
                    'Domain': domain,
                    'Website URL': row.get('Website URL', '') or f'https://{domain}',
                    'Domain Status': 'Found',
                    'Confidence': row.get('Confidence', 'High') or 'High',
                    'Domain Source': f"Workspace Cache ({row.get('Domain Source', 'Valentin')})",
                }
    return cache


def not_found_record(raw_name: str, source: str = 'Not Found') -> dict:
    cleaned = scraper.clean_practice_name(sanitize_query_name(raw_name)) if raw_name else ''
    return {
        'Cleaned Name': cleaned,
        'Country': 'US',
        'Domain': '',
        'Website URL': '',
        'Domain Status': 'Not Found',
        'Confidence': 'None',
        'Domain Source': source,
    }


def resolve_one(raw_name: str) -> dict:
    query_name = sanitize_query_name(raw_name)
    if not query_name or query_name.lower() in SKIP_VALUES:
        return not_found_record(raw_name, 'Skipped')
    res = scraper.find_practice_domain(query_name, country='US')
    domain = (res.get('Domain') or '').strip().lower()
    if domain and domain not in scraper.IGNORED_DOMAINS and domain not in scraper.GENERIC_DOMAINS:
        return {
            'Cleaned Name': res.get('Cleaned Name', '') or scraper.clean_practice_name(query_name),
            'Country': 'US',
            'Domain': domain,
            'Website URL': res.get('Website URL', '') or f'https://{domain}',
            'Domain Status': res.get('Domain Status', 'Found'),
            'Confidence': res.get('Confidence', 'Medium'),
            'Domain Source': res.get('Domain Source', 'Valentin'),
        }
    return not_found_record(raw_name, res.get('Domain Source', 'Not Found') or 'Not Found')


def write_outputs(df: pd.DataFrame, results_by_name: dict, output_path: str):
    rows = []
    for _, row in df.iterrows():
        raw_name = str(row['Practice Name']).strip()
        key = raw_name.lower()
        info = results_by_name.get(key) or not_found_record(raw_name, 'Not Found')
        rows.append({
            'URL': row['URL'],
            'Practice Name': row['Practice Name'],
            'Cleaned Name': info['Cleaned Name'],
            'Country': info['Country'],
            'Domain': info['Domain'],
            'Website URL': info['Website URL'],
            'Domain Status': info['Domain Status'],
            'Confidence': info['Confidence'],
            'Domain Source': info['Domain Source'],
        })
    out_df = pd.DataFrame(rows)
    out_df.to_csv(output_path, index=False, encoding='utf-8-sig')

    found_path = output_path.replace('.csv', '_found_only.csv')
    found_df = out_df[out_df['Domain Status'] == 'Found']
    found_df.to_csv(found_path, index=False, encoding='utf-8-sig')
    return out_df, found_df, found_path


def main():
    parser = argparse.ArgumentParser(description='Find domains for TherapyPortal practices')
    parser.add_argument('-i', '--input', default=DEFAULT_INPUT)
    parser.add_argument('-o', '--output', default=DEFAULT_OUTPUT)
    parser.add_argument('--workers', type=int, default=20)
    parser.add_argument('--limit', type=int, default=0, help='Limit unique practices to query (for testing)')
    parser.add_argument('--fresh', action='store_true', help='Ignore checkpoint file')
    args = parser.parse_args()

    df = pd.read_csv(args.input, dtype=str).fillna('')
    if 'Practice Name' not in df.columns:
        raise SystemExit(f"Missing 'Practice Name' column in {args.input}")

    unique_names = []
    seen = set()
    for val in df['Practice Name']:
        s = str(val).strip()
        k = s.lower()
        if k not in seen:
            seen.add(k)
            unique_names.append(s)

    if args.limit > 0:
        unique_names = unique_names[:args.limit]
        df_target = df[df['Practice Name'].astype(str).str.strip().str.lower().isin({n.lower() for n in unique_names})].copy()
    else:
        df_target = df

    results_by_name = {}
    if not args.fresh and os.path.exists(DEFAULT_CHECKPOINT):
        try:
            with open(DEFAULT_CHECKPOINT, 'r', encoding='utf-8') as f:
                results_by_name = json.load(f)
            print(f"Loaded {len(results_by_name)} entries from checkpoint.")
        except Exception:
            results_by_name = {}

    ws_cache = load_workspace_cache()
    print(f"Loaded {len(ws_cache)} unique practice domains from workspace cache.")

    to_query = []
    cache_hits = 0
    skipped = 0
    for name in unique_names:
        key = name.lower()
        if key in results_by_name:
            continue
        if key in SKIP_VALUES or sanitize_query_name(name).lower() in SKIP_VALUES:
            results_by_name[key] = not_found_record(name, 'Skipped (Element Not Found)')
            skipped += 1
            continue
        if key in ws_cache:
            results_by_name[key] = ws_cache[key]
            cache_hits += 1
            continue
        to_query.append(name)

    print(
        f"Input rows: {len(df_target)} | Unique names: {len(unique_names)} | "
        f"Skipped: {skipped} | Cache hits: {cache_hits} | To query: {len(to_query)}"
    )

    lock = threading.Lock()
    completed = 0
    found_live = 0
    start_ts = time.time()

    if to_query:
        with ThreadPoolExecutor(max_workers=args.workers) as executor:
            future_map = {executor.submit(resolve_one, name): name for name in to_query}
            for fut in as_completed(future_map):
                name = future_map[fut]
                key = name.lower()
                try:
                    res = fut.result()
                except Exception as exc:
                    res = not_found_record(name, f'Error: {exc}')
                with lock:
                    results_by_name[key] = res
                    completed += 1
                    if res['Domain Status'] == 'Found':
                        found_live += 1
                    if completed % 100 == 0 or completed == len(to_query):
                        elapsed = time.time() - start_ts
                        rate = completed / elapsed if elapsed > 0 else 0
                        print(
                            f"[{completed}/{len(to_query)}] Found(live)={found_live} | "
                            f"{rate:.1f} practices/s | elapsed={elapsed:.1f}s",
                            flush=True,
                        )
                        with open(DEFAULT_CHECKPOINT, 'w', encoding='utf-8') as f:
                            json.dump(results_by_name, f)

    out_df, found_df, found_path = write_outputs(df_target, results_by_name, args.output)
    print(f"\nSaved full output ({len(out_df)} rows): {args.output}")
    print(f"Saved found-only output ({len(found_df)} rows): {found_path}")
    print(f"Total Found rows: {len(found_df)} / {len(out_df)} ({len(found_df)/max(len(out_df),1)*100:.1f}%)")


if __name__ == '__main__':
    main()
