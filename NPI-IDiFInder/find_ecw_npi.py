#!/usr/bin/env python3
"""
High-Precision NPI Identifier & Practice Enricher for EclinicalWorks FHIR Dataset
Processes 18,236 clinical organizations and matches them against CMS NPPES Registry.
Features:
- Smart name normalization & DBA handling
- Multi-tier waterfall search (Legal name, DBA, Stem/core name, Provider name, Address)
- Address scoring (ZIP, City, State, Street)
- Persistent resume & checkpointing
- Multi-threaded execution with rate-limit protection
"""

import os
import sys
import re
import time
import json
import urllib.parse
import urllib.request
import requests
from concurrent.futures import ThreadPoolExecutor, as_completed
import pandas as pd

# Paths
BASE_DIR = "/Users/sonusingh/Emitrr-Works-Tools/NPI-IDiFInder"
INPUT_CSV = os.path.join(BASE_DIR, "EclinicalWorks FHIR-  copy - Sheet2.csv")
OUTPUT_CSV = os.path.join(BASE_DIR, "EclinicalWorks_FHIR_NPI_Enriched.csv")
CACHE_FILE = os.path.join(BASE_DIR, "ecw_npi_cache.json")
BACKUP_NPI_CSV = "/Users/sonusingh/Emitrr-Works-Tools/NPI to PN/NPI_Practice_Names_Enriched_18k_backup.csv"
LOCAL_NPI_JSON = "/Users/sonusingh/Emitrr-Works-Tools/NPI to PN/npi_cache.json"

API_ENDPOINT = "https://npiregistry.cms.hhs.gov/api/"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
}

def parse_address(addr_str):
    """Parses full address string into structured parts."""
    if not isinstance(addr_str, str) or not addr_str.strip():
        return {'state': '', 'zip5': '', 'city': '', 'street': ''}
    
    parts = [p.strip() for p in addr_str.split(',')]
    state = ''
    zip5 = ''
    city = ''
    street = parts[0] if parts else ''

    for p in parts:
        z = re.search(r'\b\d{5}\b', p)
        if z and not zip5:
            zip5 = z.group(0)

    # Standard format: ..., CITY, STATE, ZIP, US
    if len(parts) >= 4 and parts[-1].upper() == 'US':
        sm = re.search(r'\b([A-Z]{2})\b', parts[-3])
        if sm and sm.group(1) not in ['US', 'PO']:
            state = sm.group(1)
        city = parts[-4].strip()
    elif len(parts) >= 3:
        for p in parts:
            sm = re.search(r'\b([A-Z]{2})\b', p)
            if sm and sm.group(1) not in ['US', 'PO']:
                state = sm.group(1)
                break

    return {'state': state, 'zip5': zip5, 'city': city, 'street': street}

def clean_org_variants(org):
    """Generates ordered search candidate names."""
    if not isinstance(org, str) or not org.strip():
        return []
    
    variants = []
    # 1. Check DBA split
    parts = re.split(r'\b(DBA|D/B/A|A/K/A|F/K/A)\b', org, flags=re.I)
    if len(parts) > 1:
        legal = parts[0].strip()
        dba = parts[-1].strip()
        variants.extend([dba, legal])
    else:
        variants.append(org)
    
    cleaned_list = []
    for v in variants:
        # Strip entity suffixes
        c = re.sub(r'\b(LLC|INC|INCORPORATED|CORP|CORPORATION|PLLC|PC|P\.C\.|LTD|PA|P\.A\.|SC|S\.C\.|LLP)\b\.?', '', v, flags=re.I)
        c = re.sub(r'[^a-zA-Z0-9\s]', ' ', c).strip()
        c = ' '.join(c.split())
        if c and c not in cleaned_list:
            cleaned_list.append(c)
        
        # Slash/dash removal variant (e.g. 24/7 -> 247)
        c_no_punct = re.sub(r'[\/\-]', '', v)
        c_no_punct = re.sub(r'\b(LLC|INC|CORP|PLLC|PC|LTD|PA|SC)\b\.?', '', c_no_punct, flags=re.I)
        c_no_punct = ' '.join(re.sub(r'[^a-zA-Z0-9\s]', ' ', c_no_punct).split())
        if c_no_punct and c_no_punct not in cleaned_list:
            cleaned_list.append(c_no_punct)

        # Single leading 0 removal (0TLC -> TLC)
        if c.startswith('0') and len(c) > 1 and c[1].isalpha():
            c2 = c[1:].strip()
            if c2 not in cleaned_list:
                cleaned_list.append(c2)

    return cleaned_list

