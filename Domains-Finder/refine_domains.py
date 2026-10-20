#!/usr/bin/env python3
"""
Refine and Enhance Medical Practice Domains:
1. Fix known false positive domains (e.g. airline, news, generic city names).
2. For all remaining 'Not Found' practices, apply smart multi-entity splitting,
   sub-branch stripping, clinical abbreviations (e.g. PT), and state code mappings.
3. Validate candidate domains with DNS checks.
4. Save the finalized, fully polished enriched CSV.
"""

import os
import sys
import re
import socket
import csv
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
import requests

CSV_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "medical_practices_enriched_domains.csv")

FALSE_POSITIVE_DOMAINS = {
    "gulfair.com", "thehill.com", "metro.co.uk", "franke.com", "fresh.com",
    "control.fandom.com", "eyewiki.org", "rocketsoftware.com", "neo.com",
    "nationalcar.com", "nashville.com", "anthony.com", "innerbody.com",
    "porzo.com", "xhamster.com", "steampowered.com", "askubuntu.com", "musowls.org"
}

STATE_MAP = {
    "alabama": "al", "alaska": "ak", "arizona": "az", "arkansas": "ar", "california": "ca",
    "colorado": "co", "connecticut": "ct", "delaware": "de", "florida": "fl", "georgia": "ga",
    "hawaii": "hi", "idaho": "id", "illinois": "il", "indiana": "in", "iowa": "ia",
    "kansas": "ks", "kentucky": "ky", "louisiana": "la", "maine": "me", "maryland": "md",
    "massachusetts": "ma", "michigan": "mi", "minnesota": "mn", "mississippi": "ms",
    "missouri": "mo", "montana": "mt", "nebraska": "ne", "nevada": "nv", "new hampshire": "nh",
    "new jersey": "nj", "new mexico": "nm", "new york": "ny", "north carolina": "nc",
    "north dakota": "nd", "ohio": "oh", "oklahoma": "ok", "oregon": "or", "pennsylvania": "pa",
    "rhode island": "ri", "south carolina": "sc", "south dakota": "sd", "tennessee": "tn",
    "texas": "tx", "utah": "ut", "vermont": "vt", "virginia": "va", "washington": "wa",
    "west virginia": "wv", "wisconsin": "wi", "wyoming": "wy"
}

PARKED_IPS = {
    "0.0.0.0", "127.0.0.1", "198.54.117.211", "198.54.117.212", "198.54.117.213",
    "198.54.117.214", "198.54.117.215", "198.54.117.216", "34.102.136.180"
}

def clean_dns(domain):
    try:
        ip = socket.gethostbyname(domain)
        if ip in PARKED_IPS:
            return False
        return True
    except Exception:
        return False

def generate_smart_candidates(practice):
    candidates = []
    
    # 1. Split compound entities (by /, ;, or " AND " if followed by capitalized word)
    sub_names = re.split(r"[/;]|\s+DBA:?\s+|\s+AND\s+(?=[A-Z])", practice, flags=re.IGNORECASE)
    
    for sub in sub_names:
        sub = sub.strip()
        if not sub or len(sub) < 3:
            continue
        
        # strip branch/location after hyphen e.g. " - WEST", " - THE TACOMA PROJECT"
        base = re.split(r"\s+-\s+", sub)[0].strip()
        
        # strip legal / credential suffixes
        clean = re.sub(
            r"\b(LLC|PLLC|PC|INC|LTD|MD|CORP|CO|PA|LLP|L\.L\.C\.|P\.C\.|P\.L\.L\.C\.|M\.D\.|P\.A\.|DPM|DO|SC|PT|OT|FACS|APMC|CSP|LCSW|LPC|NP|FNP|APRN|MSN|PHD)\b",
            "",
            base,
            flags=re.IGNORECASE
        )
        clean = re.sub(r"[,\._/\\#']", " ", clean).strip()
        clean = re.sub(r"\s+", " ", clean).lower()
        
        # Base slug
        slug = re.sub(r"[^a-z0-9]", "", clean)
        if len(slug) >= 4:
            candidates.append(f"{slug}.com")
            candidates.append(f"{slug}.org")
            
        # State abbreviation replacement (e.g. "of virginia" -> "va", "of ak" -> "ak")
        for state_name, st_code in STATE_MAP.items():
            if f"of {state_name}" in clean:
                st_clean = clean.replace(f"of {state_name}", st_code)
                s_slug = re.sub(r"[^a-z0-9]", "", st_clean)
                candidates.append(f"{s_slug}.com")
                candidates.append(f"{s_slug}.org")
            elif f" {state_name}" in clean:
                st_clean = clean.replace(f" {state_name}", f" {st_code}")
                s_slug = re.sub(r"[^a-z0-9]", "", st_clean)
                candidates.append(f"{s_slug}.com")
                
        # "physical therapy" -> "pt"
        if "physical therapy" in clean:
            pt_clean = clean.replace("physical therapy", "pt")
            s_slug = re.sub(r"[^a-z0-9]", "", pt_clean)
            candidates.append(f"{s_slug}.com")
            candidates.append(f"{s_slug}.org")
            
        # drop generic trailing words (e.g. "services", "associates", "group", "center", "clinic", "management", "care")
        words = clean.split()
        if len(words) >= 3 and words[-1] in ("services", "associates", "group", "center", "clinic", "management", "care"):
            short_clean = " ".join(words[:-1])
            s_slug = re.sub(r"[^a-z0-9]", "", short_clean)
            candidates.append(f"{s_slug}.com")
            candidates.append(f"{s_slug}.org")
            if "physical therapy" in short_clean:
                s_slug2 = re.sub(r"[^a-z0-9]", "", short_clean.replace("physical therapy", "pt"))
                candidates.append(f"{s_slug2}.com")
                
    # unique preserving order
    seen = set()
    res = []
    for c in candidates:
        if c not in seen:
            seen.add(c)
            res.append(c)
    return res

