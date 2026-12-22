#!/usr/bin/env python3
"""
Enriches `input_tebra_fhir.csv` with:
  - NPI ID     (CMS NPPES Registry API v2.1 by org name + state/zip + doctor fallback)
  - Domain     (Valentin-Search/scraper.py using org name + city + state)
  - #Location  (CMS NPPES primary + practiceLocations count)
  - #Provider  (CMS NPPES taxonomies count for NPI-2, 1 for NPI-1)
"""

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
INPUT_CSV = os.path.join(BASE_DIR, "input_tebra_fhir.csv")
OUTPUT_CSV = os.path.join(BASE_DIR, "tebra_fhir_enriched.csv")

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

CLINICIAN_RE = re.compile(
    r"^([A-Za-z\.\-]+)\s+(?:[A-Za-z]\.?\s+)?([A-Za-z\-\']+)(?:,\s*|\s+)(?:MD|M\.D\.|DO|D\.O\.|DPM|APRN|MSN|FNP|NP|PA)\b",
    re.I,
)


def parse_address_parts(addr: str):
    if not addr:
        return "", "", ""
    parts = [p.strip() for p in str(addr).split(",") if p.strip()]
    clean = [p for p in parts if p.upper() not in ("US", "USA", "UNITED_STATES", "UNITED STATES")]
    state, city, zip5 = "", "", ""
    for p in reversed(clean):
        m = re.search(r"\b(\d{5})\b", p)
        if m:
            zip5 = m.group(1)
            break
    for i in range(len(clean) - 1, -1, -1):
        tok = clean[i].upper().strip()
        if tok in US_STATES:
            state = tok
            if i > 0:
                city = clean[i - 1].strip()
            break
    return city, state, zip5


def norm_name(s: str) -> str:
    s = re.sub(r"\b(LLC|INC|INCORPORATED|CORP|CORPORATION|PLLC|PC|P\.C\.|LTD|PA|P\.A\.|SC|S\.C\.|LLP|APC|DBA|MD|M\.D\.|DO|D\.O\.|DPM)\b\.?", "", str(s), flags=re.I)
    return re.sub(r"[^A-Z0-9]", "", s.upper())


def clean_search_name(org: str) -> str:
    s = re.sub(r"\|\d+$", "", org).strip()
    s = re.sub(r"^DBA\s+", "", s, flags=re.I).strip()
    s = re.sub(r"\b(LLC|INC|INCORPORATED|CORP|CORPORATION|PLLC|PC|P\.C\.|LTD|PA|P\.A\.|SC|S\.C\.|LLP|APC)\b\.?", "", s, flags=re.I)
    s = re.sub(r"[^A-Za-z0-9\s]", " ", s)
    return " ".join(s.split()).strip()


def query_nppes(params: dict):
    params = dict(params)
    params["version"] = "2.1"
    for attempt in range(3):
        try:
            r = requests.get(API_ENDPOINT, params=params, headers=HEADERS, timeout=10)
            if r.status_code == 200:
                return r.json().get("results", [])
            if r.status_code in (403, 429):
                time.sleep(1.2 + attempt)
        except Exception:
            time.sleep(0.5)
    return []


def score_item(item: dict, org_name: str, zip5: str, city: str) -> float:
    basic = item.get("basic", {})
    enum_type = item.get("enumeration_type", "")
    if enum_type == "NPI-2":
        cands = [str(basic.get("organization_name") or "")]
        for o in item.get("other_names", []):
            if o.get("organization_name"):
                cands.append(str(o["organization_name"]))
        bonus = 8.0
    else:
        cands = [f"{basic.get('first_name', '')} {basic.get('last_name', '')}".strip()]
        bonus = 0.0

    tnorm = norm_name(org_name)
    best_sim = max((SequenceMatcher(None, tnorm, norm_name(c)).ratio() * 100.0 for c in cands if c), default=0.0)

    loc_bonus = 0.0
    for a in item.get("addresses", []):
        if zip5 and str(a.get("postal_code", ""))[:5] == zip5:
            loc_bonus = max(loc_bonus, 30.0)
        elif city and city.upper() == str(a.get("city", "")).upper():
            loc_bonus = max(loc_bonus, 15.0)
    return best_sim + loc_bonus + bonus


