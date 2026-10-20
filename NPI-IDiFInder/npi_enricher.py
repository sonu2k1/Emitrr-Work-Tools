#!/usr/bin/env python3
"""
NPI Registry Data Enricher
Queries official CMS NPPES Registry API (npiregistry.cms.hhs.gov/api)
Extracts:
  - NPI
  - Name
  - NPI Type (Organization / Individual)
  - Primary Practice Address
  - Phone
  - Primary Taxonomy
"""

import os
import sys
import re
import time
import json
import argparse
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
import pandas as pd

API_ENDPOINT = "https://npiregistry.cms.hhs.gov/api/"
DEFAULT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko)"
}

def parse_address(addr_str):
    """
    Parses full address string e.g.:
    '107 SUCCESS 620 N MAIN ST STE 301, BLACKSBURG, VA, 24060-0391, US'
    into {street, city, state, zip}
    """
    if not isinstance(addr_str, str) or not addr_str.strip():
        return {}
    parts = [p.strip() for p in addr_str.split(',')]
    if len(parts) >= 4:
        country = parts[-1].strip()
        zip_raw = parts[-2].strip()
        state = parts[-3].strip()
        city = parts[-4].strip()
        street = ', '.join(parts[:-4]).strip()
        
        # Extract 5-digit zip
        z_match = re.search(r'\b\d{5}\b', zip_raw)
        zip_5 = z_match.group(0) if z_match else zip_raw[:5]
        
        # State abbreviation cleanup (ensure 2 uppercase letters)
        st_match = re.search(r'\b[A-Za-z]{2}\b', state)
        st_clean = st_match.group(0).upper() if st_match else state[:2].upper()
        
        return {
            'street': street,
            'city': city,
            'state': st_clean,
            'zip': zip_5,
            'zip_full': zip_raw
        }
    return {'street': addr_str}

def clean_org_name(name):
    """Clean company name for broader API search matching."""
    if not isinstance(name, str) or not name.strip():
        return ""
    # Remove DBA / AKA tags if present
    name = re.split(r'\b(DBA|A/K/A|F/K/A)\b', name, flags=re.IGNORECASE)[0]
    # Remove entity suffixes
    name = re.sub(r'\b(LLC|INC|INCORPORATED|CORP|CORPORATION|PC|P\.C\.|PLLC|P\.L\.L\.C\.|LTD|CO|PA|P\.A\.|LLP|L\.L\.P\.)\b', '', name, flags=re.IGNORECASE)
    # Remove punctuation
    name = re.sub(r'[^a-zA-Z0-9\s]', ' ', name)
    # Collapse whitespace
    return ' '.join(name.split())

def extract_name_from_addr(addr):
    """
    Extracts prepended company or physician name from address string.
    E.g. 'ADVANCED ARTHRITIS CLINIC 1999 MOWRY AVE...', 'PAYTON REITER MD 2308 MAXWELL LN...'
    """
    if not isinstance(addr, str) or not addr.strip():
        return None
    street_part = addr.split(',')[0].strip()
    matches = list(re.finditer(r'\b\d{1,6}\s+(?:[NSEWnsew]\.?\s+)?[A-Za-z0-9]+(?:\s+(?:ST|STREET|AVE|AVENUE|RD|ROAD|BLVD|BOULEVARD|DR|DRIVE|LN|LANE|CT|COURT|WAY|PKWY|PARKWAY|HWY|HIGHWAY|CIR|CIRCLE|TRL|TRAIL|PL|PLACE)\b)', street_part, re.IGNORECASE))
    if matches:
        # Take the match and look at the prefix before it
        m = matches[-1]
        candidate = street_part[:m.start()].strip()
        if len(candidate) >= 2:
            return candidate
    return None

def detect_individual_name(name_str, addr_str):
    """
    Detects if entry corresponds to a person/physician (e.g. 'PAYTON REITER MD' or 'ABIGAIL KEMPH').
    Returns (first_name, last_name) or None
    """
    candidates = []
    # Check if address begins with a person name + title (e.g. "JEANNIE ROCKWELL 3L MEDICAL...", "PAYTON REITER MD...")
    if isinstance(addr_str, str):
        m = re.match(r'^(?:DR\.?\s+)?([A-Z][a-z]+|[A-Z]{2,})\s+([A-Z][a-z]+|[A-Z]{2,})\s+(?:MD|DO|DDS|DMD|DC|PT|OT|NP|PA|LCSW|LPC|PSYD|PHD)\b', addr_str.strip(), re.IGNORECASE)
        if m:
            candidates.append((m.group(1), m.group(2)))

    # Check name_str tokens
    if isinstance(name_str, str):
        tokens = [t for t in re.split(r'[\s,]+', name_str.strip()) if t]
        # Filter common words
        non_name_words = {'THE', 'AND', 'OF', 'FOR', 'CENTER', 'CLINIC', 'HOSPITAL', 'SERVICES', 'GROUP', 'ASSOCIATES', 'CARE', 'HEALTH'}
        if len(tokens) >= 2 and tokens[0].upper() not in non_name_words and tokens[1].upper() not in non_name_words:
            # Check if tokens[0] and tokens[1] are alphabetic
            if tokens[0].isalpha() and tokens[1].isalpha():
                candidates.append((tokens[0], tokens[1]))
            
    return candidates[0] if candidates else None

