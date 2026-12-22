#!/usr/bin/env python3
"""
High-Precision NPI ID Finder for TherapyPortal Practice Domains CSV.

Reads `/Users/sonusingh/Emitrr-Works-Tools/Valentin-Search/output_therapyportal_domains.csv`,
deduplicates unique `Practice Name`s, checks local NPI-IDiFInder caches
(`ecw_npi_cache.json`, `nextgen_npi_cache.json`, `npi_cache.json`), queries CMS NPPES
Registry API v2.1 for uncached practices (with name + behavioral-health specialty
scoring, plus individual clinician credential support like LCSW/LPC/LMFT/PhD/PsyD),
and outputs an enriched CSV with `NPI ID` (and supporting NPI details).
"""

import argparse
import json
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from difflib import SequenceMatcher

import pandas as pd

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
import find_nextgen_npi as base_npi  # noqa: E402

DEFAULT_INPUT = "/Users/sonusingh/Emitrr-Works-Tools/Valentin-Search/output_therapyportal_domains.csv"
DEFAULT_OUTPUT = "/Users/sonusingh/Emitrr-Works-Tools/Valentin-Search/output_therapyportal_domains_with_npi.csv"
DEFAULT_NPI_OUTPUT = os.path.join(SCRIPT_DIR, "TherapyPortal_NPI_Enriched.csv")
DEFAULT_CACHE = os.path.join(SCRIPT_DIR, "therapyportal_npi_cache.json")

SKIP_NAMES = {
    "",
    "nan",
    "none",
    "not found",
    "element not found",
}

MENTAL_HEALTH_KEYWORDS = (
    "counsel",
    "therap",
    "psych",
    "mental",
    "behavior",
    "social work",
    "marriage",
    "family",
    "clinic/center",
    "addiction",
    "substance",
)

CLINICIAN_CREDS_RE = re.compile(
    r'^([A-Za-z\-\'\.]+)\s+(?:[A-Za-z]\.?\s+)?([A-Za-z\-\'\.]+)(?:,\s*|\s+)'
    r'(?:LCSW|LPC|LMFT|LCPC|LMHC|LISW|LCMHC|LPCC|LSW|MSW|PHD|PSYD|EDD|MD|DO|NP|APRN|PMHNP|PA-C|PA|MA|MS|MEd)\b',
    re.I,
)


def sanitize_practice_name(raw_name: str) -> str:
    name = str(raw_name).strip()
    name = re.sub(r'Virtual Waiting Room Link:\s*https?://\S+', '', name, flags=re.I)
    name = re.sub(r'[^\x00-\x7F]+', ' ', name)
    name = re.sub(r'\s+', ' ', name).strip()
    return name


def normalize_for_match(s: str) -> str:
    s = re.sub(r'\b(LLC|INC|INCORPORATED|CORP|CORPORATION|PLLC|PC|P\.C\.|LTD|PA|P\.A\.|SC|S\.C\.|LLP|APC)\b\.?', '', str(s), flags=re.I)
    return re.sub(r'[^A-Z0-9]', '', s.upper())


def load_all_local_caches() -> dict:
    db = base_npi.build_local_database()
    nextgen_cache = os.path.join(SCRIPT_DIR, "nextgen_npi_cache.json")
    if os.path.exists(nextgen_cache):
        try:
            with open(nextgen_cache, "r", encoding="utf-8") as f:
                ng_data = json.load(f)
            for key, rec in ng_data.items():
                if rec.get("NPI ID") and rec.get("Match Status") in ("Matched", "Existing NPI"):
                    org = key.split("|")[0]
                    norm = re.sub(r'[^A-Z0-9]', '', org.upper())
                    if norm and norm not in db:
                        db[norm] = rec
        except Exception as exc:
            print(f"Note: nextgen cache load error: {exc}")
    return db


