#!/usr/bin/env python3
"""
NPI Location & Provider Counter / Scraper
Author: Sonu Singh / Emitrr Tools
Description:
  Scrapes official CMS NPPES Registry API (npiregistry.cms.hhs.gov/api)
  to determine:
    1. Number of Locations:
       - Primary Practice Location + Secondary Practice Locations (practiceLocations)
    2. Number of Providers:
       - For Type 1 (Individual): 1 Provider
       - For Type 2 (Organization): max(1, Number of Taxonomy Specialties / Group Members)
    3. Practice Metadata:
       - Name, Entity Type, Status, Primary Address, Phone, Authorized Official
"""

import os
import sys
import re
import time
import json
import threading
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import requests
from requests.adapters import HTTPAdapter
import pandas as pd
from tqdm import tqdm

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_INPUT = os.path.join(BASE_DIR, "input_npi.csv")
DEFAULT_OUTPUT = os.path.join(BASE_DIR, "npi_locations_and_providers_output.csv")
DEFAULT_CACHE = os.path.join(BASE_DIR, "npi_cache.json")

API_ENDPOINT = "https://npiregistry.cms.hhs.gov/api/"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
}

LOCAL_FALLBACK_CSV = "/Users/sonusingh/Emitrr-Works-Tools/NPI-IDiFInder/EclinicalWorks_FHIR_NPI_Enriched.csv"
LOCAL_BACKUP_CSV = "/Users/sonusingh/Emitrr-Works-Tools/NPI to PN/NPI_Practice_Names_Enriched_18k_backup.csv"
LOCAL_FALLBACK_MAP = {}
FALLBACK_LOCK = threading.Lock()

def load_fallback_maps():
    global LOCAL_FALLBACK_MAP
    if LOCAL_FALLBACK_MAP:
        return
    with FALLBACK_LOCK:
        if LOCAL_FALLBACK_MAP:
            return
        backup_ao = {}
        if os.path.exists(LOCAL_BACKUP_CSV):
            try:
                b_df = pd.read_csv(LOCAL_BACKUP_CSV, low_memory=False)
                b_df['NPI_clean'] = b_df['NPI'].dropna().astype(str).str.replace(r'\.0$', '', regex=True).str.strip()
                for _, r in b_df.iterrows():
                    npi = r['NPI_clean']
                    if npi not in backup_ao and pd.notnull(r.get('Authorized Official')):
                        backup_ao[npi] = str(r['Authorized Official']).strip()
            except Exception:
                pass

        if os.path.exists(LOCAL_FALLBACK_CSV):
            try:
                df = pd.read_csv(LOCAL_FALLBACK_CSV, low_memory=False)
                df['NPI_clean'] = df['NPI ID'].dropna().astype(str).str.replace(r'\.0$', '', regex=True).str.strip()
                for _, r in df.iterrows():
                    npi = r['NPI_clean']
                    if npi and npi not in LOCAL_FALLBACK_MAP:
                        full_addr = str(r.get('Primary Practice Address') or '').strip()
                        parts = [p.strip() for p in full_addr.split(',')]
                        city, state, zip_c = '', '', ''
                        street = parts[0] if parts else ''
                        if len(parts) >= 3:
                            city = parts[-2]
                            m = re.search(r'([A-Za-z]{2})\s+(\d{5}(?:-\d{4})?)', parts[-1])
                            if m:
                                state, zip_c = m.group(1).upper(), m.group(2)
                            else:
                                state = parts[-1]
                        phone = str(r.get('Phone') or '').strip()
                        npi_type = str(r.get('NPI Type') or '').strip()
                        entity_label = 'Organization (NPI-2)' if 'ORG' in npi_type.upper() else ('Individual (NPI-1)' if 'IND' in npi_type.upper() else 'Organization (NPI-2)')
                        name = str(r.get('NPI Name') or r.get('organization_name') or '').strip()

                        ao_raw = backup_ao.get(npi, '')
                        ao_name, ao_title = '', ''
                        if ao_raw:
                            m_ao = re.search(r'^([^(]+)(?:\(([^)]+)\))?', ao_raw)
                            if m_ao:
                                ao_name = m_ao.group(1).strip()
                                ao_title = m_ao.group(2).strip() if m_ao.group(2) else ''

                        LOCAL_FALLBACK_MAP[npi] = {
                            "NPI ID": npi,
                            "Entity Type": entity_label,
                            "Provider / Organization Name": name,
                            "Number of Locations": 1,
                            "Number of Providers": 1,
                            "Primary Practice Address": full_addr,
                            "City": city,
                            "State": state,
                            "ZIP": zip_c,
                            "Phone": phone,
                            "Secondary Locations Count": 0,
                            "Taxonomies Count": 1,
                            "Authorized Official Name": ao_name,
                            "Authorized Official Title": ao_title,
                            "Authorized Official Phone": phone,
                            "Status": "Active"
                        }
            except Exception:
                pass

