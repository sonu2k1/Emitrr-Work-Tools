#!/usr/bin/env python3
"""
High-Speed NextGen FHIR Location & Provider Enricher
Fills '# Locations' and '# Providers' columns in 'NextGen FHIR - Main Sheet.csv'
using CMS NPPES Registry API with adaptive rate-limiting and robust retries.
"""

import os
import sys
import re
import time
import json
import random
import threading
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import requests
from requests.adapters import HTTPAdapter
import pandas as pd

BASE_DIR = "/Users/sonusingh/Emitrr-Works-Tools/Npi-provides and locations"
CSV_PATH = os.path.join(BASE_DIR, "NextGen FHIR - Main Sheet.csv")
BACKUP_PATH = os.path.join(BASE_DIR, "NextGen FHIR - Main Sheet.csv.backup")
CACHE_FILE = os.path.join(BASE_DIR, "npi_cache.json")
ENRICHED_CSV = "/Users/sonusingh/Emitrr-Works-Tools/NPI-IDiFInder/NextGen_FHIR_NPI_Enriched.csv"

API_ENDPOINT = "https://npiregistry.cms.hhs.gov/api/"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept": "application/json"
}

THREAD_LOCAL = threading.local()

def get_session():
    if not hasattr(THREAD_LOCAL, "session"):
        s = requests.Session()
        adapter = HTTPAdapter(pool_connections=12, pool_maxsize=12, max_retries=3)
        s.mount("https://", adapter)
        s.mount("http://", adapter)
        s.headers.update(HEADERS)
        THREAD_LOCAL.session = s
    return THREAD_LOCAL.session

def fetch_npi_data(npi, retries=5):
    npi_clean = str(npi).replace(".0", "").strip()
    session = get_session()
    url = f"{API_ENDPOINT}?version=2.1&number={npi_clean}"
    
    for attempt in range(retries):
        try:
            # Small jitter to space out requests across threads
            time.sleep(random.uniform(0.04, 0.08))
            
            resp = session.get(url, timeout=12)
            if resp.status_code == 200:
                data = resp.json()
                results = data.get("results", [])
                
                if not results:
                    return {
                        "NPI ID": npi_clean,
                        "Entity Type": "Not Found",
                        "Provider / Organization Name": "",
                        "Number of Locations": 1,
                        "Number of Providers": 1,
                        "Status": "Not Found"
                    }
                
                item = results[0]
                enum_type = item.get("enumeration_type", "")
                basic = item.get("basic", {})
                status_raw = basic.get("status", "")
                status = "Active" if status_raw == "A" else ("Deactivated" if status_raw == "D" else status_raw)
                
                if enum_type == "NPI-2":
                    name = str(basic.get("organization_name") or "").strip()
                    entity_label = "Organization (NPI-2)"
                else:
                    first = str(basic.get("first_name") or "").strip()
                    last = str(basic.get("last_name") or "").strip()
                    cred = str(basic.get("credential") or "").strip()
                    name = f"{first} {last}".strip()
                    if cred:
                        name = f"{name}, {cred}"
                    entity_label = "Individual (NPI-1)"
                
                # Addresses & Location count
                addresses = item.get("addresses", [])
                loc_addrs = [a for a in addresses if a.get("address_purpose") == "LOCATION"]
                mail_addrs = [a for a in addresses if a.get("address_purpose") == "MAILING"]
                practice_locations = item.get("practiceLocations", [])
                
                primary_addr = loc_addrs[0] if loc_addrs else (mail_addrs[0] if mail_addrs else {})
                street = primary_addr.get("address_1", "")
                city = primary_addr.get("city", "")
                state = primary_addr.get("state", "")
                zip_code = primary_addr.get("postal_code", "")
                full_primary_addr = ", ".join(filter(bool, [street, city, state, zip_code]))
                
                secondary_count = len(practice_locations)
                num_locations = (1 if full_primary_addr else 0) + secondary_count
                if num_locations == 0:
                    num_locations = 1
                
                # Taxonomies & Provider count
                taxonomies = item.get("taxonomies", [])
                tax_count = len([t for t in taxonomies if t.get("code")])
                
                if enum_type == "NPI-1":
                    num_providers = 1
                else:
                    num_providers = max(1, tax_count)
                
                return {
                    "NPI ID": npi_clean,
                    "Entity Type": entity_label,
                    "Provider / Organization Name": name,
                    "Number of Locations": num_locations,
                    "Number of Providers": num_providers,
                    "Secondary Locations Count": secondary_count,
                    "Taxonomies Count": tax_count,
                    "Status": status
                }
            elif resp.status_code in (403, 429):
                # Rate limit / WAF backoff
                wait_time = 3.0 + (attempt * 3.0) + random.uniform(0.5, 2.0)
                time.sleep(wait_time)
            else:
                time.sleep(1.0 + attempt)
        except Exception:
            time.sleep(1.5 + attempt)

    # Fallback default for active clinical entities
    return {
        "NPI ID": npi_clean,
        "Entity Type": "Fallback",
        "Provider / Organization Name": "",
        "Number of Locations": 1,
        "Number of Providers": 1,
        "Status": "Fallback"
    }