def score_candidate(result_item: dict, target_name: str) -> float:
    """Score NPPES candidate purely on name similarity, entity type, and mental-health specialty."""
    basic = result_item.get("basic", {})
    enum_type = result_item.get("enumeration_type", "")

    if enum_type == "NPI-2":
        cand_names = [str(basic.get("organization_name") or "").strip()]
        for other in result_item.get("other_names", []):
            oname = str(other.get("organization_name") or "").strip()
            if oname:
                cand_names.append(oname)
        type_bonus = 12.0
    else:
        first = str(basic.get("first_name") or "").strip()
        last = str(basic.get("last_name") or "").strip()
        cand_names = [f"{first} {last}".strip()]
        type_bonus = 0.0

    target_norm = normalize_for_match(target_name)
    target_clean = re.sub(r'[^a-z0-9\s]', ' ', target_name.lower()).strip()
    target_tokens = set(t for t in target_clean.split() if len(t) > 1)

    best_sim = 0.0
    for cname in cand_names:
        cnorm = normalize_for_match(cname)
        if not cnorm:
            continue
        if cnorm == target_norm:
            best_sim = max(best_sim, 100.0)
        else:
            ratio = SequenceMatcher(None, target_norm, cnorm).ratio() * 80.0
            ctokens = set(re.sub(r'[^a-z0-9\s]', ' ', cname.lower()).split())
            overlap = (len(target_tokens & ctokens) / max(len(target_tokens), 1)) * 20.0
            best_sim = max(best_sim, ratio + overlap)

    spec_bonus = 0.0
    for tax in result_item.get("taxonomies", []):
        desc = str(tax.get("desc") or "").lower()
        if any(k in desc for k in MENTAL_HEALTH_KEYWORDS):
            spec_bonus = 10.0
            break

    return best_sim + type_bonus + spec_bonus


def lookup_practice_npi(raw_name: str, local_db: dict) -> dict:
    clean_name = sanitize_practice_name(raw_name)
    if not clean_name or clean_name.lower() in SKIP_NAMES:
        rec = base_npi.extract_npi_fields(None)
        rec["Match Status"] = "Skipped"
        return rec

    # 1. Local cache check
    norm_key = re.sub(r'[^A-Z0-9]', '', clean_name.upper())
    norm_no_suffix = normalize_for_match(clean_name)
    for k in (norm_key, norm_no_suffix):
        if k and k in local_db:
            hit = dict(local_db[k])
            hit["Match Status"] = hit.get("Match Status") or "Matched (Cache)"
            return hit

    # 2. Generate clean variants & query CMS NPPES API
    variants = base_npi.clean_org_variants(clean_name)
    results = []

    # Tier 1: Exact organization name wildcard
    for v in variants:
        if len(v) < 3:
            continue
        results = base_npi.query_nppes_api({"organization_name": v + "*", "enumeration_type": "NPI-2", "limit": 10})
        if results:
            break

    # Tier 2: Exact organization name without NPI-2 restriction
    if not results:
        for v in variants:
            if len(v) < 3:
                continue
            results = base_npi.query_nppes_api({"organization_name": v + "*", "limit": 10})
            if results:
                break

    # Tier 3: First 2-3 significant words of organization name
    if not results:
        for v in variants:
            words = v.split()
            if len(words) >= 3:
                results = base_npi.query_nppes_api({"organization_name": " ".join(words[:3]) + "*", "limit": 10})
                if results:
                    break
            if len(words) >= 2:
                results = base_npi.query_nppes_api({"organization_name": " ".join(words[:2]) + "*", "limit": 10})
                if results:
                    break

    # Tier 4: Individual practitioner name (LCSW, LPC, LMFT, PhD, PsyD, MD, etc.)
    if not results:
        doc_first, doc_last = base_npi.extract_doctor_name(clean_name)
        if not (doc_first and doc_last):
            m = CLINICIAN_CREDS_RE.search(clean_name)
            if m:
                doc_first, doc_last = m.group(1).upper(), m.group(2).upper()
        if doc_first and doc_last:
            results = base_npi.query_nppes_api({"first_name": doc_first, "last_name": doc_last, "limit": 10})

    if not results:
        return base_npi.extract_npi_fields(None)

    best = max(results, key=lambda r: score_candidate(r, clean_name))
    best_score = score_candidate(best, clean_name)

    # Guard against wildly unrelated wildcard matches
    if best_score < 42.0:
        return base_npi.extract_npi_fields(None)

    return base_npi.extract_npi_fields(best, match_status="Matched")


