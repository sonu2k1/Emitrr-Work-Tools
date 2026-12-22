#!/usr/bin/env python3
"""
High-Speed Epic FHIR Enricher (1,315 rows):
  - NPI ID     (from existing valid 10-digit NPIs, else local 81k NPI cache + CMS NPPES v2.1)
  - Domain     (from workspace caches, non-shared fhir_endpoint_url domain, or Valentin-Search)
  - #Location  (from CMS NPPES primary + practiceLocations count / npi_cache.json)
  - #Provider  (from CMS NPPES taxonomies count for NPI-2, 1 for NPI-1)
"""

import glob
import json
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from difflib import SequenceMatcher
from urllib.parse import urlparse

import pandas as pd
import requests

BASE_DIR = "/Users/sonusingh/Emitrr-Works-Tools/Npi-provides and locations"
VALENTIN_DIR = "/Users/sonusingh/Emitrr-Works-Tools/Valentin-Search"
NPI_FINDER_DIR = "/Users/sonusingh/Emitrr-Works-Tools/NPI-IDiFInder"

INPUT_CSV = os.path.join(BASE_DIR, "input_epic_fhir.csv")
OUTPUT_CSV = os.path.join(BASE_DIR, "epic_fhir_enriched.csv")
NPI_LOC_CACHE = os.path.join(BASE_DIR, "npi_cache.json")
CHECKPOINT_JSON = os.path.join(BASE_DIR, "epic_fhir_checkpoint.json")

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

PLACEHOLDER_NPIS = {
    "0000000000", "9999999999", "1122334455", "1234567890", "1234567893",
    "1400000000", "1627363736",
}

SHARED_FHIR_DOMAINS = {
    "epichosted.com", "ochin.org", "medcity.net", "providence.org",
    "mercy.net", "ardenthealth.com", "allina.com", "parkview.com",
    "hhchealth.org", "health-partners.org", "gundersenhealth.org",
    "osfhealthcare.org", "bmhcc.org", "uihealthcare.org", "sanfordhealth.org",
    "fairview.org", "multicare.org", "unc.edu", "unch.unc.edu", "osumc.edu",
    "prevea.com", "metrohealth.org", "bronsonhg.org", "midmichigan.net",
    "chs-mi.com", "lvh.com", "lluh.org", "mhs.net", "musc.edu",
    "saintfrancis.com", "umc.edu", "wellstar.org", "wellspan.org",
    "adventhealth.com", "piedmont.org", "stelizabeth.com", "trihealth.com",
    "ochsner.org", "northmemorial.com", "shannonhealth.org", "renown.org",
    "bch.org", "asante.org", "bozemanhealth.org", "chmca.org", "crmcwy.org",
    "deaconess.com", "franciscanalliance.org", "harrishealth.org", "hfhs.org",
    "integrisok.com", "mercycare.org", "mvhealthsystem.org", "nghs.org",
    "overlakehospital.org", "reliantmedicalgroup.org", "thedacare.org",
    "ucdmc.ucdavis.edu", "uch.edu", "uchealth.com", "umm.edu", "vumc.org",
    "wisc.edu", "xtensys.com", "bayhealth.org", "bmc.org", "catholichealth.net",
    "christushealth.org", "healthcare.cigna.com", "cigna.com",
    "everhealthsoftware.com", "netsmartcloud.com",
}


def parse_first_state(addr: str) -> str:
    if not addr:
        return ""
    for line in str(addr).splitlines():
        for part in line.split(","):
            tok = part.strip().upper()
            if tok in US_STATES:
                return tok
    return ""


def extract_valid_npis(val: str) -> list:
    if not val:
        return []
    found = re.findall(r"\b(\d{10})\b", str(val))
    seen = set()
    out = []
    for n in found:
        if n not in PLACEHOLDER_NPIS and not n.startswith("990000") and n not in seen:
            seen.add(n)
            out.append(n)
    return out


def norm_org(s: str) -> str:
    s = re.sub(r"\b(LLC|INC|INCORPORATED|CORP|CORPORATION|PLLC|PC|P\.C\.|LTD|PA|P\.A\.|SC|S\.C\.|LLP|APC|HEALTH|SYSTEM|HOSPITAL|CENTER|CENTERS|CLINIC|CLINICS|MEDICAL|GROUP|THE|OF|AND)\b\.?", "", str(s), flags=re.I)
    return re.sub(r"[^A-Z0-9]", "", s.upper())


def clean_org_query(org: str) -> str:
    s = re.sub(r"\|.*$", "", org).strip()
    s = re.sub(r"\s*[-–—]\s*.*$", "", s).strip() if len(s) > 40 else s
    s = re.sub(r"\b(LLC|INC|INCORPORATED|CORP|CORPORATION|PLLC|PC|P\.C\.|LTD|PA|P\.A\.|SC|S\.C\.|LLP|APC|MYCHART)\b\.?", "", s, flags=re.I)
    s = re.sub(r"[^A-Za-z0-9\s]", " ", s)
    return " ".join(s.split()).strip()


