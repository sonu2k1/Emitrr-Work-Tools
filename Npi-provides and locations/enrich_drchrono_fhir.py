#!/usr/bin/env python3
"""
Enriches `input_drchrono_fhir.csv` (118 rows) with:
  - Domain     (via Valentin-Search/scraper.py using org name + city + state)
  - #Location  (via CMS NPPES Registry API v2.1 + local npi_cache.json)
  - #Provider  (via CMS NPPES Registry API v2.1 + local npi_cache.json)

Handles duplicate/placeholder NPIs (e.g. 1234567890, 1234567893, mismatched
organization names) by falling back to NPPES organization_name + state search.
"""

import json
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from difflib import SequenceMatcher

import pandas as pd
import requests

BASE_DIR = "/Users/sonusingh/Emitrr-Works-Tools/Npi-provides and locations"
VALENTIN_DIR = "/Users/sonusingh/Emitrr-Works-Tools/Valentin-Search"
INPUT_CSV = os.path.join(BASE_DIR, "input_drchrono_fhir.csv")
OUTPUT_CSV = os.path.join(BASE_DIR, "drchrono_fhir_enriched.csv")
CACHE_FILE = os.path.join(BASE_DIR, "npi_cache.json")

sys.path.insert(0, VALENTIN_DIR)
import scraper as valentin_scraper  # noqa: E402

API_ENDPOINT = "https://npiregistry.cms.hhs.gov/api/"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept": "application/json",
}

US_STATES = {
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL", "GA",
    "HI", "ID", "IL", "IN", "IA", "KS", "KY", "LA", "ME", "MD",
    "MA", "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH", "NJ",
    "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA", "RI", "SC",
    "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY",
    "DC", "PR",
}

PLACEHOLDER_NPIS = {"1234567890", "1234567893", "0000000000", "9999999999"}


def parse_city_state(addr: str):
    if not addr:
        return "", ""
    parts = [p.strip() for p in str(addr).split(",") if p.strip()]
    clean = [p for p in parts if p.upper() not in ("US", "USA", "UNITED_STATES", "UNITED STATES")]
    state = ""
    city = ""
    for i in range(len(clean) - 1, -1, -1):
        tok = clean[i].upper().strip()
        if tok in US_STATES:
            state = tok
            if i > 0:
                city = clean[i - 1].strip()
            break
    # Avoid numeric zip as city
    if city and city.isdigit():
        city = ""
    return city, state


def norm_org(s: str) -> str:
    s = re.sub(r"\b(LLC|INC|INCORPORATED|CORP|CORPORATION|PLLC|PC|P\.C\.|LTD|PA|P\.A\.|SC|S\.C\.|LLP|APC|MD|M\.D\.|DPM)\b\.?", "", str(s), flags=re.I)
    return re.sub(r"[^A-Z0-9]", "", s.upper())


def extract_counts_from_item(item: dict):
    enum_type = item.get("enumeration_type", "")
    addresses = item.get("addresses", [])
    loc_addrs = [a for a in addresses if a.get("address_purpose") == "LOCATION"]
    mail_addrs = [a for a in addresses if a.get("address_purpose") == "MAILING"]
    practice_locations = item.get("practiceLocations", [])

    primary_addr = loc_addrs[0] if loc_addrs else (mail_addrs[0] if mail_addrs else {})
    has_primary = bool(primary_addr.get("address_1") or primary_addr.get("city"))
    num_locations = (1 if has_primary else 0) + len(practice_locations)
    if num_locations == 0:
        num_locations = 1

    taxonomies = item.get("taxonomies", [])
    tax_count = len([t for t in taxonomies if t.get("code")])
    num_providers = 1 if enum_type == "NPI-1" else max(1, tax_count)

    basic = item.get("basic", {})
    if enum_type == "NPI-2":
        npi_name = str(basic.get("organization_name") or "").strip()
    else:
        npi_name = f"{basic.get('first_name', '')} {basic.get('last_name', '')}".strip()
    return num_locations, num_providers, npi_name


def query_nppes(params: dict):
    params = dict(params)
    params["version"] = "2.1"
    for attempt in range(3):
        try:
            r = requests.get(API_ENDPOINT, params=params, headers=HEADERS, timeout=10)
            if r.status_code == 200:
                return r.json().get("results", [])
            if r.status_code in (403, 429):
                time.sleep(1.5 + attempt)
        except Exception:
            time.sleep(0.5)
    return []