def query_nppes_api(params, retries=2):
    """Queries official CMS NPPES API endpoint with retries."""
    params['version'] = '2.1'
    url = API_ENDPOINT + '?' + urllib.parse.urlencode(params)
    for attempt in range(retries):
        try:
            r = requests.get(url, headers=HEADERS, timeout=5)
            if r.status_code == 200:
                data = r.json()
                return data.get('results', [])
        except Exception:
            time.sleep(0.2)
    return []

def score_match(result_item, addr_info):
    """Scores candidate NPI record based on location match."""
    score = 0
    t_zip = addr_info.get('zip5', '')
    t_city = addr_info.get('city', '').upper()
    t_state = addr_info.get('state', '').upper()
    t_street = addr_info.get('street', '').upper()
    
    addresses = result_item.get('addresses', [])
    for a in addresses:
        r_zip = a.get('postal_code', '')[:5]
        r_city = a.get('city', '').upper()
        r_state = a.get('state', '').upper()
        r_addr1 = a.get('address_1', '').upper()
        
        if t_zip and r_zip == t_zip:
            score += 40
        if t_city and r_city == t_city:
            score += 25
        if t_state and r_state == t_state:
            score += 15
        if t_street and r_addr1:
            tokens = [t for t in r_addr1.split() if len(t) > 3 and not t.isdigit()]
            if any(tok in t_street for tok in tokens):
                score += 20
    return score

def extract_npi_fields(r):
    """Extracts target fields from an NPPES record."""
    if not r:
        return {
            'NPI ID': '',
            'NPI Name': '',
            'NPI Type': '',
            'Primary Practice Address': '',
            'Phone': '',
            'Primary Specialty': '',
            'Match Status': 'Not Found'
        }

    npi = str(r.get('number', '')).strip()
    enum_type = r.get('enumeration_type', '')
    basic = r.get('basic', {})
    
    if enum_type == 'NPI-2':
        name = str(basic.get('organization_name') or '').strip()
        npi_type = 'Organization'
    elif enum_type == 'NPI-1':
        first = str(basic.get('first_name') or '').strip()
        last = str(basic.get('last_name') or '').strip()
        cred = str(basic.get('credential') or '').strip()
        name = f"{first} {last}".strip()
        if cred:
            name = f"{name}, {cred}"
        npi_type = 'Individual'
    else:
        name = str(basic.get('organization_name') or '').strip()
        npi_type = enum_type

    addresses = r.get('addresses', [])
    loc_addr = None
    for a in addresses:
        if a.get('address_purpose') == 'LOCATION':
            loc_addr = a
            break
    if not loc_addr and addresses:
        loc_addr = addresses[0]

    addr_formatted = ''
    phone = ''
    if loc_addr:
        l1 = str(loc_addr.get('address_1') or '').strip()
        l2 = str(loc_addr.get('address_2') or '').strip()
        street = f"{l1} {l2}".strip() if l2 else l1
        city = str(loc_addr.get('city') or '').strip()
        state = str(loc_addr.get('state') or '').strip()
        postal = str(loc_addr.get('postal_code') or '').strip()
        if len(postal) == 9 and '-' not in postal:
            postal = f"{postal[:5]}-{postal[5:]}"
        loc_line = f"{city}, {state} {postal}".strip()
        addr_formatted = f"{street}, {loc_line}" if street and loc_line else (street or loc_line)
        phone = str(loc_addr.get('telephone_number') or '').strip()

    taxonomies = r.get('taxonomies', [])
    primary_tax = ''
    for t in taxonomies:
        if t.get('primary'):
            primary_tax = str(t.get('desc') or '').strip()
            break
    if not primary_tax and taxonomies:
        primary_tax = str(taxonomies[0].get('desc') or '').strip()

    return {
        'NPI ID': npi,
        'NPI Name': name,
        'NPI Type': npi_type,
        'Primary Practice Address': addr_formatted,
        'Phone': phone,
        'Primary Specialty': primary_tax,
        'Match Status': 'Matched'
    }

