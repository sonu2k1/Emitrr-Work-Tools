#!/usr/bin/env python3
"""
NPI to Practice Name Extractor
Queries CMS NPPES Registry API (npiregistry.cms.hhs.gov/api)
Extracts Practice Name, DBA, Entity Type, Address, Phone, Specialty, Authorized Official.
"""

import warnings
warnings.filterwarnings("ignore")

import os
import sys
import csv
import json
import time
import argparse
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
import requests
from requests.adapters import HTTPAdapter
from urllib3.util import Retry
from tqdm import tqdm

API_URL = "https://npiregistry.cms.hhs.gov/api/"

def get_session():
    session = requests.Session()
    retries = Retry(
        total=5,
        backoff_factor=1,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["GET"]
    )
    adapter = HTTPAdapter(max_retries=retries, pool_connections=100, pool_maxsize=100)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    session.headers.update({
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    })
    return session

rate_limit_lock = threading.Lock()
rate_limit_pause_until = 0

def fetch_npi_data(session, npi):
    global rate_limit_pause_until
    # If not a 10-digit number, NPPES registry won't have it
    if not (len(npi) == 10 and npi.isdigit()):
        return None

    params = {
        "number": npi,
        "version": "2.1"
    }
    for attempt in range(15):
        now = time.time()
        if now < rate_limit_pause_until:
            time.sleep(rate_limit_pause_until - now + 1)

        try:
            resp = session.get(API_URL, params=params, timeout=15)
            if resp.status_code == 200:
                return resp.json()
            elif resp.status_code in (403, 429):
                with rate_limit_lock:
                    if time.time() >= rate_limit_pause_until:
                        rate_limit_pause_until = time.time() + 90
                        print(f"\n[Rate Limit {resp.status_code}] Pausing workers for 90s...")
                time.sleep(5)
                continue
            else:
                return None
        except Exception:
            time.sleep(2)
            continue
    return None

def parse_npi_record(data, npi):
    if not (len(npi) == 10 and npi.isdigit()):
        return {
            "NPI": npi,
            "NPI Type": "Invalid Format",
            "Practice Name": "Invalid NPI (Non-10 Digit)",
            "Doing Business As (DBA)": "",
            "Status": "Invalid Format",
            "Primary Specialty": "",
            "Address": "",
            "City": "",
            "State": "",
            "ZIP": "",
            "Phone": "",
            "Authorized Official": ""
        }

    if not data or not data.get("results"):
        return {
            "NPI": npi,
            "NPI Type": "Not Found",
            "Practice Name": "Not Found",
            "Doing Business As (DBA)": "",
            "Status": "Not Found",
            "Primary Specialty": "",
            "Address": "",
            "City": "",
            "State": "",
            "ZIP": "",
            "Phone": "",
            "Authorized Official": ""
        }
    
    res = data["results"][0]
    enum = res.get("enumeration_type", "")
    b = res.get("basic", {})
    status = "Active" if b.get("status") == "A" else "Deactivated"
    
    dbas = [o.get("organization_name", "").strip() for o in res.get("other_names", []) if o.get("organization_name")]
    dba_str = " | ".join(dict.fromkeys(dbas))
    
    if enum == "NPI-2":
        npi_type = "Organization (NPI-2)"
        org_name = b.get("organization_name", "").strip()
        practice_name = org_name
        ao_first = b.get("authorized_official_first_name", "").strip()
        ao_last = b.get("authorized_official_last_name", "").strip()
        ao_title = b.get("authorized_official_title_or_position", "").strip()
        ao = f"{ao_first} {ao_last}" + (f" ({ao_title})" if ao_title else "") if (ao_first or ao_last) else ""
    else:
        npi_type = "Individual (NPI-1)"
        first = b.get("first_name", "").strip()
        middle = b.get("middle_name", "").strip()
        last = b.get("last_name", "").strip()
        cred = b.get("credential", "").strip()
        name_parts = [p for p in [first, middle, last] if p and p != "--"]
        full_name = " ".join(name_parts)
        if cred and cred != "--":
            full_name = f"{full_name}, {cred}"
        practice_name = full_name
        ao = ""

    # Primary Practice Location address
    loc_addrs = [a for a in res.get("addresses", []) if a.get("address_purpose") == "LOCATION"]
    loc = loc_addrs[0] if loc_addrs else (res.get("addresses", [{}])[0] if res.get("addresses") else {})
    
    addr_line = ", ".join(filter(None, [loc.get("address_1", "").strip(), loc.get("address_2", "").strip()]))
    city = loc.get("city", "").strip()
    state = loc.get("state", "").strip()
    zip_code = loc.get("postal_code", "").strip()
    phone = loc.get("telephone_number", "").strip()
    full_address = ", ".join(filter(None, [addr_line, city, state, zip_code]))
    
    taxonomies = res.get("taxonomies", [])
    primary_tax = next((t.get("desc", "") for t in taxonomies if t.get("primary")), "")
    if not primary_tax and taxonomies:
        primary_tax = taxonomies[0].get("desc", "")
        
    return {
        "NPI": npi,
        "NPI Type": npi_type,
        "Practice Name": practice_name,
        "Doing Business As (DBA)": dba_str,
        "Status": status,
        "Primary Specialty": primary_tax,
        "Address": full_address,
        "City": city,
        "State": state,
        "ZIP": zip_code,
        "Phone": phone,
        "Authorized Official": ao
    }