def lookup_npi_counts(org_name: str, npi: str, state: str, cache: dict):
    npi_clean = str(npi).replace(".0", "").strip()
    org_upper = org_name.upper()
    is_test = any(w in org_upper for w in ("SANDBOX TEST", "DORI PRACTICE", "MEDULAHEALTH_TEST"))

    if is_test:
        return "", ""

    # 1. Try direct NPI first (if not a known placeholder)
    if re.match(r"^\d{10}$", npi_clean) and npi_clean not in PLACEHOLDER_NPIS:
        results = query_nppes({"number": npi_clean})
        if results:
            locs, provs, npi_name = extract_counts_from_item(results[0])
            # Check if the NPI actually belongs to this organization (some drchrono rows reuse another practice's NPI!)
            sim = SequenceMatcher(None, norm_org(org_name), norm_org(npi_name)).ratio()
            if sim >= 0.45 or not state:
                return locs, provs
        elif npi_clean in cache:
            rec = cache[npi_clean]
            npi_name = str(rec.get("Provider / Organization Name", ""))
            sim = SequenceMatcher(None, norm_org(org_name), norm_org(npi_name)).ratio()
            if sim >= 0.45:
                return rec.get("Number of Locations", 1), rec.get("Number of Providers", 1)

    # 2. Fallback: Search NPPES by organization_name + state (fixes mismatched/placeholder NPIs)
    clean_v = re.sub(r"\b(LLC|INC|INCORPORATED|CORP|CORPORATION|PLLC|PC|P\.C\.|LTD|PA|P\.A\.|SC|S\.C\.|LLP|APC)\b\.?", "", org_name, flags=re.I)
    clean_v = re.sub(r"[^A-Za-z0-9\s]", " ", clean_v)
    clean_v = " ".join(clean_v.split()).strip()
    if len(clean_v) >= 3:
        params = {"organization_name": clean_v + "*", "limit": 8}
        if state:
            params["state"] = state
        results = query_nppes(params)
        if not results and len(clean_v.split()) >= 2:
            params["organization_name"] = " ".join(clean_v.split()[:2]) + "*"
            results = query_nppes(params)
        if results:
            best = max(results, key=lambda it: SequenceMatcher(None, norm_org(org_name), norm_org(extract_counts_from_item(it)[2])).ratio())
            locs, provs, npi_name = extract_counts_from_item(best)
            if SequenceMatcher(None, norm_org(org_name), norm_org(npi_name)).ratio() >= 0.45:
                return locs, provs

    # 3. Last resort: if direct NPI existed in NPPES even with low name similarity (e.g. DBA), use it
    if re.match(r"^\d{10}$", npi_clean) and npi_clean not in PLACEHOLDER_NPIS:
        if npi_clean in cache:
            rec = cache[npi_clean]
            return rec.get("Number of Locations", 1), rec.get("Number of Providers", 1)
        results = query_nppes({"number": npi_clean})
        if results:
            locs, provs, _ = extract_counts_from_item(results[0])
            return locs, provs

    return "", ""


def process_row(idx: int, row: dict, cache: dict):
    org = str(row.get("organization_name", "")).strip()
    npi = str(row.get("identifier_value", "")).strip()
    addr = str(row.get("address", "")).strip()
    city, state = parse_city_state(addr)

    # Skip obvious sandbox/test records
    if any(w in org.upper() for w in ("SANDBOX TEST", "DORI PRACTICE", "MEDULAHEALTH_TEST")):
        return idx, "", "", ""

    # 1. Domain via Valentin-Search
    domain = ""
    try:
        dres = valentin_scraper.find_practice_domain(org, country="US", city=city, state=state)
        domain = (dres.get("Domain") or "").strip().lower()
    except Exception:
        domain = ""

    # 2. #Location & #Provider via CMS NPPES
    locs, provs = lookup_npi_counts(org, npi, state, cache)
    return idx, domain, locs, provs


def main():
    df = pd.read_csv(INPUT_CSV, dtype=str).fillna("")
    print(f"Loaded {len(df)} rows from {INPUT_CSV}")

    cache = {}
    if os.path.exists(CACHE_FILE):
        try:
            with open(CACHE_FILE, "r", encoding="utf-8") as f:
                cache = json.load(f)
            print(f"Loaded {len(cache)} cached NPI records.")
        except Exception:
            cache = {}

    domains = [""] * len(df)
    locations = [""] * len(df)
    providers = [""] * len(df)

    done = 0
    lock = threading.Lock()
    start = time.time()

    with ThreadPoolExecutor(max_workers=12) as executor:
        futs = {executor.submit(process_row, i, row.to_dict(), cache): i for i, row in df.iterrows()}
        for fut in as_completed(futs):
            idx, dom, locs, provs = fut.result()
            domains[idx] = dom
            locations[idx] = locs
            providers[idx] = provs
            with lock:
                done += 1
                if done % 20 == 0 or done == len(df):
                    print(f"[{done}/{len(df)}] elapsed={time.time() - start:.1f}s", flush=True)

    df["Domain"] = domains
    df["#Location"] = locations
    df["#Provider"] = providers

    df.to_csv(OUTPUT_CSV, index=False, encoding="utf-8-sig")

    dom_found = sum(1 for d in domains if str(d).strip())
    loc_found = sum(1 for l in locations if str(l).strip())
    prov_found = sum(1 for p in providers if str(p).strip())
    print(f"\nSaved: {OUTPUT_CSV}")
    print(f"Domain found    : {dom_found} / {len(df)}")
    print(f"#Location found : {loc_found} / {len(df)}")
    print(f"#Provider found : {prov_found} / {len(df)}")


if __name__ == "__main__":
    main()
