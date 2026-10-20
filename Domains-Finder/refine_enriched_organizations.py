#!/usr/bin/env python3
"""
Refine and Enhance Organization Domains Enriched CSV:
- Takes the 437 remaining 'Not Found' organizations.
- Applies Solo Doctor name patterns (dr{last}, {first}{last}md, {last}md, dr{first}{last}).
- Applies state abbreviation prefixes (Arizona -> az, Florida -> fl, etc.).
- Applies clinical specialty contractions.
- Verifies DNS and filters out parked/loopback/generic IPs.
- Updates organization_domains_enriched.csv cleanly.
"""

import os
import sys
import re
import csv
import socket

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CSV_FILE = os.path.join(BASE_DIR, "organization_domains_enriched.csv")

PARKED_IPS = {
    "0.0.0.0", "127.0.0.1", "198.54.117.211", "198.54.117.212", "198.54.117.213",
    "198.54.117.214", "198.54.117.215", "198.54.117.216", "34.102.136.180",
    "35.209.116.143", "35.208.7.206", "13.248.169.48", "76.223.54.130",
    "64.190.63.111", "64.190.63.222", "199.59.243.225", "184.168.131.241",
    "208.91.197.27", "208.91.197.132", "54.217.222.93"
}

GENERIC_DOMAINS = {
    "success.com", "medspa.fr", "adobe.com", "att.com", "google.com",
    "microsoft.com", "apple.com", "amazon.com", "agriculture.com",
    "successacademies.org", "health.com", "foot.com", "care.com",
    "thehill.com", "metro.co.uk", "gulfair.com", "rocketsoftware.com",
    "nationalcar.com", "innerbody.com", "fresh.com", "franke.com",
    "porzo.com", "xhamster.com", "steampowered.com", "askubuntu.com",
    "musowls.org", "throat.com", "earnose.com", "associates.com",
    "rehabilitation.com", "hypertension.com", "counseling.com", "orthotics.com",
    "comprehensive.com", "neo.com", "nashville.com", "anthony.com",
    "jointspecialists.com", "rehab.com", "surgery.com", "medicine.com",
    "clinic.com", "center.com", "group.com", "hospital.com", "medical.com",
    "therapy.com", "wellness.com", "doctor.com", "specialists.com",
    "first.com", "last.com", "drmd.com", "dr.com", "drahmad.com", "drreddy.com"
}

STATE_MAP = {
    "arizona": "az", "florida": "fl", "texas": "tx", "california": "ca",
    "georgia": "ga", "north carolina": "nc", "south carolina": "sc",
    "new york": "ny", "new jersey": "nj", "virginia": "va", "ohio": "oh",
    "colorado": "co", "illinois": "il", "michigan": "mi", "washington": "wa"
}

def clean_dns(domain):
    if not domain or domain in GENERIC_DOMAINS:
        return False
    try:
        ip = socket.gethostbyname(domain)
        if ip in PARKED_IPS:
            return False
        return True
    except Exception:
        return False