def main():
    parser = argparse.ArgumentParser(description="Find Practice Names for NPI numbers from NPPES Registry.")
    parser.add_argument("--input", default="Untitled spreadsheet - Sheet1 (1).csv", help="Input CSV path")
    parser.add_argument("--output-enriched", default="NPI_Practice_Names_Enriched.csv", help="Enriched CSV (all rows)")
    parser.add_argument("--output-unique", default="NPI_Practice_Names_Unique.csv", help="Unique NPIs CSV")
    parser.add_argument("--cache", default="npi_cache.json", help="Cache file for incremental resume")
    parser.add_argument("--workers", type=int, default=20, help="Number of concurrent threads (default: 20)")
    parser.add_argument("--limit", type=int, default=None, help="Limit number of unique NPIs to process")
    args = parser.parse_args()

    input_path = args.input
    cache_path = args.cache
    out_enriched = args.output_enriched
    out_unique = args.output_unique

    if not os.path.exists(input_path):
        print(f"Error: Input file '{input_path}' not found.")
        sys.exit(1)

    print(f"Reading input from '{input_path}'...")
    all_rows = []
    with open(input_path, mode="r", encoding="utf-8-sig") as f:
        reader = csv.reader(f)
        header = next(reader, None)
        for r in reader:
            if r and r[0].strip():
                all_rows.append(r[0].strip())

    total_rows = len(all_rows)
    unique_npis = list(dict.fromkeys(all_rows))
    print(f"Total rows in dataset: {total_rows}")
    print(f"Unique NPIs: {len(unique_npis)}")

    # Load cache
    cache = {}
    if os.path.exists(cache_path):
        try:
            with open(cache_path, "r", encoding="utf-8") as f:
                cache = json.load(f)
            print(f"Loaded {len(cache)} cached NPI results from '{cache_path}'.")
        except Exception as e:
            print(f"Warning: Could not read cache ({e}). Starting fresh.")
            cache = {}

    to_process = [n for n in unique_npis if n not in cache]
    if args.limit:
        to_process = to_process[:args.limit]
        print(f"Limit applied: processing next {len(to_process)} unique NPIs.")

    print(f"Remaining unique NPIs to fetch: {len(to_process)}")

    cache_lock = threading.Lock()
    dirty_count = 0

    def save_cache():
        with open(cache_path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(cache, f)
        os.replace(cache_path + ".tmp", cache_path)

    fieldnames = [
        "NPI",
        "Practice Name",
        "Doing Business As (DBA)",
        "NPI Type",
        "Status",
        "Primary Specialty",
        "Address",
        "City",
        "State",
        "ZIP",
        "Phone",
        "Authorized Official"
    ]

    def write_csvs():
        with open(out_unique, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            for npi in unique_npis:
                if npi in cache:
                    writer.writerow(cache[npi])

        with open(out_enriched, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            for npi in all_rows:
                if npi in cache:
                    writer.writerow(cache[npi])
                else:
                    writer.writerow({
                        "NPI": npi,
                        "NPI Type": "Unprocessed",
                        "Practice Name": "",
                        "Doing Business As (DBA)": "",
                        "Status": "Unprocessed",
                        "Primary Specialty": "",
                        "Address": "",
                        "City": "",
                        "State": "",
                        "ZIP": "",
                        "Phone": "",
                        "Authorized Official": ""
                    })

    if to_process:
        session = get_session()
        found_count = 0
        with ThreadPoolExecutor(max_workers=args.workers) as executor:
            future_to_npi = {
                executor.submit(lambda n: parse_npi_record(fetch_npi_data(session, n), n), npi): npi
                for npi in to_process
            }

            pbar = tqdm(as_completed(future_to_npi), total=len(to_process), desc="Fetching Practice Names", unit="NPI")
            for future in pbar:
                npi = future_to_npi[future]
                try:
                    res = future.result()
                except Exception as e:
                    res = {
                        "NPI": npi,
                        "NPI Type": "Error",
                        "Practice Name": "Error",
                        "Doing Business As (DBA)": "",
                        "Status": f"Exception: {str(e)}",
                        "Primary Specialty": "",
                        "Address": "",
                        "City": "",
                        "State": "",
                        "ZIP": "",
                        "Phone": "",
                        "Authorized Official": ""
                    }

                with cache_lock:
                    cache[npi] = res
                    dirty_count += 1
                    if res.get("Practice Name") and res.get("Practice Name") not in ("Not Found", "Error"):
                        found_count += 1
                    if dirty_count % 50 == 0:
                        save_cache()
                    if dirty_count % 200 == 0:
                        write_csvs()

                pbar.set_postfix(found=found_count, cached=len(cache))

        # Final cache save
        with cache_lock:
            save_cache()
        print(f"All requests completed. Cache saved ({len(cache)} entries).")

    # Final Output Files Write
    print(f"\nFinalizing Unique NPIs in '{out_unique}'...")
    print(f"Finalizing 1-to-1 Enriched original rows in '{out_enriched}'...")
    write_csvs()

    print(f"\nDone! Enriched files created successfully.")
    print(f"1. Unique NPIs: {out_unique}")
    print(f"2. All {total_rows} Enriched Rows: {out_enriched}")

if __name__ == "__main__":
    main()