def fetch_fallback(npi_clean):
    load_fallback_maps()
    return LOCAL_FALLBACK_MAP.get(npi_clean)

THREAD_LOCAL = threading.local()

def get_session():
    """Returns a thread-local requests Session with connection pooling."""
    if not hasattr(THREAD_LOCAL, "session"):
        s = requests.Session()
        adapter = HTTPAdapter(pool_connections=20, pool_maxsize=20, max_retries=2)
        s.mount("https://", adapter)
        s.mount("http://", adapter)
        s.headers.update(HEADERS)
        THREAD_LOCAL.session = s
    return THREAD_LOCAL.session

def clean_phone(phone_str):
    if not phone_str:
        return ""
    digits = re.sub(r"\D", "", str(phone_str))
    if len(digits) == 10:
        return f"{digits[:3]}-{digits[3:6]}-{digits[6:]}"
    return str(phone_str).strip()

def format_name(basic, enum_type):
    if not basic:
        return ""
    if enum_type == "NPI-2":
        return str(basic.get("organization_name") or "").strip()
    else:
        parts = []
        for f in ["first_name", "middle_name", "last_name", "credential"]:
            val = str(basic.get(f) or "").strip()
            if val and val != "--":
                parts.append(val)
        return " ".join(parts).strip()

def format_ao_name(basic):
    if not basic:
        return ""
    parts = []
    for f in ["authorized_official_name_prefix", "authorized_official_first_name",
              "authorized_official_middle_name", "authorized_official_last_name",
              "authorized_official_name_suffix", "authorized_official_credential"]:
        val = str(basic.get(f) or "").strip()
        if val and val != "--":
            parts.append(val)
    return " ".join(parts).strip()