def extract_domain_from_fhir_url(url: str) -> str:
    if not url:
        return ""
    try:
        host = urlparse(str(url).strip()).hostname or ""
        host = host.lower().strip()
        if not host:
            return ""
        parts = host.split(".")
        if len(parts) < 2:
            return ""
        root = ".".join(parts[-2:])
        if root in SHARED_FHIR_DOMAINS or host in SHARED_FHIR_DOMAINS:
            return ""
        if any(host.endswith("." + sd) for sd in SHARED_FHIR_DOMAINS):
            return ""
        # Handle subdomains like fhir.kp.org -> kp.org, api.ccf.org -> ccf.org
        return root
    except Exception:
        return ""


def load_workspace_domain_cache() -> dict:
    cache = {}
    for p in sorted(glob.glob(os.path.join(VALENTIN_DIR, "output_*.csv"))):
        try:
            df = pd.read_csv(p, dtype=str).fillna("")
        except Exception:
            continue
        if "Domain" not in df.columns or "Domain Status" not in df.columns:
            continue
        name_col = next((c for c in ("Practice Name", "organization_name", "Business Name", "Name") if c in df.columns), None)
        if not name_col:
            continue
        for _, r in df.iterrows():
            if r.get("Domain Status", "").strip() == "Found":
                d = r.get("Domain", "").strip().lower()
                k = r.get(name_col, "").strip().lower()
                if d and k and k not in cache:
                    cache[k] = d
    return cache


def load_npi_caches():
    npi_details = {}
    if os.path.exists(NPI_LOC_CACHE):
        try:
            with open(NPI_LOC_CACHE, "r", encoding="utf-8") as f:
                npi_details = json.load(f)
        except Exception:
            pass

    org_to_npi = {}
    for fname in ("ecw_npi_cache.json", "nextgen_npi_cache.json", "therapyportal_npi_cache.json"):
        fpath = os.path.join(NPI_FINDER_DIR, fname)
        if not os.path.exists(fpath):
            continue
        try:
            with open(fpath, "r", encoding="utf-8") as f:
                data = json.load(f)
            for key, rec in data.items():
                npi = str(rec.get("NPI ID") or "").strip()
                if re.match(r"^\d{10}$", npi) and npi not in PLACEHOLDER_NPIS:
                    org = key.split("|")[0].strip().lower()
                    if org and org not in org_to_npi:
                        org_to_npi[org] = npi
                    nname = str(rec.get("NPI Name") or "").strip().lower()
                    if nname and nname not in org_to_npi:
                        org_to_npi[nname] = npi
        except Exception:
            pass
    return npi_details, org_to_npi


def query_nppes(params: dict):
    p = dict(params)
    p["version"] = "2.1"
    for attempt in range(3):
        try:
            r = requests.get(API_ENDPOINT, params=p, headers=HEADERS, timeout=10)
            if r.status_code == 200:
                return r.json().get("results", [])
            if r.status_code in (403, 429):
                time.sleep(1.2 + attempt * 1.2)
        except Exception:
            time.sleep(0.5)
    return []


def extract_counts(item: dict):
    npi = str(item.get("number", "")).strip()
    enum_type = item.get("enumeration_type", "")
    addrs = [a for a in item.get("addresses", []) if a.get("address_purpose") == "LOCATION"]
    if not addrs:
        addrs = item.get("addresses", [])
    plocs = item.get("practiceLocations", [])
    num_locs = (1 if addrs else 0) + len(plocs)
    if num_locs == 0:
        num_locs = 1
    taxs = [t for t in item.get("taxonomies", []) if t.get("code")]
    num_provs = 1 if enum_type == "NPI-1" else max(1, len(taxs))
    b = item.get("basic", {})
    nname = str(b.get("organization_name") or "").strip() if enum_type == "NPI-2" else f"{b.get('first_name', '')} {b.get('last_name', '')}".strip()
    return npi, num_locs, num_provs, nname