def query_nppes_api(params, retries=3, backoff=1.0):
    """Queries official CMS NPPES API endpoint."""
    params['version'] = '2.1'
    url = API_ENDPOINT + '?' + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers=DEFAULT_HEADERS)
    
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode('utf-8'))
                return data.get('results', [])
        except Exception as e:
            if attempt < retries - 1:
                time.sleep(backoff * (attempt + 1))
            else:
                return []
    return []

def extract_npi_fields(r):
    """
    Extracts the exact 6 target fields from NPPES JSON result:
      - NPI
      - Name
      - NPI Type
      - Primary Practice Address
      - Phone
      - Primary Taxonomy
    """
    if not r:
        return {
            'NPI': '',
            'Name': '',
            'NPI Type': '',
            'Primary Practice Address': '',
            'Phone': '',
            'Primary Taxonomy': '',
            'Match Status': 'Not Found'
        }

    npi = str(r.get('number', ''))
    enum_type = r.get('enumeration_type', '')
    basic = r.get('basic', {})
    
    # 1. Name & NPI Type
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

    # 2. Primary Practice Address & Phone
    # NPPES practice location is address_purpose == 'LOCATION'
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
        
        # Format 9-digit zip code: 330212340 -> 33021-2340
        if len(postal) == 9 and '-' not in postal:
            postal = f"{postal[:5]}-{postal[5:]}"
            
        loc_line = f"{city}, {state} {postal}".strip()
        addr_formatted = f"{street}, {loc_line}" if street and loc_line else (street or loc_line)
        phone = str(loc_addr.get('telephone_number') or '').strip()

    # 3. Primary Taxonomy
    taxonomies = r.get('taxonomies', [])
    primary_tax = ''
    for t in taxonomies:
        if t.get('primary'):
            primary_tax = str(t.get('desc') or '').strip()
            break
    if not primary_tax and taxonomies:
        primary_tax = str(taxonomies[0].get('desc') or '').strip()

    return {
        'NPI': npi,
        'Name': name,
        'NPI Type': npi_type,
        'Primary Practice Address': addr_formatted,
        'Phone': phone,
        'Primary Taxonomy': primary_tax,
        'Match Status': 'Matched'
    }

def score_match(result_item, target_addr):
    """Scores how well an NPPES result matches the target address info."""
    score = 0
    t_zip = target_addr.get('zip', '')
    t_city = target_addr.get('city', '').upper()
    t_street = target_addr.get('street', '').upper()
    
    addresses = result_item.get('addresses', [])
    for a in addresses:
        r_zip = a.get('postal_code', '')[:5]
        r_city = a.get('city', '').upper()
        r_addr1 = a.get('address_1', '').upper()
        
        if t_zip and r_zip == t_zip:
            score += 30
        if t_city and r_city == t_city:
            score += 20
        if t_street and r_addr1 and any(token in t_street for token in r_addr1.split() if len(token) > 3):
            score += 25
    return score

def find_npi_for_row(row):
    """
    Locates NPI record for a single row using hierarchical search strategies:
    1. Direct NPI ID lookup (if provided in sheet)
    2. Exact Organization Name with wildcard + State
    3. Cleaned Organization Name with wildcard + State
    4. Individual Provider Name search (if detected)
    5. Scoring & selecting best record
    """
    org_name = str(row['organization_name']).strip() if pd.notna(row['organization_name']) else ''
    addr_raw = str(row['address']).strip() if pd.notna(row['address']) else ''
    existing_npi = row.get('NPI ID')
    addr_info = parse_address(addr_raw)
    state = addr_info.get('state')

    # Strategy 1: Direct NPI Lookup if already available
    if pd.notna(existing_npi) and str(existing_npi).strip() and str(existing_npi).lower() != 'nan':
        raw_npi = str(existing_npi).split('.')[0].strip()
        if raw_npi.isdigit() and len(raw_npi) == 10:
            res = query_nppes_api({'number': raw_npi})
            if res:
                return extract_npi_fields(res[0])

    results = []

    # Strategy 2: Organization Name + State
    if org_name:
        first_term = org_name.split(',')[0].strip()
        p = {'organization_name': first_term + '*', 'limit': 10}
        if state:
            p['state'] = state
        results = query_nppes_api(p)

    # Strategy 2b: Name extracted from address prefix + State
    if not results and addr_raw:
        addr_name = extract_name_from_addr(addr_raw)
        if addr_name and addr_name.lower() != org_name.lower():
            p = {'organization_name': addr_name + '*', 'limit': 10}
            if state:
                p['state'] = state
            results = query_nppes_api(p)
            if not results:
                cleaned_addr_name = clean_org_name(addr_name)
                if cleaned_addr_name:
                    p = {'organization_name': cleaned_addr_name + '*', 'limit': 10}
                    if state:
                        p['state'] = state
                    results = query_nppes_api(p)

    # Strategy 3: Cleaned Organization Name
    if not results and org_name:
        cleaned = clean_org_name(org_name)
        if cleaned:
            p = {'organization_name': cleaned + '*', 'limit': 10}
            if state:
                p['state'] = state
            results = query_nppes_api(p)

    # Strategy 4: First 2-3 words of Org Name if still empty
    if not results and org_name:
        words = org_name.split()[:3]
        if len(words) >= 2:
            short_name = ' '.join(words)
            p = {'organization_name': short_name + '*', 'limit': 10}
            if state:
                p['state'] = state
            results = query_nppes_api(p)

    # Strategy 5: Detect Individual Provider Name
    if not results:
        indiv = detect_individual_name(org_name, addr_raw)
        if indiv:
            p = {'first_name': indiv[0] + '*', 'last_name': indiv[1] + '*', 'limit': 10}
            if state:
                p['state'] = state
            results = query_nppes_api(p)

    if not results:
        return extract_npi_fields(None)

    # If 1 result, return it
    if len(results) == 1:
        return extract_npi_fields(results[0])

    # Rank multiple results against target address
    best_item = max(results, key=lambda r: score_match(r, addr_info))
    return extract_npi_fields(best_item)