def fetch_npi_data(npi, retries=3, backoff=0.5):
    """
    Fetches NPI record from official CMS NPPES API and extracts
    Locations Count, Providers Count, and core practice details.
    """
    npi_clean = str(npi).replace(".0", "").strip()
    session = get_session()
    
    url = f"{API_ENDPOINT}?version=2.1&number={npi_clean}"
    
    for attempt in range(retries):
        try:
            resp = session.get(url, timeout=12)
            if resp.status_code == 200:
                data = resp.json()
                results = data.get("results", [])
                
                if not results:
                    return {
                        "NPI ID": npi_clean,
                        "Entity Type": "Not Found",
                        "Provider / Organization Name": "",
                        "Number of Locations": 0,
                        "Number of Providers": 0,
                        "Primary Practice Address": "",
                        "City": "",
                        "State": "",
                        "ZIP": "",
                        "Phone": "",
                        "Secondary Locations Count": 0,
                        "Taxonomies Count": 0,
                        "Authorized Official Name": "",
                        "Authorized Official Title": "",
                        "Authorized Official Phone": "",
                        "Status": "Not Found"
                    }
                
                item = results[0]
                enum_type = item.get("enumeration_type", "")
                basic = item.get("basic", {})
                status_raw = basic.get("status", "")
                status = "Active" if status_raw == "A" else ("Deactivated" if status_raw == "D" else status_raw)
                
                # Name & Type
                entity_label = "Organization (NPI-2)" if enum_type == "NPI-2" else ("Individual (NPI-1)" if enum_type == "NPI-1" else enum_type)
                name = format_name(basic, enum_type)
                
                # Addresses & Location count
                addresses = item.get("addresses", [])
                loc_addrs = [a for a in addresses if a.get("address_purpose") == "LOCATION"]
                mail_addrs = [a for a in addresses if a.get("address_purpose") == "MAILING"]
                practice_locations = item.get("practiceLocations", [])
                
                primary_addr = loc_addrs[0] if loc_addrs else (mail_addrs[0] if mail_addrs else {})
                street = primary_addr.get("address_1", "")
                if primary_addr.get("address_2"):
                    street += f", {primary_addr.get('address_2')}"
                city = primary_addr.get("city", "")
                state = primary_addr.get("state", "")
                zip_code = primary_addr.get("postal_code", "")
                phone = clean_phone(primary_addr.get("telephone_number", ""))
                
                full_primary_addr = ", ".join(filter(bool, [street, city, state, zip_code]))
                
                # Number of locations = 1 (Primary Location) + count of secondary practice locations
                secondary_count = len(practice_locations)
                num_locations = (1 if full_primary_addr else 0) + secondary_count
                
                # Taxonomies & Provider count
                taxonomies = item.get("taxonomies", [])
                tax_count = len([t for t in taxonomies if t.get("code")])
                
                if enum_type == "NPI-1":
                    num_providers = 1
                else:
                    # For Organization: based on distinct taxonomy specialties / group members, minimum 1
                    num_providers = max(1, tax_count)
                
                # Authorized Official (for organizations)
                ao_name = format_ao_name(basic)
                ao_title = str(basic.get("authorized_official_title_or_position") or "").strip()
                ao_phone = clean_phone(basic.get("authorized_official_telephone_number", ""))
                
                return {
                    "NPI ID": npi_clean,
                    "Entity Type": entity_label,
                    "Provider / Organization Name": name,
                    "Number of Locations": num_locations,
                    "Number of Providers": num_providers,
                    "Primary Practice Address": full_primary_addr,
                    "City": city,
                    "State": state,
                    "ZIP": zip_code,
                    "Phone": phone,
                    "Secondary Locations Count": secondary_count,
                    "Taxonomies Count": tax_count,
                    "Authorized Official Name": ao_name,
                    "Authorized Official Title": ao_title,
                    "Authorized Official Phone": ao_phone,
                    "Status": status
                }
            elif resp.status_code == 429:
                time.sleep(backoff * (attempt + 1) * 2)
            else:
                time.sleep(backoff * (attempt + 1))
        except Exception:
            time.sleep(backoff * (attempt + 1))
            
    # Check fallback dataset
    fb = fetch_fallback(npi_clean)
    if fb:
        return fb

    return {
        "NPI ID": npi_clean,
        "Entity Type": "Not Found",
        "Provider / Organization Name": "",
        "Number of Locations": 0,
        "Number of Providers": 0,
        "Primary Practice Address": "",
        "City": "",
        "State": "",
        "ZIP": "",
        "Phone": "",
        "Secondary Locations Count": 0,
        "Taxonomies Count": 0,
        "Authorized Official Name": "",
        "Authorized Official Title": "",
        "Authorized Official Phone": "",
        "Status": "Not Found"
    }