def main():
    parser = argparse.ArgumentParser(description="Add NPI ID to TherapyPortal domains CSV by Practice Name")
    parser.add_argument("-i", "--input", default=DEFAULT_INPUT)
    parser.add_argument("-o", "--output", default=DEFAULT_OUTPUT)
    parser.add_argument("--workers", type=int, default=16)
    parser.add_argument("--limit", type=int, default=0, help="Limit unique practices for testing")
    parser.add_argument("--fresh", action="store_true", help="Ignore checkpoint cache")
    args = parser.parse_args()

    df = pd.read_csv(args.input, dtype=str).fillna("")
    if "Practice Name" not in df.columns:
        raise SystemExit(f"Missing 'Practice Name' column in {args.input}")

    unique_names = []
    seen = set()
    for val in df["Practice Name"]:
        s = str(val).strip()
        k = s.lower()
        if k not in seen:
            seen.add(k)
            unique_names.append(s)

    if args.limit > 0:
        unique_names = unique_names[: args.limit]
        allowed = {n.lower() for n in unique_names}
        df_target = df[df["Practice Name"].astype(str).str.strip().str.lower().isin(allowed)].copy()
    else:
        df_target = df.copy()

    cache = {}
    if not args.fresh and os.path.exists(DEFAULT_CACHE):
        try:
            with open(DEFAULT_CACHE, "r", encoding="utf-8") as f:
                cache = json.load(f)
            print(f"Loaded {len(cache)} cached entries from {DEFAULT_CACHE}")
        except Exception:
            cache = {}

    local_db = load_all_local_caches()
    print(f"Indexed {len(local_db)} local NPI records from workspace caches.")

    to_query = []
    for name in unique_names:
        key = name.lower()
        if key not in cache:
            to_query.append(name)

    print(f"Input rows: {len(df_target)} | Unique practices: {len(unique_names)} | To resolve: {len(to_query)}")

    lock = threading.Lock()
    done = 0
    matched = 0
    start_ts = time.time()

    if to_query:
        with ThreadPoolExecutor(max_workers=args.workers) as executor:
            futs = {executor.submit(lookup_practice_npi, n, local_db): n for n in to_query}
            for fut in as_completed(futs):
                name = futs[fut]
                key = name.lower()
                try:
                    res = fut.result()
                except Exception as exc:
                    res = base_npi.extract_npi_fields(None)
                    res["Match Status"] = f"Error: {exc}"
                with lock:
                    cache[key] = res
                    done += 1
                    if res.get("NPI ID"):
                        matched += 1
                    if done % 100 == 0 or done == len(to_query):
                        elapsed = time.time() - start_ts
                        rate = done / elapsed if elapsed > 0 else 0
                        print(f"[{done}/{len(to_query)}] Matched={matched} | {rate:.1f}/s | {elapsed:.1f}s", flush=True)
                        with open(DEFAULT_CACHE, "w", encoding="utf-8") as f:
                            json.dump(cache, f)

    npi_cols = ["NPI ID", "NPI Name", "NPI Type", "Primary Practice Address", "Phone", "Primary Specialty", "Match Status"]
    for col in npi_cols:
        df_target[col] = [cache.get(str(n).strip().lower(), {}).get(col, "") for n in df_target["Practice Name"]]

    df_target.to_csv(args.output, index=False, encoding="utf-8-sig")
    if args.limit == 0:
        df_target.to_csv(DEFAULT_NPI_OUTPUT, index=False, encoding="utf-8-sig")

    total_npi = (df_target["NPI ID"].astype(str).str.strip() != "").sum()
    print(f"\nSaved: {args.output} ({len(df_target)} rows)")
    if args.limit == 0:
        print(f"Saved copy: {DEFAULT_NPI_OUTPUT}")
    print(f"Total rows with NPI ID: {total_npi} / {len(df_target)} ({total_npi / max(len(df_target), 1) * 100:.1f}%)")


if __name__ == "__main__":
    main()
