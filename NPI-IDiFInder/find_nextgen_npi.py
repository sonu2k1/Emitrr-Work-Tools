#!/usr/bin/env python3
"""
High-Precision NPI Identifier & Practice Enricher for NextGen FHIR Dataset
Processes 7,343 clinical organizations:
- Directly utilizes existing 3,500 NPI identifiers in 'identifier_value'
- Matches remaining 3,843 missing records against CMS NPPES Registry using multi-tier waterfall
- Normalizes organization & doctor names, handles DBAs & practice codes
- Enriches full practice details: NPI ID, Name, Type, Address, Phone, Specialty, Match Status
- Features multi-threading, atomic checkpointing, and automatic resume.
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
INPUT_CSV = os.path.join(BASE_DIR, "NextGen FHIR - Main.csv")
OUTPUT_CSV = os.path.join(BASE_DIR, "NextGen_FHIR_NPI_Enriched.csv")
CACHE_FILE = os.path.join(BASE_DIR, "nextgen_npi_cache.json")
ECW_CACHE_FILE = os.path.join(BASE_DIR, "ecw_npi_cache.json")
BACKUP_NPI_CSV = "/Users/sonusingh/Emitrr-Works-Tools/NPI to PN/NPI_Practice_Names_Enriched_18k_backup.csv"
LOCAL_NPI_JSON = "/Users/sonusingh/Emitrr-Works-Tools/NPI to PN/npi_cache.json"

API_ENDPOINT = "https://npiregistry.cms.hhs.gov/api/"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
}

US_STATES = {
    'AL', 'AK', 'AZ', 'AR', 'CA', 'CO', 'CT', 'DE', 'FL', 'GA',
    'HI', 'ID', 'IL', 'IN', 'IA', 'KS', 'KY', 'LA', 'ME', 'MD',
    'MA', 'MI', 'MN', 'MS', 'MO', 'MT', 'NE', 'NV', 'NH', 'NJ',
    'NM', 'NY', 'NC', 'ND', 'OH', 'OK', 'OR', 'PA', 'RI', 'SC',
    'SD', 'TN', 'TX', 'UT', 'VT', 'VA', 'WA', 'WV', 'WI', 'WY',
    'DC', 'PR', 'VI', 'GU', 'AS', 'MP'
}

def parse_address(addr_str):
    """Parses full address string into structured parts: state, zip5, city, street."""
    if not isinstance(addr_str, str) or not addr_str.strip():
        return {'state': '', 'zip5': '', 'city': '', 'street': ''}
    
    parts = [p.strip() for p in addr_str.split(',') if p.strip()]
    state = ''
    zip5 = ''
    city = ''
    street = parts[0] if parts else ''

    # Filter out trailing USA/US
    clean_parts = [p for p in parts if p.upper() not in ['USA', 'US', 'UNITED STATES']]
    
    # 1. State: look from right to left
    state_idx = -1
    for i in range(len(clean_parts) - 1, -1, -1):
        p = clean_parts[i].upper()
        tokens = p.split()
        for tok in tokens:
            if tok in US_STATES:
                state = tok
                state_idx = i
                break
        if state:
            break

    # 2. Zip: look for 5 or 9 digit number from right to left
    for p in reversed(clean_parts):
        m9 = re.search(r'\b(\d{5})\d{4}\b', p)
        if m9:
            zip5 = m9.group(1)
            break
        m5 = re.search(r'\b(\d{5})\b', p)
        if m5:
            zip5 = m5.group(1)
            break

    # 3. City: part immediately preceding state_idx
    if state_idx > 0:
        state_part = clean_parts[state_idx]
        tokens = state_part.split()
        if len(tokens) > 1 and tokens[-1].upper() == state:
            city = ' '.join(tokens[:-1])
        else:
            city = clean_parts[state_idx - 1]
    elif len(clean_parts) >= 2:
        city = clean_parts[-2]

    # Clean city from suite/street descriptors
    city = re.sub(r'\b(SUITE|STE|UNIT|BLDG|APT|DEPT|PO BOX|BOX|FLOOR|FL)\b.*', '', city, flags=re.I).strip()

    return {'state': state, 'zip5': zip5, 'city': city, 'street': street}

def clean_org_variants(org):
    """Generates ordered candidate search variants for an organization name."""
    if not isinstance(org, str) or not org.strip():
        return []
    
    raw = org.strip()
    # Strip practice numeric prefixes like '02 VERA WHOLE HEALTH' or '032-ZEE BEST PRACTICE'
    raw = re.sub(r'^\d+[\s\-\.]+', '', raw).strip()
    if not raw:
        raw = org.strip()

    variants = []
    # 1. Check DBA split
    parts = re.split(r'\b(DBA|D/B/A|A/K/A|F/K/A)\b', raw, flags=re.I)
    if len(parts) > 1:
        legal = parts[0].strip()
        dba = parts[-1].strip()
        variants.extend([dba, legal])
    else:
        variants.append(raw)
    
    cleaned_list = []
    for v in variants:
        # Strip entity suffixes
        c = re.sub(r'\b(LLC|INC|INCORPORATED|CORP|CORPORATION|PLLC|PC|P\.C\.|LTD|PA|P\.A\.|SC|S\.C\.|LLP|APC)\b\.?', '', v, flags=re.I)
        c = re.sub(r'[^a-zA-Z0-9\s]', ' ', c).strip()
        c = ' '.join(c.split())
        if c and c not in cleaned_list:
            cleaned_list.append(c)
        
        # Punctuation-stripped variant
        c_no_punct = re.sub(r'[\/\-]', '', v)
        c_no_punct = re.sub(r'\b(LLC|INC|CORP|PLLC|PC|LTD|PA|SC|APC)\b\.?', '', c_no_punct, flags=re.I)
        c_no_punct = ' '.join(re.sub(r'[^a-zA-Z0-9\s]', ' ', c_no_punct).split())
        if c_no_punct and c_no_punct not in cleaned_list:
            cleaned_list.append(c_no_punct)

    return cleaned_list

def extract_doctor_name(org):
    """Attempts to extract doctor First and Last name if the org name is a practitioner."""
    if not isinstance(org, str):
        return None, None
    raw = org.strip()
    raw = re.sub(r'^\d+[\s\-\.]+', '', raw).strip()

    # Pattern 1: DR. FIRST LAST / DR FIRST M LAST
    m = re.search(r'^(?:DR\.?\s+)([A-Za-z]+)\s+(?:[A-Za-z]\.?\s+)?([A-Za-z]+)', raw, flags=re.I)
    if m:
        return m.group(1).upper(), m.group(2).upper()
    
    # Pattern 2: FIRST LAST, MD / FIRST LAST MD / FIRST LAST DO / FIRST LAST NP
    m2 = re.search(r'^([A-Za-z]+)\s+(?:[A-Za-z]\.?\s+)?([A-Za-z]+)(?:,\s*|\s+)(?:MD|DO|NP|DDS|DMD|DC|OD|AUD|PA-C|APRN|FNP)\b', raw, flags=re.I)
    if m2:
        return m2.group(1).upper(), m2.group(2).upper()

    return None, None

def query_nppes_api(params, retries=3):
    """Queries official CMS NPPES API endpoint with retries and rate limiting."""
    params['version'] = '2.1'
    url = API_ENDPOINT + '?' + urllib.parse.urlencode(params)
    for attempt in range(retries):
        try:
            r = requests.get(url, headers=HEADERS, timeout=6)
            if r.status_code == 200:
                data = r.json()
                return data.get('results', [])
            elif r.status_code == 429:
                time.sleep(1.0 + attempt * 0.5)
        except Exception:
            time.sleep(0.3)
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
        if t_city and r_city and (t_city in r_city or r_city in t_city):
            score += 25
        if t_state and r_state == t_state:
            score += 15
        if t_street and r_addr1:
            tokens = [t for t in r_addr1.split() if len(t) > 3 and not t.isdigit()]
            if any(tok in t_street for tok in tokens):
                score += 20
    return score

def extract_npi_fields(r, match_status='Matched'):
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
        'Match Status': match_status
    }

def find_npi_for_row(org_name, addr_str, local_db=None):
    """Hierarchical search for a single clinical row without NPI."""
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
        if len(v) < 3 and not v.isalpha():
            continue
        p = {'organization_name': v + '*', 'limit': 8}
        if state:
            p['state'] = state
        results = query_nppes_api(p)
        if results:
            break

    # Strategy 2: First 2 significant words
    if not results:
        for v in variants:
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
        doc_first, doc_last = extract_doctor_name(org_name)
        if doc_first and doc_last:
            p = {'first_name': doc_first, 'last_name': doc_last, 'limit': 8}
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
        return extract_npi_fields(results[0], match_status='Matched')

    best = max(results, key=lambda x: score_match(x, addr_info))
    return extract_npi_fields(best, match_status='Matched')

def fetch_direct_npi(npi):
    """Directly queries NPPES for an already known 10-digit NPI."""
    results = query_nppes_api({'number': npi})
    if results:
        return extract_npi_fields(results[0], match_status='Existing NPI')
    return {
        'NPI ID': npi,
        'NPI Name': '',
        'NPI Type': '',
        'Primary Practice Address': '',
        'Phone': '',
        'Primary Specialty': '',
        'Match Status': 'Existing NPI (Unverified)'
    }

def build_local_database():
    """Builds fast local in-memory index from existing ECW cache and backups."""
    db = {}
    print("Indexing local caches for rapid lookup...")
    
    # 1. ECW cache
    if os.path.exists(ECW_CACHE_FILE):
        try:
            with open(ECW_CACHE_FILE, "r", encoding="utf-8") as f:
                ecw_data = json.load(f)
            for key, rec in ecw_data.items():
                if rec.get('Match Status') == 'Matched' and rec.get('NPI ID'):
                    org = key.split('|')[0]
                    norm = re.sub(r'[^A-Z0-9]', '', org.upper())
                    if norm:
                        db[norm] = rec
        except Exception as e:
            print(f"Note: ECW cache indexing error: {e}")

    # 2. 25k JSON Cache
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
        except Exception:
            pass

    # 3. 89k Backup CSV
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
        except Exception:
            pass

    print(f"Total local NPI indexed records: {len(db)}")
    return db

def main():
    print("=" * 80)
    print("NextGen FHIR - Complete NPI Identifier & Enrichment Pipeline")
    print("=" * 80)

    # 1. Load CSV
    print(f"Loading input CSV: {INPUT_CSV}")
    df = pd.read_csv(INPUT_CSV)
    total_rows = len(df)
    print(f"Total rows in dataset: {total_rows}")

    # Identify existing NPIs vs rows needing search
    def format_npi(val):
        if pd.isna(val):
            return None
        try:
            s = str(int(float(val))).strip()
            return s if len(s) == 10 and s.isdigit() else None
        except:
            return None

    existing_npi_mask = (df['identifier_type'] == 'NPI') & df['identifier_value'].notna()
    existing_npis = df['identifier_value'].apply(format_npi)

    n_existing = (existing_npis.notna()).sum()
    n_to_search = total_rows - n_existing
    print(f"Rows with existing NPI in identifier_value: {n_existing}")
    print(f"Rows requiring NPPES registry matching:    {n_to_search}")

    # 2. Load Local Database
    local_db = build_local_database()

    # 3. Check for Existing Checkpoint
    checkpoint_records = {}
    if os.path.exists(CACHE_FILE):
        try:
            with open(CACHE_FILE, "r", encoding="utf-8") as f:
                checkpoint_records = json.load(f)
            print(f"Loaded {len(checkpoint_records)} existing cached records from checkpoint.")
        except Exception:
            checkpoint_records = {}

    # Target enrichment columns
    enriched_cols = ['NPI ID', 'NPI Name', 'NPI Type', 'Primary Practice Address', 'Phone', 'Primary Specialty', 'Match Status']

    # 4. Phase A: Fast direct enrichment for existing NPIs
    print("\n--- Phase A: Processing Existing NPI Identifiers ---")
    unique_existing_npis = list(set([n for n in existing_npis if n]))
    print(f"Unique existing NPIs to verify/enrich: {len(unique_existing_npis)}")
    
    npi_details_cache = {}
    npis_to_fetch = [n for n in unique_existing_npis if f"NPI_{n}" not in checkpoint_records]
    print(f"Existing NPIs already cached: {len(unique_existing_npis) - len(npis_to_fetch)} | To fetch: {len(npis_to_fetch)}")

    if npis_to_fetch:
        max_workers = 14
        batch_size = 60
        start_t = time.time()
        for b_start in range(0, len(npis_to_fetch), batch_size):
            batch = npis_to_fetch[b_start:b_start + batch_size]
            with ThreadPoolExecutor(max_workers=max_workers) as executor:
                future_to_npi = {executor.submit(fetch_direct_npi, n): n for n in batch}
                for future in as_completed(future_to_npi):
                    n = future_to_npi[future]
                    try:
                        res = future.result()
                    except Exception as e:
                        res = {
                            'NPI ID': n,
                            'NPI Name': '',
                            'NPI Type': '',
                            'Primary Practice Address': '',
                            'Phone': '',
                            'Primary Specialty': '',
                            'Match Status': 'Existing NPI'
                        }
                    checkpoint_records[f"NPI_{n}"] = res

            # Save checkpoint
            with open(CACHE_FILE + ".tmp", "w", encoding="utf-8") as f:
                json.dump(checkpoint_records, f)
            os.replace(CACHE_FILE + ".tmp", CACHE_FILE)

            done_n = b_start + len(batch)
            elapsed = time.time() - start_t
            rate = done_n / max(elapsed, 0.1)
            print(f"[Phase A: {done_n}/{len(npis_to_fetch)}] {done_n/len(npis_to_fetch)*100:.1f}% | Speed: {rate:.1f} npi/s")

    # Map existing NPI records to row cache keys
    for idx, r in df.iterrows():
        npi = existing_npis.iloc[idx]
        if npi:
            cache_key = f"{r['organization_name']}|{r['address']}"
            if cache_key not in checkpoint_records:
                cached_rec = checkpoint_records.get(f"NPI_{npi}")
                if cached_rec:
                    checkpoint_records[cache_key] = cached_rec
                else:
                    checkpoint_records[cache_key] = {
                        'NPI ID': npi,
                        'NPI Name': '',
                        'NPI Type': '',
                        'Primary Practice Address': '',
                        'Phone': '',
                        'Primary Specialty': '',
                        'Match Status': 'Existing NPI'
                    }

    # 5. Phase B: Search and match rows without NPI
    print("\n--- Phase B: Waterfall Matching for Missing NPIs ---")
    indices_to_search = []
    for idx in range(total_rows):
        if not existing_npis.iloc[idx]:
            cache_key = f"{df.iloc[idx]['organization_name']}|{df.iloc[idx]['address']}"
            if cache_key not in checkpoint_records:
                indices_to_search.append((idx, cache_key))

    print(f"Missing NPI rows already cached: {n_to_search - len(indices_to_search)} | Remaining to search: {len(indices_to_search)}")

    if indices_to_search:
        max_workers = 12
        batch_size = 50
        start_time = time.time()
        total_search_tasks = len(indices_to_search)

        for b_start in range(0, total_search_tasks, batch_size):
            batch = indices_to_search[b_start:b_start + batch_size]
            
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

            # Save checkpoint
            with open(CACHE_FILE + ".tmp", "w", encoding="utf-8") as f:
                json.dump(checkpoint_records, f)
            os.replace(CACHE_FILE + ".tmp", CACHE_FILE)

            done_count = b_start + len(batch)
            elapsed = time.time() - start_time
            rate = done_count / max(elapsed, 0.1)
            rem = total_search_tasks - done_count
            eta_mins = (rem / max(rate, 0.01)) / 60
            
            if (done_count % 100 == 0) or (done_count == total_search_tasks):
                print(f"[Phase B: {done_count}/{total_search_tasks}] Progress: {done_count/total_search_tasks*100:.1f}% | Speed: {rate:.1f} rows/s | ETA: {eta_mins:.1f} mins")

    # 6. Build Final Enriched Dataset
    print("\nGenerating final enriched datasets...")
    records = []
    for idx, r in df.iterrows():
        key = f"{r['organization_name']}|{r['address']}"
        info = checkpoint_records.get(key)
        if not info:
            npi = existing_npis.iloc[idx]
            if npi:
                info = checkpoint_records.get(f"NPI_{npi}", extract_npi_fields(None))
            else:
                info = extract_npi_fields(None)
        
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
    has_npi_count = (enriched_df['NPI ID'].astype(str).str.strip() != '').sum()
    print("\n" + "=" * 80)
    print("ENRICHMENT SUMMARY")
    print("=" * 80)
    print(f"Total rows processed: {len(enriched_df):>6}")
    print(f"Total NPI IDs found:  {has_npi_count:>6} ({has_npi_count/len(enriched_df)*100:.1f}%)")
    print(f"Existing NPI rows:    {n_existing:>6}")
    print(f"Newly matched rows:   {has_npi_count - n_existing:>6}")
    print(f"Unmatched rows:       {len(enriched_df)-has_npi_count:>6} ({(len(enriched_df)-has_npi_count)/len(enriched_df)*100:.1f}%)")
    print("=" * 80)

if __name__ == '__main__':
    main()