def query_nppes_domain(practice):
    clean = re.sub(r"\b(LLC|PLLC|PC|INC|LTD|MD|CORP|CO|PA|LLP)\b", "", practice, flags=re.IGNORECASE)
    clean = re.sub(r"[,\._/\\#']", " ", clean).strip()
    words = clean.split()[:4]
    q = " ".join(words)
    url = f"https://npiregistry.cms.hhs.gov/api/?version=2.1&organization_name={urllib.parse.quote(q)}&limit=1"
    try:
        r = requests.get(url, headers={"User-Agent": "EmitrrDomainFinder/1.0"}, timeout=5)
        if r.status_code == 200:
            data = r.json()
            for item in data.get("results", []):
                for ep in item.get("endpoints", []):
                    ep_str = ep.get("endpoint", "")
                    if "@" in ep_str:
                        d = ep_str.split("@")[-1].strip().lower()
                        if clean_dns(d) and not any(x in d for x in ["gmail", "yahoo", "hotmail", "outlook", "aol"]):
                            return d
    except Exception:
        pass
    return None

def main():
    if not os.path.exists(CSV_PATH):
        print(f"File not found: {CSV_PATH}")
        sys.exit(1)
        
    with open(CSV_PATH, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        rows = list(reader)
        
    print(f"Loaded {len(rows)} rows from {CSV_PATH}")
    
    # 1. Clean false positives
    fixed_fp_count = 0
    for r in rows:
        dom = r.get("Domain", "").strip()
        if dom in FALSE_POSITIVE_DOMAINS:
            r["Domain"] = ""
            r["Website URL"] = ""
            r["Domain Status"] = "Not Found"
            r["Confidence"] = "None"
            r["Domain Source"] = "Cleaned FP"
            r["Company Logo"] = ""
            fixed_fp_count += 1
            
    print(f"🧹 Cleaned {fixed_fp_count} false-positive generic domains.")
    
    # 2. Process Not Found rows
    not_found_rows = [r for r in rows if not r.get("Domain")]
    print(f"🔍 Refining {len(not_found_rows)} 'Not Found' practices with smart multi-tier discovery...")
    
    recovered_count = 0
    
    def process_row(r):
        practice = r["Practice Name"]
        candidates = generate_smart_candidates(practice)
        for c in candidates:
            if clean_dns(c):
                return r, c, "Smart Clinical Slug", "High"
        # Check NPPES
        nppes_dom = query_nppes_domain(practice)
        if nppes_dom:
            return r, nppes_dom, "NPPES Registry Endpoint", "Medium"
        return r, None, None, None

    with ThreadPoolExecutor(max_workers=20) as executor:
        futures = [executor.submit(process_row, r) for r in not_found_rows]
        for f in futures:
            row, dom, src, conf = f.result()
            if dom:
                row["Domain"] = dom
                row["Website URL"] = f"https://{dom}"
                row["Domain Status"] = "Found"
                row["Confidence"] = conf
                row["Domain Source"] = src
                row["Company Logo"] = f"https://logo.clearbit.com/{dom}"
                recovered_count += 1
                p_str = (row["Practice Name"][:38] + "..") if len(row["Practice Name"]) > 40 else row["Practice Name"].ljust(40)
                print(f"  ✨ Recovered: {p_str} -> {dom}")
                
    # Save updated file
    fieldnames = [
        "Practice Name", "Cleaned Name", "Domain", "Website URL",
        "Domain Status", "Confidence", "Domain Source", "Company Logo"
    ]
    with open(CSV_PATH, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
        
    found_total = sum(1 for r in rows if r.get("Domain"))
    print("\n" + "=" * 60)
    print("🎯 REFINEMENT COMPLETE!")
    print("=" * 60)
    print(f"✨ Additional Domains Recovered: {recovered_count}")
    print(f"📊 Total Practices:             {len(rows)}")
    print(f"✅ Final Domains Found:         {found_total} ({found_total * 100 // len(rows)}%)")
    print(f"❌ Not Found:                   {len(rows) - found_total}")
    print(f"💾 Saved to:                    {CSV_PATH}")
    print("=" * 60)

if __name__ == "__main__":
    main()
