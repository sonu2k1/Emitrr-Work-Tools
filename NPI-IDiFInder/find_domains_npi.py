#!/usr/bin/env python3
"""
High-Precision Domain -> NPI ID Finder using NPI-IDiFInder.

Reads `input_domains_npi.csv` (column: Domain), filters out obvious SEO-spam /
foreign-TLD / directory noise, extracts the practice/organization/doctor name
from:
  1. Workspace domain caches (Valentin-Search/output_*.csv)
  2. Live website HTML (<title>, og:site_name, JSON-LD name, <h1>)
  3. Domain slug / doctor-name heuristics (e.g., joshuafrankmd.com, drpanse.health,
     hunterdonurology.com)
and resolves the official NPI ID via local NPI caches (81k+ records) and CMS
NPPES Registry API v2.1.
"""

import argparse
import glob
import html
import json
import os
import re
import sys
import threading
import time
import warnings
from concurrent.futures import ThreadPoolExecutor, as_completed
from difflib import SequenceMatcher

import pandas as pd
import requests
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
warnings.filterwarnings("ignore")

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
import find_nextgen_npi as base_npi  # noqa: E402

DEFAULT_INPUT = os.path.join(SCRIPT_DIR, "input_domains_npi.csv")
DEFAULT_OUTPUT = os.path.join(SCRIPT_DIR, "Domains_NPI_Enriched.csv")
DEFAULT_CACHE = os.path.join(SCRIPT_DIR, "domains_npi_cache.json")

HTTP_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

US_TLDS = {"com", "org", "net", "edu", "gov", "us", "health", "biz", "co", "io", "ai", "online", "site", "today", "cards", "pro"}

SPAM_SUBSTRINGS = (
    "seoexpress", "backlink", "link-baron", "outrank-hq", "rankforge", "rank-forge",
    "directoy", "directory", "guestpost", "guest-post", "niche-edit", "seoboast",
    "seorank", "highseo", "rankinghigh", "rankingseo", "linkrank", "linkcrate",
    "linktrove", "linkforge", "linkbundle", "linkpicks", "linkbox", "linksnatcher",
    "linkscrawl", "airduct-", "aircon-", "mold-cleaning", "floor-repair",
    "flooring-install", "gutter-repair", "auto-repair", "car-freight", "washer-repair",
    "fridge-repair", "window-repair", "clinical-psych-degree", "clinical-psych-",
    "data-analysis-degree", "data-analysis-", "bsn-degree-", "engineering-degree-",
    "ageddomains", "expired-domains", "uupk888", "uik888", "autk888", "yuuk888",
    "yuk888", "uerfyi", "escorts", "xxx", "porn", "slot", "bet125", "718bet",
    "aptoide.com", "apple.com", "yellowpages.com", "doximity.com", "jotform.com",
    "threebestrated.com", "scamadviser.com", "scam-detector.com", "peekyou.com",
    "host.io", "bing.com", "github.io", "cloudfront.net", "sitelike.org",
    "subdomainfinder", "siteprice.org", "isdownorblocked", "xsitestatus", "tsitestatus",
)

GENERIC_TITLE_PATTERNS = re.compile(
    r"^(home|welcome|index|login|log in|sign in|patient portal|403|404|error|"
    r"just a moment|access denied|attention required|domain|parked|untitled|"
    r"redirecting|you are being redirected|loading|cloudflare|page not found|"
    r"please wait|enable javascript|verify you are human)\b",
    re.I,
)