def generate_secondary_candidates(raw):
    cands = []
    
    # Check doctor name
    clean = re.sub(r"\b(LLC|PLLC|PC|INC|LTD|CORP|CO|PA|LLP)\b", "", raw, flags=re.I).strip()
    is_doctor = bool(re.search(r"\b(MD|DO|DPM|OD|DC|DDS|DMD|DR)\b", clean, flags=re.I))
    
    clean_no_cred = re.sub(r"\b(MD|DO|DPM|OD|DC|DDS|DMD|DR)\b", "", clean, flags=re.I).strip()
    clean_no_cred = re.sub(r"[,\._/\\#\']", " ", clean_no_cred)
    clean_no_cred = re.sub(r"\s+", " ", clean_no_cred).strip()
    
    words = clean_no_cred.split()
    
    # 1. Doctor variations
    if is_doctor and len(words) in (2, 3):
        first = words[0].lower()
        last = words[-1].lower()
        if len(last) >= 4 and last not in ("care", "health", "group", "center", "clinic"):
            cands.append(f"dr{last}.com")
            cands.append(f"{first}{last}md.com")
            cands.append(f"dr{first}{last}.com")
            cands.append(f"{last}md.com")
            cands.append(f"{first}{last}.com")
            cands.append(f"{first}{last}do.com")
            
    # 2. State replacements in name
    lower_name = clean_no_cred.lower()
    for s_name, s_code in STATE_MAP.items():
        if s_name in lower_name:
            rep = lower_name.replace(s_name, s_code)
            s_slug = re.sub(r"[^a-z0-9]", "", rep)
            if len(s_slug) >= 4:
                cands.append(f"{s_slug}.com")
                cands.append(f"{s_slug}.org")

    # 3. Specific clinical contractions
    if "pediatrics" in lower_name:
        peds = lower_name.replace("pediatrics", "peds")
        cands.append(f"{re.sub(r'[^a-z0-9]', '', peds)}.com")

    if "psychiatric" in lower_name:
        psych = lower_name.replace("psychiatric", "psych")
        cands.append(f"{re.sub(r'[^a-z0-9]', '', psych)}.com")

    if "psychiatry" in lower_name:
        psych = lower_name.replace("psychiatry", "psych")
        cands.append(f"{re.sub(r'[^a-z0-9]', '', psych)}.com")

    if "orthopaedics" in lower_name or "orthopedics" in lower_name:
        ortho = lower_name.replace("orthopaedics", "ortho").replace("orthopedics", "ortho")
        cands.append(f"{re.sub(r'[^a-z0-9]', '', ortho)}.com")

    # 4. Multi-entity comma separated names (e.g. "ALCHERMES, KOTKIN, OSTROFF")
    parts = re.split(r"[,/]", raw)
    if len(parts) >= 2:
        part_slugs = [re.sub(r"[^a-z0-9]", "", p.lower()) for p in parts if len(p.strip()) >= 3]
        if len(part_slugs) >= 2:
            combined = "".join(part_slugs[:3])
            cands.append(f"{combined}.com")
            cands.append(f"{part_slugs[0]}.com")

    # Filter out duplicates and generics
    res = []
    seen = set()
    for c in cands:
        if c not in seen and c not in GENERIC_DOMAINS:
            seen.add(c)
            res.append(c)
    return res

def main():
    if not os.path.exists(CSV_FILE):
        print(f"File not found: {CSV_FILE}")
        sys.exit(1)

    with open(CSV_FILE, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        rows = list(reader)

    print(f"Loaded {len(rows)} rows from {CSV_FILE}")
    recovered = 0

    for r in rows:
        if not r.get("Domain"):
            org = r["Organization Name"]
            cands = generate_secondary_candidates(org)
            for c in cands:
                if clean_dns(c):
                    r["Domain"] = c
                    r["Website URL"] = f"https://{c}"
                    r["Domain Status"] = "Found"
                    r["Confidence"] = "High"
                    r["Domain Source"] = "Doctor & Specialty Pattern Match"
                    r["Company Logo"] = f"https://logo.clearbit.com/{c}"
                    recovered += 1
                    break

    fieldnames = [
        "Organization Name", "Cleaned Name", "Domain", "Website URL",
        "Domain Status", "Confidence", "Domain Source", "Company Logo"
    ]
    with open(CSV_FILE, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    found_total = sum(1 for r in rows if r.get("Domain"))
    print("\n" + "=" * 60)
    print("🎯 REFINEMENT COMPLETE!")
    print("=" * 60)
    print(f"✨ Additional Domains Recovered: {recovered}")
    print(f"📊 Total Organizations:         {len(rows)}")
    print(f"✅ Final Domains Found:         {found_total} ({found_total * 100 / len(rows):.1f}%)")
    print(f"❌ Not Found:                   {len(rows) - found_total}")
    print(f"💾 Updated CSV:                 {CSV_FILE}")
    print("=" * 60)

if __name__ == "__main__":
    main()