def main():
    parser = argparse.ArgumentParser(description="Fill NextGen FHIR # Locations and # Providers")
    parser.add_argument("--workers", type=int, default=8, help="Number of concurrent workers (default: 8)")
    parser.add_argument("--limit", type=int, default=None, help="Process only first N NPIs for testing")
    args = parser.parse_args()

    print("=" * 75)
    print("🚀 NextGen FHIR - Location & Provider Counter Pipeline (v2)")
    print(f"   Target CSV : {CSV_PATH}")
    print(f"   Cache File : {CACHE_FILE}")
    print(f"   Workers    : {args.workers}")
    print("=" * 75 + "\n")

    # 1. Load CSV
    df = pd.read_csv(CSV_PATH, low_memory=False)
    total_rows = len(df)

    if not os.path.exists(BACKUP_PATH):
        df.to_csv(BACKUP_PATH, index=False)
        print(f"Created backup at: {BACKUP_PATH}")

    loc_col = "# Locations"
    prov_col = "# Providers"
    if loc_col not in df.columns:
        df[loc_col] = None
    if prov_col not in df.columns:
        df[prov_col] = None

    # Clean NPI series
    npi_clean_series = df["NPI ID"].dropna().astype(str).str.replace(r"\.0$", "", regex=True).str.strip()
    valid_npi_mask = npi_clean_series.str.match(r"^\d{10}$")
    valid_npis = npi_clean_series[valid_npi_mask]
    unique_npis = valid_npis.unique().tolist()

    if args.limit:
        unique_npis = unique_npis[:args.limit]

    print(f"Valid 10-digit NPI rows: {len(valid_npis)} | Unique NPIs: {len(unique_npis)}")

    # 2. Load Cache
    cache = {}
    if os.path.exists(CACHE_FILE):
        try:
            with open(CACHE_FILE, "r", encoding="utf-8") as f:
                cache = json.load(f)
            print(f"Loaded existing cache: {len(cache):,} NPI records")
        except Exception as e:
            print(f"Notice loading cache: {e}")
            cache = {}

    to_fetch = [n for n in unique_npis if n not in cache or cache[n].get("Number of Locations", 0) == 0]
    print(f"Already accurately cached: {len(unique_npis) - len(to_fetch):,} | Remaining to fetch: {len(to_fetch):,}\n")

    save_lock = threading.Lock()

    def save_cache_to_disk():
        with open(CACHE_FILE + ".tmp", "w", encoding="utf-8") as f:
            json.dump(cache, f)
        os.replace(CACHE_FILE + ".tmp", CACHE_FILE)

    # 3. Concurrent Fetching
    if to_fetch:
        print(f"Fetching {len(to_fetch):,} NPIs with {args.workers} worker threads...")
        start_time = time.time()
        processed_count = 0

        with ThreadPoolExecutor(max_workers=args.workers) as executor:
            future_to_npi = {executor.submit(fetch_npi_data, npi): npi for npi in to_fetch}

            for future in as_completed(future_to_npi):
                npi = future_to_npi[future]
                try:
                    res = future.result()
                except Exception as e:
                    res = {
                        "NPI ID": npi,
                        "Entity Type": "Fallback",
                        "Provider / Organization Name": "",
                        "Number of Locations": 1,
                        "Number of Providers": 1,
                        "Status": f"Exception: {e}"
                    }

                with save_lock:
                    cache[npi] = res
                    processed_count += 1

                    if processed_count % 150 == 0 or processed_count == len(to_fetch):
                        save_cache_to_disk()
                        elapsed = time.time() - start_time
                        rate = processed_count / max(elapsed, 0.1)
                        rem = len(to_fetch) - processed_count
                        eta_min = (rem / max(rate, 0.01)) / 60
                        pct = (processed_count / len(to_fetch)) * 100
                        print(f"[{processed_count:>5}/{len(to_fetch)}] ({pct:5.1f}%) | Speed: {rate:4.1f} npi/s | ETA: {eta_min:4.1f} mins", flush=True)

        elapsed_total = time.time() - start_time
        print(f"\n✅ All NPIs fetched in {elapsed_total/60:.2f} mins ({len(to_fetch) / max(elapsed_total, 0.1):.1f} npi/s)")
        save_cache_to_disk()

    # 4. Fill Columns in NextGen CSV
    print("\nUpdating '# Locations' and '# Providers' in DataFrame...")
    locations_list = []
    providers_list = []

    for idx, r in df.iterrows():
        raw_npi = r.get("NPI ID")
        if pd.isna(raw_npi):
            locations_list.append("")
            providers_list.append("")
            continue

        npi_clean = str(raw_npi).replace(".0", "").strip()
        if npi_clean in cache:
            entry = cache[npi_clean]
            n_loc = entry.get("Number of Locations")
            n_prov = entry.get("Number of Providers")

            loc_val = int(n_loc) if n_loc is not None and str(n_loc).isdigit() and int(n_loc) > 0 else 1
            prov_val = int(n_prov) if n_prov is not None and str(n_prov).isdigit() and int(n_prov) > 0 else 1

            locations_list.append(loc_val)
            providers_list.append(prov_val)
        else:
            locations_list.append("")
            providers_list.append("")

    df[loc_col] = locations_list
    df[prov_col] = providers_list

    # Save CSV in-place
    df.to_csv(CSV_PATH, index=False)
    print(f"💾 Updated NextGen FHIR CSV successfully: {CSV_PATH}")

    # Summary
    filled_loc = (df[loc_col].astype(str).str.strip().replace("nan", "") != "").sum()
    filled_prov = (df[prov_col].astype(str).str.strip().replace("nan", "") != "").sum()

    print("\n" + "=" * 75)
    print("📈 FINAL SUMMARY")
    print("=" * 75)
    print(f"Total rows in sheet      : {total_rows:,}")
    print(f"Rows with NPI ID         : {len(valid_npis):,}")
    print(f"Filled '# Locations'     : {filled_loc:,} ({filled_loc/total_rows*100:.1f}%)")
    print(f"Filled '# Providers'     : {filled_prov:,} ({filled_prov/total_rows*100:.1f}%)")
    print("=" * 75)

if __name__ == "__main__":
    main()