COMMON_MED_WORDS = sorted([
    "associates", "assoc", "clinic", "clinics", "center", "centers", "medical", "med",
    "health", "healthcare", "hospital", "hospitals", "system", "group", "practice",
    "partners", "physicians", "doctors", "docs", "care", "primary", "family", "internal",
    "pediatric", "pediatrics", "peds", "cardiology", "heart", "vascular", "pulmonary",
    "urology", "urogyn", "obgyn", "womens", "women", "eye", "eyes", "eyecare", "retina",
    "retinal", "glaucoma", "cataract", "dermatology", "derm", "skin", "orthopedics",
    "orthopaedics", "ortho", "spine", "brain", "neuro", "pain", "relief", "arthritis",
    "rheumatology", "allergy", "sleep", "voice", "ent", "surgical", "specialists",
    "surgery", "surgeons", "urgent", "diagnostics", "pathology", "infusion", "hospice",
    "behavioral", "mental", "therapy", "counseling", "foot", "dentist", "dental",
    "regional", "community", "memorial", "saint", "st", "south", "north", "east", "west",
    "central", "coastal", "pacific", "atlantic", "valley", "desert", "ridge", "ocean",
    "bay", "metro", "total", "complete", "advanced", "integrative", "legacy", "prime",
    "elite", "hunterdon", "charlotte", "denver", "texas", "virginia", "michigan",
    "oklahoma", "georgia", "kentucky", "maryland", "colorado", "california", "oregon",
    "bakersfield", "towson", "philly", "salem", "fayette", "fayetteville", "middletown",
    "roswell", "somerset", "cleveland", "villages", "oakland", "sandhills", "asheville",
    "nyack", "woodlands", "foothill", "piedmont", "athens", "durant", "altoona", "troy",
    "waco", "birmingham", "sanjoaquin", "stcloud", "calvert", "kinston", "exeter",
    "atlantis", "falcon", "isabella", "garfield", "centrastate", "archbold", "munson",
    "optum", "privia", "pediatrix", "baptist", "stmarys", "stvincents",
], key=len, reverse=True)


def is_candidate_domain(domain: str) -> bool:
    d = domain.strip().lower()
    if not d or "." not in d:
        return False
    # IP address check
    if re.match(r"^\d+\.\d+\.\d+\.\d+$", d):
        return False
    parts = d.split(".")
    tld = parts[-1]
    if tld not in US_TLDS:
        return False
    if any(sub in d for sub in SPAM_SUBSTRINGS):
        return False
    # Random long gibberish labels (e.g., 20+ char random strings)
    if any(len(lbl) >= 24 and not "-" in lbl for lbl in parts[:-1]):
        return False
    if len(parts) >= 3 and any(re.match(r"^[a-z0-9]{10}$", p) for p in parts[:-1]):
        return False
    return True


def load_workspace_domain_map() -> dict:
    """Load Domain -> Practice Name from Valentin-Search/output_*.csv."""
    mapping = {}
    for path in glob.glob("/Users/sonusingh/Emitrr-Works-Tools/Valentin-Search/output_*.csv"):
        try:
            df = pd.read_csv(path, dtype=str).fillna("")
        except Exception:
            continue
        if "Domain" not in df.columns or "Practice Name" not in df.columns:
            continue
        for _, row in df.iterrows():
            d = str(row["Domain"]).strip().lower()
            pn = str(row["Practice Name"]).strip()
            if d and pn and d not in mapping:
                mapping[d] = pn
    return mapping


def load_all_local_npi_caches() -> dict:
    db = base_npi.build_local_database()
    ng_cache = os.path.join(SCRIPT_DIR, "nextgen_npi_cache.json")
    if os.path.exists(ng_cache):
        try:
            with open(ng_cache, "r", encoding="utf-8") as f:
                data = json.load(f)
            for key, rec in data.items():
                if rec.get("NPI ID") and rec.get("Match Status") in ("Matched", "Existing NPI"):
                    org = key.split("|")[0]
                    norm = re.sub(r"[^A-Z0-9]", "", org.upper())
                    if norm and norm not in db:
                        db[norm] = rec
        except Exception:
            pass
    return db


def clean_title_to_org(title: str) -> str:
    t = html.unescape(str(title)).strip()
    t = re.sub(r"\s+", " ", t)
    if not t or GENERIC_TITLE_PATTERNS.match(t):
        return ""
    # Split on common separators and pick the most org-like segment
    parts = re.split(r"\s*[\|\-\u2013\u2014:\u00bb]+\s*", t)
    cleaned_parts = []
    for p in parts:
        p = p.strip()
        if not p or GENERIC_TITLE_PATTERNS.match(p):
            continue
        if len(p) <= 2 or len(p) > 90:
            continue
        cleaned_parts.append(p)
    if not cleaned_parts:
        return ""
    # Usually either first or last segment is the brand/practice name; prefer shorter non-generic
    return cleaned_parts[0]