def extract_fields(item: dict):
    npi = str(item.get("number", "")).strip()
    enum_type = item.get("enumeration_type", "")
    addresses = item.get("addresses", [])
    loc_addrs = [a for a in addresses if a.get("address_purpose") == "LOCATION"]
    mail_addrs = [a for a in addresses if a.get("address_purpose") == "MAILING"]
    plocs = item.get("practiceLocations", [])
    primary = loc_addrs[0] if loc_addrs else (mail_addrs[0] if mail_addrs else {})
    num_locs = (1 if (primary.get("address_1") or primary.get("city")) else 0) + len(plocs)
    if num_locs == 0:
        num_locs = 1
    tax_count = len([t for t in item.get("taxonomies", []) if t.get("code")])
    num_provs = 1 if enum_type == "NPI-1" else max(1, tax_count)
    return npi, num_locs, num_provs


def lookup_npi(org_name: str, city: str, state: str, zip5: str):
    if "TESTING PRACTICE" in org_name.upper():
        return "", "", ""

    clean_v = clean_search_name(org_name)
    results = []

    # Tier 1: Org name + state
    if len(clean_v) >= 3:
        p = {"organization_name": clean_v + "*", "limit": 10}
        if state:
            p["state"] = state
        results = query_nppes(p)

    # Tier 2: First 2-3 words + state
    if not results and len(clean_v.split()) >= 2:
        for k in (3, 2):
            if len(clean_v.split()) >= k:
                p = {"organization_name": " ".join(clean_v.split()[:k]) + "*", "limit": 10}
                if state:
                    p["state"] = state
                results = query_nppes(p)
                if results:
                    break

    # Tier 3: Org name nationwide (no state)
    if not results and len(clean_v) >= 4:
        results = query_nppes({"organization_name": clean_v + "*", "limit": 10})

    # Tier 4: Individual doctor name
    if not results:
        m = CLINICIAN_RE.search(org_name)
        if m:
            p = {"first_name": m.group(1).replace(".", "").upper(), "last_name": m.group(2).upper(), "limit": 10}
            if state:
                p["state"] = state
            results = query_nppes(p)

    # Tier 5: ZIP + first distinctive word
    if not results and zip5:
        toks = [t for t in clean_v.split() if len(t) >= 4]
        if toks:
            results = query_nppes({"postal_code": zip5, "organization_name": f"*{toks[0]}*", "limit": 10})

    if not results:
        return "", "", ""

    best = max(results, key=lambda it: score_item(it, org_name, zip5, city))
    sc = score_item(best, org_name, zip5, city)
    if sc < 52.0:
        return "", "", ""
    return extract_fields(best)


def process_row(idx: int, row: dict):
    org = str(row.get("organization_name", "")).strip()
    addr = str(row.get("address", "")).strip()
    city, state, zip5 = parse_address_parts(addr)

    if "TESTING PRACTICE" in org.upper():
        return idx, "", "", "", ""

    npi, locs, provs = lookup_npi(org, city, state, zip5)
    domain = ""
    try:
        q_org = clean_search_name(org) or org
        dres = valentin_scraper.find_practice_domain(q_org, country="US", city=city, state=state)
        domain = (dres.get("Domain") or "").strip().lower()
    except Exception:
        domain = ""
    return idx, npi, domain, locs, provs


def main():
    df = pd.read_csv(INPUT_CSV, dtype=str).fillna("")
    print(f"Loaded {len(df)} rows from {INPUT_CSV}")

    npis = [""] * len(df)
    domains = [""] * len(df)
    locs_arr = [""] * len(df)
    provs_arr = [""] * len(df)

    done = 0
    lock = threading.Lock()
    start = time.time()

    with ThreadPoolExecutor(max_workers=12) as executor:
        futs = {executor.submit(process_row, i, row.to_dict()): i for i, row in df.iterrows()}
        for fut in as_completed(futs):
            idx, npi, dom, locs, provs = fut.result()
            npis[idx] = npi
            domains[idx] = dom
            locs_arr[idx] = locs
            provs_arr[idx] = provs
            with lock:
                done += 1
                if done % 20 == 0 or done == len(df):
                    print(f"[{done}/{len(df)}] elapsed={time.time() - start:.1f}s", flush=True)

    df["NPI ID"] = npis
    df["Domain"] = domains
    df["#Location"] = locs_arr
    df["#Provider"] = provs_arr

    df.to_csv(OUTPUT_CSV, index=False, encoding="utf-8-sig")

    print(f"\nSaved: {OUTPUT_CSV}")
    print(f"NPI ID found    : {sum(1 for x in npis if str(x).strip())} / {len(df)}")
    print(f"Domain found    : {sum(1 for x in domains if str(x).strip())} / {len(df)}")
    print(f"#Location found : {sum(1 for x in locs_arr if str(x).strip())} / {len(df)}")
    print(f"#Provider found : {sum(1 for x in provs_arr if str(x).strip())} / {len(df)}")


if __name__ == "__main__":
    main()
