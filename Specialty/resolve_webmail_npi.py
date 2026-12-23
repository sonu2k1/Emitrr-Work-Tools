#!/usr/bin/env python3
"""
Resolve webmail contact names against CMS NPPES API and cache results.
"""
import os
import json
import re
import time
import requests
from concurrent.futures import ThreadPoolExecutor, as_completed
import pandas as pd

BASE_DIR = "/Users/sonusingh/Emitrr-Works-Tools/Specialty"
INPUT_CSV = os.path.join(BASE_DIR, "Internal_Master_Data_Sheet_-_All_customers_(july).csv")
WEBMAIL_CACHE_FILE = os.path.join(BASE_DIR, "webmail_npi_cache.json")

WEBMAIL = {
    'gmail.com', 'yahoo.com', 'hotmail.com', 'outlook.com', 'aol.com',
    'icloud.com', 'msn.com', 'comcast.net', 'sbcglobal.net', 'att.net',
    'verizon.net', 'live.com', 'me.com', 'mac.com', 'ymail.com', 'protonmail.com'
}

def clean_name(name):
    if not isinstance(name, str):
        return '', ''
    n = re.sub(r'[\,\/].*$', '', name).strip()
    n = re.sub(r'\b(Dr|Doctor|Mr|Mrs|Ms|MD|DO|NP|PA|DDS|DMD|DPM|DC|PT|OT|RN|APRN|FNP|LCSW|LMFT)\b\.?', '', n, flags=re.I).strip()
    parts = [p for p in n.split() if p.isalpha()]
    if len(parts) >= 2:
        return parts[0], parts[-1]
    return '', ''

def map_taxonomy(tax_desc):
    if not tax_desc:
        return "General Healthcare / Unspecified"
    t = tax_desc.lower()
    if any(k in t for k in ['dentist', 'dental', 'orthodont', 'oral surgery', 'periodont']):
        return "Dental & Oral Surgery"
    if any(k in t for k in ['ophthalmology', 'optometry', 'eye']):
        return "Ophthalmology & Eye Care"
    if any(k in t for k in ['chiropractic', 'chiropractor']):
        return "Chiropractic & Wellness"
    if any(k in t for k in ['podiatrist', 'podiatry', 'foot']):
        return "Podiatry (Foot & Ankle)"
    if any(k in t for k in ['physical therapist', 'physical therapy', 'physiotherapy', 'occupational therapy', 'athletic trainer']):
        return "Physical Therapy & Rehabilitation"
    if any(k in t for k in ['psychiatr', 'psycholog', 'behavioral', 'mental health', 'social worker', 'counselor', 'addiction']):
        return "Mental & Behavioral Health"
    if any(k in t for k in ['dermatology', 'dermatologist', 'skin']):
        return "Dermatology & Skin Health"
    if any(k in t for k in ['orthopedic', 'sports medicine']):
        return "Orthopedics & Sports Medicine"
    if any(k in t for k in ['cardiology', 'cardiovascular']):
        return "Cardiology & Heart Care"
    if any(k in t for k in ['obstetrics', 'gynecology', 'ob/gyn', 'midwife', 'women']):
        return "Obstetrics & Gynecology (OB/GYN)"
    if any(k in t for k in ['pediatric', 'pediatrics', 'child']):
        return "Pediatrics & Adolescent Medicine"
    if any(k in t for k in ['nephrology', 'renal', 'dialysis']):
        return "Nephrology & Kidney Care"
    if any(k in t for k in ['gastroenterology', 'hepatology']):
        return "Gastroenterology & Digestive Health"
    if any(k in t for k in ['neurology', 'neurosurgery']):
        return "Neurology & Neurosurgery"
    if any(k in t for k in ['otolaryngology', 'audiolog', 'hearing', 'ear']):
        return "Ear, Nose & Throat (ENT / Otolaryngology)"
    if any(k in t for k in ['urology']):
        return "Urology & Men's Health"
    if any(k in t for k in ['oncology', 'hematology', 'cancer']):
        return "Oncology & Hematology (Cancer Care)"
    if any(k in t for k in ['pain medicine', 'pain management']):
        return "Pain Management & Spine Care"
    if any(k in t for k in ['urgent care', 'emergency medicine']):
        return "Urgent Care & Walk-In Clinic"
    if any(k in t for k in ['allergy', 'immunology']):
        return "Allergy & Immunology"
    if any(k in t for k in ['pulmonary', 'pulmonology', 'sleep medicine']):
        return "Pulmonology & Sleep Medicine"
    if any(k in t for k in ['rheumatology']):
        return "Rheumatology"
    if any(k in t for k in ['surgery', 'surgeon', 'surgical']):
        return "Surgery (General & Vascular)"
    if any(k in t for k in ['family medicine', 'family practice', 'internal medicine', 'general practice', 'nurse practitioner', 'physician assistant', 'primary care']):
        return "Primary Care & Family Medicine"
    return "Primary Care & Family Medicine"

def lookup_nppes(name):
    f, l = clean_name(name)
    if not f or not l:
        return name, None
    url = f"https://npiregistry.cms.hhs.gov/api/?version=2.1&first_name={f}&last_name={l}"
    for _ in range(2):
        try:
            r = requests.get(url, timeout=3.5)
            if r.status_code == 200:
                d = r.json()
                if d.get('results'):
                    res = d['results'][0]
                    cred = res.get('basic', {}).get('credential', '')
                    tax = [t.get('desc') for t in res.get('taxonomies', []) if t.get('primary')]
                    tax_desc = tax[0] if tax else (res.get('taxonomies', [{}])[0].get('desc', ''))
                    return name, {
                        'found': True,
                        'credential': cred,
                        'raw_taxonomy': tax_desc,
                        'specialty': map_taxonomy(tax_desc)
                    }
            time.sleep(0.1)
        except Exception:
            time.sleep(0.2)
    return name, None

def main():
    df = pd.read_csv(INPUT_CSV)
    df['Domain'] = df['Email'].astype(str).str.extract(r'@([a-zA-Z0-9.-]+)')[0].str.lower().fillna('')
    webmail_rows = df[df['Domain'].isin(WEBMAIL)]

    with open(WEBMAIL_CACHE_FILE, "r", encoding="utf-8") as f:
        cache = json.load(f)

    names = []
    for n in webmail_rows['Name'].dropna().unique():
        f, l = clean_name(n)
        if f and l and n.lower() not in cache:
            names.append(n)

    print(f"Total names to lookup: {len(names)}")
    if not names:
        return

    t0 = time.time()
    count = 0
    matches = 0

    with ThreadPoolExecutor(max_workers=6) as executor:
        futures = {executor.submit(lookup_nppes, n): n for n in names}
        for future in as_completed(futures):
            orig_name, res = future.result()
            count += 1
            if res and res.get('found'):
                cache[orig_name.lower()] = res
                matches += 1
            if count % 100 == 0 or count == len(names):
                print(f"Looked up {count}/{len(names)} ({matches} matches) in {time.time()-t0:.1f}s")
                with open(WEBMAIL_CACHE_FILE, "w", encoding="utf-8") as f:
                    json.dump(cache, f, indent=2)

    with open(WEBMAIL_CACHE_FILE, "w", encoding="utf-8") as f:
        json.dump(cache, f, indent=2)

    print(f"Completed! Total matches added: {matches} / {len(names)} in {time.time()-t0:.1f}s")

if __name__ == "__main__":
    main()