def fetch_website_info(domain: str) -> dict:
    """Fetches website metadata (org name, state, title) quickly."""
    urls = [f"https://{domain}", f"https://www.{domain}"]
    if "." in domain and domain.count(".") >= 2:
        urls = [f"https://{domain}"]
    for url in urls:
        try:
            r = requests.get(url, headers=HTTP_HEADERS, timeout=4, verify=False, allow_redirects=True)
            if r.status_code >= 400 or not r.text:
                continue
            body = r.text[:120000]

            # 1. JSON-LD name
            for m in re.finditer(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', body, re.I | re.S):
                try:
                    data = json.loads(m.group(1).strip())
                    items = data if isinstance(data, list) else [data]
                    for item in items:
                        if isinstance(item, dict) and isinstance(item.get("name"), str) and str(item.get("@type", "")).lower() not in ("website", "webpage", "breadcrumb"):
                            org = clean_title_to_org(item["name"])
                            if org:
                                return {"org_name": org, "source": "Website JSON-LD"}
                except Exception:
                    pass

            # 2. og:site_name
            m_og = re.search(r'<meta[^>]+property=["\']og:site_name["\'][^>]+content=["\']([^"\']+)["\']', body, re.I)
            if not m_og:
                m_og = re.search(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:site_name["\']', body, re.I)
            if m_og:
                org = clean_title_to_org(m_og.group(1))
                if org:
                    return {"org_name": org, "source": "Website og:site_name"}

            # 3. <title>
            m_title = re.search(r"<title[^>]*>(.*?)</title>", body, re.I | re.S)
            if m_title:
                org = clean_title_to_org(m_title.group(1))
                if org:
                    return {"org_name": org, "source": "Website Title"}

            # 4. <h1>
            m_h1 = re.search(r"<h1[^>]*>(.*?)</h1>", body, re.I | re.S)
            if m_h1:
                h1_txt = re.sub(r"<[^>]+>", " ", m_h1.group(1))
                org = clean_title_to_org(h1_txt)
                if org:
                    return {"org_name": org, "source": "Website H1"}
        except Exception:
            continue
    return {"org_name": "", "source": ""}


def parse_domain_heuristics(domain: str) -> dict:
    """Extract doctor name or segmented practice name from domain slug."""
    d = domain.lower().strip()
    parts = d.split(".")
    # Use main label (ignore www, portal, careers, rxrefill, etc.)
    sld = parts[-2] if len(parts) >= 2 else parts[0]
    tld = parts[-1]

    # Case 1: dr<lastname>.health (e.g. drpanse.health -> Dr Panse)
    m_dr = re.match(r"^dr([a-z]{3,})$", sld)
    if m_dr and tld == "health":
        return {"doc_last": m_dr.group(1).upper(), "org_guess": f"Dr {m_dr.group(1).title()}"}

    # Case 2: <first><last>md.com / dpm.com (e.g. joshuafrankmd.com)
    m_md = re.match(r"^([a-z]{3,18}?)(md|do|dpm|dds)$", sld)
    if m_md:
        stem = m_md.group(1)
        return {"org_guess": stem.title(), "md_stem": stem}

    # Case 3: Hyphenated or concatenated medical words
    slug = sld.replace("-", " ")
    if " " not in slug:
        # Greedy segmentation with COMMON_MED_WORDS
        tokens = []
        rem = slug
        while rem:
            matched_word = None
            for w in COMMON_MED_WORDS:
                if rem.startswith(w) and len(w) >= 3:
                    matched_word = w
                    break
            if matched_word:
                tokens.append(matched_word)
                rem = rem[len(matched_word):]
            else:
                # Advance until next known word starts
                idx = 1
                while idx < len(rem):
                    if any(rem[idx:].startswith(w) and len(w) >= 4 for w in COMMON_MED_WORDS):
                        break
                    idx += 1
                tokens.append(rem[:idx])
                rem = rem[idx:]
        slug = " ".join(tokens)

    slug = re.sub(r"\s+", " ", slug).strip().title()
    return {"org_guess": slug}


def normalize_name(s: str) -> str:
    s = re.sub(r"\b(LLC|INC|INCORPORATED|CORP|CORPORATION|PLLC|PC|P\.C\.|LTD|PA|P\.A\.|SC|S\.C\.|LLP|APC|THE|OF|AND)\b\.?", "", str(s), flags=re.I)
    return re.sub(r"[^A-Z0-9]", "", s.upper())


def score_npi_candidate(item: dict, target_name: str, domain_slug: str = "") -> float:
    basic = item.get("basic", {})
    enum_type = item.get("enumeration_type", "")
    if enum_type == "NPI-2":
        cands = [str(basic.get("organization_name") or "").strip()]
        for o in item.get("other_names", []):
            if o.get("organization_name"):
                cands.append(str(o["organization_name"]).strip())
        type_bonus = 10.0
    else:
        first = str(basic.get("first_name") or "").strip()
        last = str(basic.get("last_name") or "").strip()
        cands = [f"{first} {last}".strip()]
        type_bonus = 0.0

    tnorm = normalize_name(target_name)
    dnorm = normalize_name(domain_slug)
    ttokens = set(re.sub(r"[^a-z0-9\s]", " ", target_name.lower()).split())

    best = 0.0
    for c in cands:
        cnorm = normalize_name(c)
        if not cnorm:
            continue
        if cnorm == tnorm or (dnorm and cnorm == dnorm):
            best = max(best, 100.0)
        else:
            sim_t = SequenceMatcher(None, tnorm, cnorm).ratio() * 80.0 if tnorm else 0.0
            sim_d = SequenceMatcher(None, dnorm, cnorm).ratio() * 75.0 if dnorm else 0.0
            ctokens = set(re.sub(r"[^a-z0-9\s]", " ", c.lower()).split())
            overlap = (len(ttokens & ctokens) / max(len(ttokens), 1)) * 20.0 if ttokens else 0.0
            best = max(best, max(sim_t, sim_d) + overlap)

    return best + type_bonus


def resolve_domain_npi(domain: str, ws_domain_map: dict, local_db: dict) -> dict:
    d = domain.strip().lower()
    if not is_candidate_domain(d):
        rec = base_npi.extract_npi_fields(None)
        rec["Extracted Practice Name"] = ""
        rec["Lookup Source"] = "Skipped (Non-US/Spam/Directory)"
        rec["Match Status"] = "Skipped"
        return rec

    extracted_name = ""
    lookup_source = ""

    # 1. Workspace Domain -> Practice Name cache
    if d in ws_domain_map:
        extracted_name = ws_domain_map[d]
        lookup_source = "Workspace Domain Cache"

    # 2. Live Website Metadata
    if not extracted_name:
        web_info = fetch_website_info(d)
        if web_info["org_name"]:
            extracted_name = web_info["org_name"]
            lookup_source = web_info["source"]

    # 3. Domain Slug Heuristics
    heur = parse_domain_heuristics(d)
    if not extracted_name:
        extracted_name = heur.get("org_guess", "")
        lookup_source = "Domain Heuristic"

    # Check local NPI cache first
    for cand_str in (extracted_name, heur.get("org_guess", "")):
        if not cand_str:
            continue
        k1 = re.sub(r"[^A-Z0-9]", "", cand_str.upper())
        k2 = normalize_name(cand_str)
        for k in (k1, k2):
            if k and k in local_db:
                rec = dict(local_db[k])
                rec["Extracted Practice Name"] = extracted_name
                rec["Lookup Source"] = f"{lookup_source} + Local Cache"
                rec["Match Status"] = "Matched"
                return rec

    # Query CMS NPPES API
    results = []
    search_names = []
    if extracted_name:
        search_names.append(extracted_name)
    if heur.get("org_guess") and heur["org_guess"] not in search_names:
        search_names.append(heur["org_guess"])

    # Doctor-specific query if dr<last>.health
    if heur.get("doc_last"):
        results = base_npi.query_nppes_api({"last_name": heur["doc_last"], "limit": 10})

    # Organization queries
    if not results:
        for sname in search_names:
            variants = base_npi.clean_org_variants(sname)
            for v in variants:
                if len(v) < 3:
                    continue
                results = base_npi.query_nppes_api({"organization_name": v + "*", "enumeration_type": "NPI-2", "limit": 10})
                if results:
                    break
            if results:
                break
            for v in variants:
                words = v.split()
                if len(words) >= 2:
                    results = base_npi.query_nppes_api({"organization_name": " ".join(words[:2]) + "*", "enumeration_type": "NPI-2", "limit": 10})
                    if results:
                        break
            if results:
                break

    # Individual doctor fallback from extracted_name
    if not results and extracted_name:
        dfirst, dlast = base_npi.extract_doctor_name(extracted_name)
        if dfirst and dlast:
            results = base_npi.query_nppes_api({"first_name": dfirst, "last_name": dlast, "limit": 10})

    if not results:
        rec = base_npi.extract_npi_fields(None)
        rec["Extracted Practice Name"] = extracted_name
        rec["Lookup Source"] = lookup_source or "N/A"
        return rec

    slug_guess = heur.get("org_guess", "")
    best = max(results, key=lambda r: score_npi_candidate(r, extracted_name, slug_guess))
    best_score = score_npi_candidate(best, extracted_name, slug_guess)

    # Require strong confidence so we don't attach unrelated wildcard matches
    min_score = 62.0 if not heur.get("doc_last") else 40.0
    if best_score < min_score:
        rec = base_npi.extract_npi_fields(None)
        rec["Extracted Practice Name"] = extracted_name
        rec["Lookup Source"] = lookup_source
        return rec

    rec = base_npi.extract_npi_fields(best, match_status="Matched")
    rec["Extracted Practice Name"] = extracted_name
    rec["Lookup Source"] = lookup_source
    return rec


def main():
    parser = argparse.ArgumentParser(description="Find NPI IDs for a list of domains")
    parser.add_argument("-i", "--input", default=DEFAULT_INPUT)
    parser.add_argument("-o", "--output", default=DEFAULT_OUTPUT)
    parser.add_argument("--workers", type=int, default=20)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--fresh", action="store_true")
    args = parser.parse_args()

    df = pd.read_csv(args.input, dtype=str).fillna("")
    if "Domain" not in df.columns:
        raise SystemExit(f"Missing 'Domain' column in {args.input}")

    unique_domains = []
    seen = set()
    for val in df["Domain"]:
        d = str(val).strip().lower()
        if d and d not in seen:
            seen.add(d)
            unique_domains.append(d)

    if args.limit > 0:
        unique_domains = unique_domains[: args.limit]
        df_target = df[df["Domain"].astype(str).str.strip().str.lower().isin(set(unique_domains))].copy()
    else:
        df_target = df.copy()

    cache = {}
    if not args.fresh and os.path.exists(DEFAULT_CACHE):
        try:
            with open(DEFAULT_CACHE, "r", encoding="utf-8") as f:
                cache = json.load(f)
            print(f"Loaded {len(cache)} cached domains.")
        except Exception:
            cache = {}

    ws_domain_map = load_workspace_domain_map()
    local_db = load_all_local_npi_caches()
    print(f"Workspace domain mappings: {len(ws_domain_map)} | Local NPI records: {len(local_db)}")

    to_resolve = [d for d in unique_domains if d not in cache]
    cand_count = sum(1 for d in to_resolve if is_candidate_domain(d))
    print(f"Input rows: {len(df_target)} | Unique domains: {len(unique_domains)} | Candidate domains: {cand_count} | Spam/Foreign skipped: {len(to_resolve) - cand_count}")

    lock = threading.Lock()
    done = 0
    matched = 0
    start_ts = time.time()

    if to_resolve:
        with ThreadPoolExecutor(max_workers=args.workers) as executor:
            futs = {executor.submit(resolve_domain_npi, d, ws_domain_map, local_db): d for d in to_resolve}
            for fut in as_completed(futs):
                d = futs[fut]
                try:
                    res = fut.result()
                except Exception as exc:
                    res = base_npi.extract_npi_fields(None)
                    res["Extracted Practice Name"] = ""
                    res["Lookup Source"] = f"Error: {exc}"
                with lock:
                    cache[d] = res
                    done += 1
                    if res.get("NPI ID"):
                        matched += 1
                    if done % 100 == 0 or done == len(to_resolve):
                        elapsed = time.time() - start_ts
                        rate = done / elapsed if elapsed > 0 else 0
                        print(f"[{done}/{len(to_resolve)}] Matched={matched} | {rate:.1f}/s | {elapsed:.1f}s", flush=True)
                        with open(DEFAULT_CACHE, "w", encoding="utf-8") as f:
                            json.dump(cache, f)

    cols = [
        "Extracted Practice Name",
        "NPI ID",
        "NPI Name",
        "NPI Type",
        "Primary Practice Address",
        "Phone",
        "Primary Specialty",
        "Match Status",
        "Lookup Source",
    ]
    for col in cols:
        df_target[col] = [cache.get(str(d).strip().lower(), {}).get(col, "") for d in df_target["Domain"]]

    df_target.to_csv(args.output, index=False, encoding="utf-8-sig")
    if args.limit == 0:
        found_only_path = args.output.replace(".csv", "_Found_Only.csv")
        found_df = df_target[df_target["NPI ID"].astype(str).str.strip() != ""]
        found_df.to_csv(found_only_path, index=False, encoding="utf-8-sig")
        print(f"Saved found-only ({len(found_df)} rows): {found_only_path}")

    total_npi = (df_target["NPI ID"].astype(str).str.strip() != "").sum()
    print(f"Saved: {args.output} ({len(df_target)} rows)")
    print(f"Total rows with NPI ID: {total_npi} / {len(df_target)}")


if __name__ == "__main__":
    main()