def process_row(idx: int, row: dict, npi_details: dict, org_to_npi: dict, ws_dom_cache: dict):
    org = str(row.get("organization_name", "")).strip()
    id_val = str(row.get("identifier_value", "")).strip()
    addr = str(row.get("address", "")).strip()
    fhir_url = str(row.get("fhir_endpoint_url", "")).strip()
    state = parse_first_state(addr)

    valid_npis = extract_valid_npis(id_val)
    npi = ""
    num_locs = ""
    num_provs = ""

    # 1. Existing NPI(s) in sheet
    if valid_npis:
        npi = valid_npis[0]
        if npi in npi_details:
            rec = npi_details[npi]
            num_locs = rec.get("Number of Locations", 1)
            num_provs = rec.get("Number of Providers", 1)
        else:
            res = query_nppes({"number": npi})
            if res:
                npi, num_locs, num_provs, _ = extract_counts(res[0])
        # If multiple valid NPIs are listed for this health system, reflect at least that many if higher?
        # Keep exact NPPES count for primary NPI, or if multi-NPI org has only 1 loc on primary NPI, use max(count, len(valid_npis)) for locations/providers?
        # Actually existing repo convention (fill_nextgen_locations_providers.py) uses exact NPPES count for the primary NPI,
        # OR for multi-NPI orgs listing 2-200 facility NPIs, len(valid_npis) is a much more realistic floor!
        if len(valid_npis) > 1:
            if not num_locs or int(num_locs) < len(valid_npis):
                num_locs = len(valid_npis)
            if not num_provs or int(num_provs) < len(valid_npis):
                num_provs = len(valid_npis)
    else:
        # 2. Local org->NPI cache
        olow = org.lower()
        if olow in org_to_npi:
            npi = org_to_npi[olow]
            if npi in npi_details:
                rec = npi_details[npi]
                num_locs = rec.get("Number of Locations", 1)
                num_provs = rec.get("Number of Providers", 1)
            else:
                res = query_nppes({"number": npi})
                if res:
                    npi, num_locs, num_provs, _ = extract_counts(res[0])

        # 3. CMS NPPES org name search
        if not npi:
            q = clean_org_query(org)
            results = []
            if len(q) >= 3:
                p = {"organization_name": q + "*", "enumeration_type": "NPI-2", "limit": 10}
                if state:
                    p["state"] = state
                results = query_nppes(p)
                if not results and len(q.split()) >= 2:
                    p["organization_name"] = " ".join(q.split()[:2]) + "*"
                    results = query_nppes(p)
                if not results and state:
                    p.pop("state", None)
                    p["organization_name"] = q + "*"
                    results = query_nppes(p)
            if results:
                tnorm = norm_org(org)
                best = max(results, key=lambda it: SequenceMatcher(None, tnorm, norm_org(extract_counts(it)[3])).ratio())
                bnpi, blocs, bprovs, bname = extract_counts(best)
                sim = SequenceMatcher(None, tnorm, norm_org(bname)).ratio()
                if sim >= 0.45 or (q.lower() in bname.lower()):
                    npi, num_locs, num_provs = bnpi, blocs, bprovs

    # Domain resolution
    domain = ""
    olow = org.lower()
    if olow in ws_dom_cache:
        domain = ws_dom_cache[olow]
    if not domain:
        domain = extract_domain_from_fhir_url(fhir_url)
    if not domain:
        try:
            q_dom = clean_org_query(org) or org
            dres = valentin_scraper.find_practice_domain(q_dom, country="US", state=state)
            domain = (dres.get("Domain") or "").strip().lower()
        except Exception:
            domain = ""

    return idx, npi, domain, num_locs, num_provs


def main():
    df = pd.read_csv(INPUT_CSV, dtype=str).fillna("")
    print(f"Loaded {len(df)} rows from {INPUT_CSV}")

    npi_details, org_to_npi = load_npi_caches()
    ws_dom_cache = load_workspace_domain_cache()
    print(f"Caches: {len(npi_details)} NPI details | {len(org_to_npi)} org->NPI | {len(ws_dom_cache)} org->Domain")

    npis = [""] * len(df)
    domains = [""] * len(df)
    locs = [""] * len(df)
    provs = [""] * len(df)

    done = 0
    lock = threading.Lock()
    start = time.time()

    with ThreadPoolExecutor(max_workers=20) as executor:
        futs = {executor.submit(process_row, i, row.to_dict(), npi_details, org_to_npi, ws_dom_cache): i for i, row in df.iterrows()}
        for fut in as_completed(futs):
            idx, npi, dom, lcnt, pcnt = fut.result()
            npis[idx] = npi
            domains[idx] = dom
            locs[idx] = lcnt
            provs[idx] = pcnt
            with lock:
                done += 1
                if done % 100 == 0 or done == len(df):
                    elapsed = time.time() - start
                    print(f"[{done}/{len(df)}] elapsed={elapsed:.1f}s ({done/max(elapsed,0.1):.1f}/s)", flush=True)

    df["NPI ID"] = npis
    df["Domain"] = domains
    df["#Location"] = locs
    df["#Provider"] = provs

    df.to_csv(OUTPUT_CSV, index=False, encoding="utf-8-sig")

    print(f"\nSaved: {OUTPUT_CSV} ({len(df)} rows)")
    print(f"NPI ID found    : {sum(1 for x in npis if str(x).strip())} / {len(df)}")
    print(f"Domain found    : {sum(1 for x in domains if str(x).strip())} / {len(df)}")
    print(f"#Location found : {sum(1 for x in locs if str(x).strip())} / {len(df)}")
    print(f"#Provider found : {sum(1 for x in provs if str(x).strip())} / {len(df)}")


if __name__ == "__main__":
    main()