def main():
    parser = argparse.ArgumentParser(description="NPI Location & Provider Scraper")
    parser.add_argument("--input", default=DEFAULT_INPUT, help="Path to input CSV file")
    parser.add_argument("--output", default=DEFAULT_OUTPUT, help="Path to output CSV file")
    parser.add_argument("--cache", default=DEFAULT_CACHE, help="Path to JSON cache file")
    parser.add_argument("--threads", type=int, default=20, help="Number of worker threads (default: 20)")
    parser.add_argument("--limit", type=int, default=None, help="Limit number of rows to process for testing")
    args = parser.parse_args()

    if not os.path.exists(args.input):
        print(f"[ERROR] Input file not found: {args.input}")
        sys.exit(1)

    print(f"\n{'='*70}")
    print(f"🚀 NPI Location & Provider Counter / Scraper")
    print(f"   Input File : {args.input}")
    print(f"   Output File: {args.output}")
    print(f"   Cache File : {args.cache}")
    print(f"   Workers    : {args.threads}")
    print(f"{'='*70}\n")

    # Load cache
    cache = {}
    if os.path.exists(args.cache):
        try:
            with open(args.cache, "r", encoding="utf-8") as f:
                cache = json.load(f)
            print(f"📦 Loaded {len(cache):,} cached NPI records.")
        except Exception as e:
            print(f"⚠️ Could not load cache: {e}. Starting fresh.")
            cache = {}

    # Read input CSV
    df_in = pd.read_csv(args.input, low_memory=False)
    # Find NPI column
    npi_col = None
    for col in df_in.columns:
        if "NPI" in col.upper():
            npi_col = col
            break
    if not npi_col:
        npi_col = df_in.columns[0]

    raw_npis = df_in[npi_col].dropna().astype(str).str.replace(r"\.0$", "", regex=True).str.strip().tolist()
    if args.limit:
        raw_npis = raw_npis[:args.limit]

    unique_npis = []
    seen = set()
    for n in raw_npis:
        if n and n not in seen:
            seen.add(n)
            unique_npis.append(n)

    to_fetch = [n for n in unique_npis if n not in cache]
    print(f"📊 Total unique NPIs : {len(unique_npis):,}")
    print(f"⚡ Already cached    : {len(unique_npis) - len(to_fetch):,}")
    print(f"🔄 Remaining to fetch: {len(to_fetch):,}\n")

    # Save function for atomic writes
    def save_cache_and_output():
        with open(args.cache, "w", encoding="utf-8") as f:
            json.dump(cache, f, indent=2)
        # Build DataFrame aligned with input order
        out_rows = []
        for npi in raw_npis:
            if npi in cache:
                out_rows.append(cache[npi])
            else:
                out_rows.append({"NPI ID": npi, "Status": "Pending"})
        df_out = pd.DataFrame(out_rows)
        df_out.to_csv(args.output, index=False)

    if to_fetch:
        print(f"⏳ Processing {len(to_fetch):,} records with {args.threads} threads...")
        start_time = time.time()
        processed_count = 0
        save_lock = threading.Lock()

        with ThreadPoolExecutor(max_workers=args.threads) as executor:
            future_to_npi = {executor.submit(fetch_npi_data, npi): npi for npi in to_fetch}
            
            with tqdm(total=len(to_fetch), desc="Scraping NPIs", unit="npi") as pbar:
                for future in as_completed(future_to_npi):
                    npi = future_to_npi[future]
                    try:
                        res = future.result()
                    except Exception as e:
                        res = {
                            "NPI ID": npi,
                            "Entity Type": "Error",
                            "Provider / Organization Name": "",
                            "Number of Locations": 0,
                            "Number of Providers": 0,
                            "Status": f"Exception: {str(e)[:30]}"
                        }
                    
                    with save_lock:
                        cache[npi] = res
                        processed_count += 1
                        pbar.update(1)
                        
                        # Checkpoint every 250 records
                        if processed_count % 250 == 0:
                            save_cache_and_output()

        elapsed = time.time() - start_time
        print(f"\n✅ Completed fetching in {elapsed:.1f}s ({len(to_fetch) / max(elapsed, 0.1):.1f} NPI/s).")

    # Final save
    save_cache_and_output()
    print(f"🎉 Final output saved to: {args.output}")

    # Summary statistics
    try:
        df_final = pd.read_csv(args.output)
        print("\n" + "="*50)
        print("📈 SCRAPING SUMMARY")
        print("="*50)
        print(f"Total Rows Processed : {len(df_final):,}")
        print(f"Organizations (NPI-2): {(df_final['Entity Type'] == 'Organization (NPI-2)').sum():,}")
        print(f"Individuals (NPI-1)  : {(df_final['Entity Type'] == 'Individual (NPI-1)').sum():,}")
        print(f"Active Status        : {(df_final['Status'] == 'Active').sum():,}")
        print(f"Avg Locations / NPI  : {df_final['Number of Locations'].mean():.2f}")
        print(f"Avg Providers / NPI  : {df_final['Number of Providers'].mean():.2f}")
        print("="*50 + "\n")
    except Exception as e:
        print(f"Summary notice: {e}")

if __name__ == "__main__":
    main()