def find_npi_for_row(org_name, addr_str, local_db=None):
    """Hierarchical search for a single clinic row."""
    addr_info = parse_address(addr_str)
    state = addr_info['state']
    zip5 = addr_info['zip5']
    city = addr_info['city']
    
    # 0. Check Local DB Index
    if local_db:
        norm_org = re.sub(r'[^A-Z0-9]', '', str(org_name).upper())
        if (norm_org, state) in local_db:
            return local_db[(norm_org, state)]
        if norm_org in local_db:
            return local_db[norm_org]

    # Generate search candidates
    variants = clean_org_variants(org_name)
    results = []

    # Strategy 1: Exact Clean Names with State
    for v in variants:
        p = {'organization_name': v + '*', 'limit': 8}
        if state:
            p['state'] = state
        results = query_nppes_api(p)
        if results:
            break
        
        # Strategy 2: First 2 significant words
        words = v.split()
        if len(words) >= 2:
            p = {'organization_name': ' '.join(words[:2]) + '*', 'limit': 8}
            if state:
                p['state'] = state
            results = query_nppes_api(p)
            if results:
                break

    # Strategy 3: Individual Doctor Name Search
    if not results:
        m = re.search(r'^(?:DR\.?\s+)?([A-Za-z]+)\s+(?:[A-Za-z]\.?\s+)?([A-Za-z]+)', org_name)
        if m:
            first, last = m.group(1), m.group(2)
            p = {'first_name': first, 'last_name': last, 'limit': 8}
            if state:
                p['state'] = state
            results = query_nppes_api(p)

    # Strategy 4: Postal Code + Keyword
    if not results and zip5:
        for v in variants:
            tokens = [t for t in v.split() if len(t) >= 4 and not t.isdigit()]
            if tokens:
                p = {'postal_code': zip5, 'organization_name': f"*{tokens[0]}*", 'limit': 5}
                results = query_nppes_api(p)
                if results:
                    break

    if not results:
        return extract_npi_fields(None)

    if len(results) == 1:
        return extract_npi_fields(results[0])

    best = max(results, key=lambda x: score_match(x, addr_info))
    return extract_npi_fields(best)

def build_local_database():
    """Builds fast local in-memory index from 89k backup and 25k json cache."""
    db = {}
    print("Indexing local NPI caches for instant matches...")
    
    # 1. 25k JSON Cache
    if os.path.exists(LOCAL_NPI_JSON):
        try:
            with open(LOCAL_NPI_JSON, "r", encoding="utf-8") as f:
                data = json.load(f)
            for npi, rec in data.items():
                pname = str(rec.get('Practice Name', '')).strip().upper()
                dba = str(rec.get('Doing Business As (DBA)', '')).strip().upper()
                st = str(rec.get('State', '')).strip().upper()
                res = {
                    'NPI ID': str(npi),
                    'NPI Name': pname,
                    'NPI Type': rec.get('NPI Type', 'Organization'),
                    'Primary Practice Address': f"{rec.get('Address', '')}, {rec.get('City', '')}, {st} {rec.get('ZIP', '')}",
                    'Phone': rec.get('Phone', ''),
                    'Primary Specialty': rec.get('Primary Specialty', ''),
                    'Match Status': 'Matched'
                }
                for name_str in [pname, dba]:
                    if name_str:
                        norm = re.sub(r'[^A-Z0-9]', '', name_str)
                        if norm:
                            db[(norm, st)] = res
                            db[norm] = res
        except Exception as e:
            print(f"Error loading {LOCAL_NPI_JSON}: {e}")

    # 2. 89k Backup CSV
    if os.path.exists(BACKUP_NPI_CSV):
        try:
            df_b = pd.read_csv(BACKUP_NPI_CSV, low_memory=False)
            for idx, r in df_b.iterrows():
                npi = str(r['NPI']).split('.')[0].strip()
                if not npi.isdigit() or len(npi) != 10:
                    continue
                pname = str(r.get('Practice Name', '')).strip().upper()
                dba = str(r.get('Doing Business As (DBA)', '')).strip().upper()
                st = str(r.get('State', '')).strip().upper()
                res = {
                    'NPI ID': npi,
                    'NPI Name': pname,
                    'NPI Type': str(r.get('NPI Type', 'Organization')),
                    'Primary Practice Address': f"{r.get('Address', '')}, {r.get('City', '')}, {st} {r.get('ZIP', '')}",
                    'Phone': str(r.get('Phone', '')),
                    'Primary Specialty': str(r.get('Primary Specialty', '')),
                    'Match Status': 'Matched'
                }
                for name_str in [pname, dba]:
                    if name_str and name_str != 'NAN':
                        norm = re.sub(r'[^A-Z0-9]', '', name_str)
                        if norm and norm not in db:
                            db[(norm, st)] = res
                            db[norm] = res
        except Exception as e:
            print(f"Error loading {BACKUP_NPI_CSV}: {e}")

    print(f"Total local NPI indexed records: {len(db)}")
    return db