def process_file(input_file, output_file, max_workers=5, limit=None, delay=0.1):
    print(f"Reading input CSV: {input_file}")
    df = pd.read_csv(input_file)
    total_rows = len(df)
    print(f"Total rows in sheet: {total_rows}")
    
    if limit:
        df = df.head(limit)
        total_rows = len(df)
        print(f"Limiting to first {total_rows} rows for testing.")

    # Check for existing checkpoint/output to resume
    start_idx = 0
    existing_df = None
    if os.path.exists(output_file):
        try:
            existing_df = pd.read_csv(output_file)
            start_idx = len(existing_df)
            print(f"Found existing output with {start_idx} processed rows. Resuming from row {start_idx}...")
        except Exception:
            existing_df = None
            start_idx = 0

    # Exact target column names matching user request
    target_columns = ['NPI', 'Name', 'NPI Type', 'Primary Practice Address', 'Phone', 'Primary Taxonomy', 'Match Status']
    
    records = []
    if existing_df is not None and len(existing_df) > 0:
        records = existing_df.to_dict('records')

    print(f"Starting processing with {max_workers} worker threads...")
    start_time = time.time()
    
    # Process in batches of 25 to write incremental checkpoints
    batch_size = 25
    indices = list(range(start_idx, total_rows))
    
    for b_start in range(0, len(indices), batch_size):
        batch_indices = indices[b_start:b_start + batch_size]
        
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            future_to_idx = {
                executor.submit(find_npi_for_row, df.iloc[idx]): idx
                for idx in batch_indices
            }
            
            batch_results = {}
            for future in as_completed(future_to_idx):
                idx = future_to_idx[future]
                try:
                    res = future.result()
                except Exception as e:
                    res = extract_npi_fields(None)
                    res['Match Status'] = f"Error: {e}"
                batch_results[idx] = res

        # Append in proper row order
        for idx in batch_indices:
            row_dict = df.iloc[idx].to_dict()
            res = batch_results.get(idx, extract_npi_fields(None))
            for col in target_columns:
                val = res.get(col, '')
                # Ensure NPI is clean string
                if col == 'NPI' and val:
                    val = str(val).split('.')[0].strip()
                row_dict[col] = val
            records.append(row_dict)

        # Save checkpoint to disk
        out_df = pd.DataFrame(records)
        # Keep NPI as string without converting to float
        out_df['NPI'] = out_df['NPI'].fillna('').astype(str)
        out_df.to_csv(output_file, index=False)
        
        processed_count = len(records)
        elapsed = time.time() - start_time
        rate = (processed_count - start_idx) / elapsed if elapsed > 0 else 0
        rem = (total_rows - processed_count) / rate if rate > 0 else 0
        print(f"[{processed_count}/{total_rows}] Progress: {processed_count/total_rows*100:.1f}% | Rate: {rate:.1f} rows/s | ETA: {rem/60:.1f} mins")
        
        if delay > 0:
            time.sleep(delay)

    print(f"\nCompleted! Saved results to: {output_file}")
    
    # Summary
    final_df = pd.DataFrame(records)
    matched_count = (final_df['Match Status'] == 'Matched').sum()
    print(f"Matched: {matched_count}/{len(final_df)} ({matched_count/len(final_df)*100:.1f}%)")

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description="Enrich CSV with NPI Registry Data")
    parser.add_argument("--input", default="AdvancedMD FHIR - NPI ID -Sonu.csv", help="Input CSV path")
    parser.add_argument("--output", default="AdvancedMD_FHIR_NPI_ID_Sonu_Enriched.csv", help="Output CSV path")
    parser.add_argument("--limit", type=int, default=None, help="Process first N rows (for testing)")
    parser.add_argument("--workers", type=int, default=10, help="Number of concurrent workers")
    args = parser.parse_args()

    process_file(args.input, args.output, max_workers=args.workers, limit=args.limit)