def main():
    print("=" * 80)
    print("EclinicalWorks FHIR - Complete NPI Identifier & Enrichment Pipeline")
    print("=" * 80)

    # 1. Load CSV
    print(f"Loading input CSV: {INPUT_CSV}")
    df = pd.read_csv(INPUT_CSV)
    total_rows = len(df)
    print(f"Total rows to enrich: {total_rows}")

    # 2. Load Local Database
    local_db = build_local_database()

    # 3. Check for Existing Checkpoint
    checkpoint_records = {}
    if os.path.exists(CACHE_FILE):
        try:
            with open(CACHE_FILE, "r", encoding="utf-8") as f:
                checkpoint_records = json.load(f)
            print(f"Loaded {len(checkpoint_records)} existing cached results from checkpoint.")
        except Exception:
            checkpoint_records = {}

    # Target columns
    enriched_cols = ['NPI ID', 'NPI Name', 'NPI Type', 'Primary Practice Address', 'Phone', 'Primary Specialty', 'Match Status']

    # 4. Processing Loop with Multithreading
    max_workers = 12
    batch_size = 60
    start_time = time.time()

    indices_to_process = []
    for idx in range(total_rows):
        cache_key = f"{df.iloc[idx]['organization_name']}|{df.iloc[idx]['address']}"
        if cache_key not in checkpoint_records:
            indices_to_process.append((idx, cache_key))

    print(f"Rows already cached: {len(checkpoint_records)} | Rows remaining: {len(indices_to_process)}")

    if indices_to_process:
        print(f"\nProcessing {len(indices_to_process)} rows with {max_workers} worker threads...")
        for b_start in range(0, len(indices_to_process), batch_size):
            batch = indices_to_process[b_start:b_start + batch_size]
            
            with ThreadPoolExecutor(max_workers=max_workers) as executor:
                future_to_item = {
                    executor.submit(
                        find_npi_for_row, 
                        df.iloc[idx]['organization_name'], 
                        df.iloc[idx]['address'], 
                        local_db
                    ): (idx, key)
                    for idx, key in batch
                }
                
                for future in as_completed(future_to_item):
                    idx, key = future_to_item[future]
                    try:
                        res = future.result()
                    except Exception as e:
                        res = extract_npi_fields(None)
                        res['Match Status'] = f"Error: {e}"
                    checkpoint_records[key] = res

            # Save checkpoint to disk every batch
            with open(CACHE_FILE + ".tmp", "w", encoding="utf-8") as f:
                json.dump(checkpoint_records, f)
            os.replace(CACHE_FILE + ".tmp", CACHE_FILE)

            # Build intermediate CSV every 500 rows or on finish
            done_count = len(checkpoint_records)
            elapsed = time.time() - start_time
            rate = (done_count - (total_rows - len(indices_to_process))) / max(elapsed, 0.1)
            rem_rows = total_rows - done_count
            eta_mins = (rem_rows / max(rate, 0.01)) / 60
            
            if (done_count % 250 == 0) or (done_count == total_rows):
                print(f"[{done_count}/{total_rows}] Progress: {done_count/total_rows*100:.1f}% | Speed: {rate:.1f} rows/s | ETA: {eta_mins:.1f} mins")

    # 5. Build Final Output CSV
    print("\nGenerating final enriched datasets...")
    records = []
    for idx, r in df.iterrows():
        key = f"{r['organization_name']}|{r['address']}"
        info = checkpoint_records.get(key, extract_npi_fields(None))
        row_dict = r.to_dict()
        for c in enriched_cols:
            row_dict[c] = info.get(c, '')
        records.append(row_dict)

    enriched_df = pd.DataFrame(records)
    enriched_df.to_csv(OUTPUT_CSV, index=False)
    print(f"[OK] Full Enriched Dataset saved to: {OUTPUT_CSV}")

    # Also update original CSV with NPI ID column
    df['NPI ID'] = enriched_df['NPI ID']
    df.to_csv(INPUT_CSV, index=False)
    print(f"[OK] Original CSV updated in-place with NPI ID column: {INPUT_CSV}")

    # Summary
    matched_count = (enriched_df['Match Status'] == 'Matched').sum()
    print("\n" + "=" * 80)
    print("ENRICHMENT SUMMARY")
    print("=" * 80)
    print(f"Total rows processed: {len(enriched_df):>6}")
    print(f"Successfully matched: {matched_count:>6} ({matched_count/len(enriched_df)*100:.1f}%)")
    print(f"Not found:            {len(enriched_df)-matched_count:>6} ({(len(enriched_df)-matched_count)/len(enriched_df)*100:.1f}%)")
    print("=" * 80)

if __name__ == '__main__':
    main()
