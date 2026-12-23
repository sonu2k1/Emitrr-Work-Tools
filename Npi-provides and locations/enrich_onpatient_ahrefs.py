#!/usr/bin/env python3
"""
Enrich DrChrono / OnPatient Ahrefs backlinks CSV with NPI ID, Location, and Provider.

Reuses NPI-IDiFInder helpers + local NPI caches (npi_cache.json, ecw/nextgen/therapyportal)
+ Referring page title parsing + live website metadata + CMS NPPES Registry API v2.1.
"""

import html
import json
import os
import re
import sys
import threading
import time
import warnings
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urlparse

import pandas as pd
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
warnings.filterwarnings("ignore")

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(SCRIPT_DIR)
NPI_FINDER_DIR = os.path.join(ROOT_DIR, "NPI-IDiFInder")
sys.path.insert(0, NPI_FINDER_DIR)

import find_domains_npi as fdn  # noqa: E402
import find_nextgen_npi as base_npi  # noqa: E402

INPUT_CSV = os.path.join(SCRIPT_DIR, "input_onpatient_ahrefs.csv")
OUTPUT_CSV = os.path.join(SCRIPT_DIR, "onpatient_ahrefs_enriched.csv")
OUTPUT_FOUND_CSV = os.path.join(SCRIPT_DIR, "onpatient_ahrefs_enriched_found_only.csv")
CACHE_JSON = os.path.join(SCRIPT_DIR, "onpatient_ahrefs_cache.json")
NPI_DETAIL_CACHE_JSON = os.path.join(SCRIPT_DIR, "npi_cache.json")

EXTRA_NON_PRACTICE_HOSTS = {
    "apps.apple.com", "superpages.com", "datanyze.com", "crunchbase.com",
    "producthunt.com", "devpost.com", "hackerone.com", "techcrunch.com",
    "prnewswire.com", "eweek.com", "edn.com", "pcmag.com", "saashub.com",
    "sitelike.org", "hitconsultant.net", "healthtechzone.com",
    "iotevolutionhealth.com", "fortherecordmag.com",
    "blackbookmarketresearch.com", "rater8.com", "one-tab.com",
    "explinks.com", "trustburn.com", "ratingkey.com", "outagedown.com",
    "golden.com", "parsers.vc", "findmassleads.com", "versiondb.io",
    "appbrain.com", "appshunter.io", "apppricinglab.com", "justuseapp.com",
    "topbestalternatives.com", "zeemly.com", "alternativein.com",
    "ailternative.com", "zipdo.co", "wifitalents.com", "ghstudents.com",
    "lookforzebras.com", "vimarc.com", "themedicalpractice.com",
    "yokehealth.com", "complaintinfo.com", "sugggest.com", "firebounty.com",
    "ooosec.com", "helpmoji.com", "joinchargeback.com",
    "flywheelstaging.com", "amazonaws.com", "medium.com", "linkedin.com",
    "facebook.com", "instagram.com", "youtube.com", "twitter.com", "x.com",
    "reddit.com", "wikipedia.org", "yelp.com", "healthgrades.com",
    "zocdoc.com", "webmd.com", "vitals.com", "ratemds.com", "drchrono.com",
    "onpatient.com",
}

GENERIC_SEGMENTS = re.compile(
    r"^(home|homepage|welcome|blog|news|about|about us|contact|contact us|"
    r"services|appointments|patient portal|portal|login|log in|faq|faqs|"
    r"privacy policy|terms|locations|our team|providers|doctors|reviews|"
    r"testimonials|careers|resources|telehealth|book now|schedule|"
    r"new patients|patients|forms|index|untitled|page not found|404|403)$",
    re.I,
)


def to_host(url_or_domain: str) -> str:
    u = str(url_or_domain or "").strip().lower()
    if not u:
        return ""
    if "://" not in u:
        u = "https://" + u
    try:
        h = (urlparse(u).hostname or "").strip().lower()
    except Exception:
        return ""
    if h.startswith("www."):
        h = h[4:]
    return h


def is_candidate_row(host: str, is_spam: str, language: str) -> bool:
    if str(is_spam).strip().upper() == "TRUE":
        return False
    lang = str(language or "").strip().lower()
    if lang and "en" not in lang:
        return False
    if not host or "." not in host:
        return False
    for blocked in EXTRA_NON_PRACTICE_HOSTS:
        if host == blocked or host.endswith("." + blocked):
            return False
    return fdn.is_candidate_domain(host)


def extract_title_candidates(title: str, host: str) -> list:
    """Split Referring page title into segments and rank those matching domain."""
    t = html.unescape(str(title or "")).strip()
    t = re.sub(r"\s+", " ", t)
    if not t or fdn.GENERIC_TITLE_PATTERNS.match(t):
        return []
    parts = re.split(r"\s*[\|\u2013\u2014\u00bb]+\s*|\s+-\s+|:\s+", t)
    sld = host.split(".")[-2] if host.count(".") >= 1 else host
    sld_norm = re.sub(r"[^a-z0-9]", "", sld.lower())

    scored = []
    for idx, raw_p in enumerate(parts):
        p = raw_p.strip()
        if not p or len(p) < 3 or len(p) > 75:
            continue
        if GENERIC_SEGMENTS.match(p):
            continue
        if re.match(r"^(how to|why |what is|what are|when to|understanding |top \d+|best \d+|\d+ ways)", p, re.I):
            continue
        p_norm = re.sub(r"[^a-z0-9]", "", p.lower())
        if not p_norm:
            continue
        # Score by overlap with domain slug
        score = 0.0
        words = [w for w in re.sub(r"[^a-z0-9\s]", " ", p.lower()).split() if len(w) >= 3]
        if words:
            hits = sum(1 for w in words if w in sld_norm)
            score += (hits / len(words)) * 60.0
            if sld_norm and sld_norm in p_norm:
                score += 40.0
            elif p_norm in sld_norm and len(p_norm) >= 5:
                score += 30.0
        # Slight bonus for last segment (common "Article Title | Practice Name" pattern)
        if idx == len(parts) - 1 and len(parts) > 1:
            score += 8.0
        # Slight penalty for very long article-like titles
        if len(words) > 6:
            score -= 10.0
        if score >= 15.0 or (len(words) <= 5 and re.search(r"\b(clinic|center|centre|medical|health|care|derm|dermatology|psych|psychiatry|ortho|orthopedic|orthopedics|spine|pain|eye|vision|foot|ankle|dental|smile|surgery|surgical|urology|cardiology|heart|allergy|asthma|sleep|vein|md|do|dpm|dds|dmd|llc|inc|pllc|pc|pa|assoc|associates|group|practice|institute|specialists|wellness|family|pediatric|pediatrics|obgyn|women|mens|urgent)\b", p, re.I)):
            scored.append((score, p))

    scored.sort(key=lambda x: x[0], reverse=True)
    out = []
    seen = set()
    for _, p in scored:
        key = p.lower()
        if key not in seen:
            seen.add(key)
            out.append(p)
    return out[:3]


def compute_loc_prov_from_item(item: dict) -> tuple:
    enum_type = str(item.get("enumeration_type") or "").upper()
    practice_locs = item.get("practiceLocations") or []
    num_locs = 1 + (len(practice_locs) if isinstance(practice_locs, list) else 0)
    taxonomies = item.get("taxonomies") or []
    if enum_type == "NPI-1":
        num_provs = 1
    else:
        num_provs = max(1, len(taxonomies) if isinstance(taxonomies, list) else 1)
    return str(num_locs), str(num_provs)


def fetch_npi_details_from_api(npi_id: str) -> tuple:
    try:
        results = base_npi.query_nppes_api({"number": str(npi_id), "limit": 1})
        if results:
            return compute_loc_prov_from_item(results[0])
    except Exception:
        pass
    return "1", "1"


def resolve_row(host: str, title: str, ws_domain_map: dict, local_db: dict, npi_detail_cache: dict) -> dict:
    # Build ordered list of candidate practice names
    candidates = []
    seen_norm = set()

    def add_cand(name: str, source: str):
        n = str(name or "").strip()
        if not n or len(n) < 3:
            return
        k = fdn.normalize_name(n)
        if not k or k in seen_norm:
            return
        seen_norm.add(k)
        candidates.append((n, source))

    # 1. Workspace Domain -> Practice Name cache
    if host in ws_domain_map:
        add_cand(ws_domain_map[host], "Workspace Cache")

    # 2. Referring page title segments
    for tc in extract_title_candidates(title, host):
        add_cand(tc, "Referring Page Title")

    # 3. Domain slug heuristic
    heur = fdn.parse_domain_heuristics(host)
    slug_guess = heur.get("org_guess", "")

    # Try local cache first before hitting live website
    for cand_name, src in list(candidates) + ([(slug_guess, "Domain Heuristic")] if slug_guess else []):
        k1 = re.sub(r"[^A-Z0-9]", "", cand_name.upper())
        k2 = fdn.normalize_name(cand_name)
        for k in (k1, k2):
            if k and k in local_db:
                rec = local_db[k]
                npi_id = str(rec.get("NPI ID") or "").strip()
                if npi_id:
                    if npi_id in npi_detail_cache:
                        drec = npi_detail_cache[npi_id]
                        loc = str(drec.get("Number of Locations") or 1)
                        prov = str(drec.get("Number of Providers") or 1)
                    else:
                        loc, prov = fetch_npi_details_from_api(npi_id)
                    return {
                        "NPI ID": npi_id,
                        "Location": loc,
                        "Provider": prov,
                        "Matched Name": rec.get("NPI Name") or rec.get("Provider / Organization Name") or cand_name,
                        "Source": f"{src} + Local Cache",
                    }

    # 4. Live website metadata (only if we didn't match local cache and have few/weak candidates)
    if len(candidates) < 2:
        try:
            web_info = fdn.fetch_website_info(host)
            if web_info.get("org_name"):
                add_cand(web_info["org_name"], web_info.get("source") or "Website")
        except Exception:
            pass

    if slug_guess:
        add_cand(slug_guess, "Domain Heuristic")

    # Query CMS NPPES API for each candidate
    best_item = None
    best_score = 0.0
    best_src = ""

    # Doctor-specific query if dr<last>.health
    if heur.get("doc_last"):
        results = base_npi.query_nppes_api({"last_name": heur["doc_last"], "limit": 10})
        if results:
            item = max(results, key=lambda r: fdn.score_npi_candidate(r, slug_guess, slug_guess))
            sc = fdn.score_npi_candidate(item, slug_guess, slug_guess)
            if sc > best_score:
                best_item, best_score, best_src = item, sc, "Domain Heuristic (Doctor)"

    for cand_name, src in candidates:
        results = []
        variants = base_npi.clean_org_variants(cand_name)
        for v in variants:
            if len(v) < 3:
                continue
            results = base_npi.query_nppes_api({"organization_name": v + "*", "enumeration_type": "NPI-2", "limit": 10})
            if results:
                break
        if not results:
            for v in variants:
                words = v.split()
                if len(words) >= 2:
                    results = base_npi.query_nppes_api({"organization_name": " ".join(words[:2]) + "*", "enumeration_type": "NPI-2", "limit": 10})
                    if results:
                        break
        if not results:
            dfirst, dlast = base_npi.extract_doctor_name(cand_name)
            if dfirst and dlast:
                results = base_npi.query_nppes_api({"first_name": dfirst, "last_name": dlast, "limit": 10})

        if results:
            item = max(results, key=lambda r: fdn.score_npi_candidate(r, cand_name, slug_guess))
            sc = fdn.score_npi_candidate(item, cand_name, slug_guess)
            if sc > best_score:
                best_item, best_score, best_src = item, sc, src
            if best_score >= 95.0:
                break

    min_score = 40.0 if heur.get("doc_last") else 65.0
    if best_item and best_score >= min_score:
        npi_id = str(best_item.get("number") or "").strip()
        if npi_id in npi_detail_cache:
            drec = npi_detail_cache[npi_id]
            loc = str(drec.get("Number of Locations") or 1)
            prov = str(drec.get("Number of Providers") or 1)
        else:
            loc, prov = compute_loc_prov_from_item(best_item)
        basic = best_item.get("basic") or {}
        if best_item.get("enumeration_type") == "NPI-2":
            mname = str(basic.get("organization_name") or "").strip()
        else:
            mname = f"{basic.get('first_name', '')} {basic.get('last_name', '')}".strip()
        return {
            "NPI ID": npi_id,
            "Location": loc,
            "Provider": prov,
            "Matched Name": mname,
            "Source": best_src,
        }

    return {"NPI ID": "", "Location": "", "Provider": "", "Matched Name": "", "Source": "Not Found"}


def main():
    df = pd.read_csv(INPUT_CSV, dtype=str).fillna("")
    print(f"Loaded {len(df)} rows, {len(df.columns)} columns from {INPUT_CSV}")

    cache = {}
    if os.path.exists(CACHE_JSON):
        try:
            with open(CACHE_JSON, "r", encoding="utf-8") as f:
                cache = json.load(f)
            print(f"Loaded {len(cache)} cached host results.")
        except Exception:
            cache = {}

    npi_detail_cache = {}
    if os.path.exists(NPI_DETAIL_CACHE_JSON):
        try:
            with open(NPI_DETAIL_CACHE_JSON, "r", encoding="utf-8") as f:
                npi_detail_cache = json.load(f)
            print(f"Loaded {len(npi_detail_cache)} NPI detail cache records.")
        except Exception:
            npi_detail_cache = {}

    ws_domain_map = fdn.load_workspace_domain_map()
    local_db = fdn.load_all_local_npi_caches()
    print(f"Workspace domain map: {len(ws_domain_map)} | Local NPI org cache: {len(local_db)}")

    # Build list of unique candidate hosts to resolve
    hosts_to_run = []
    skipped = 0
    seen = set()
    for _, row in df.iterrows():
        host = to_host(row.get("Domain", ""))
        title = row.get("Referring page title", "")
        is_spam = row.get("Is spam", "")
        lang = row.get("Language", "")
        if not is_candidate_row(host, is_spam, lang):
            skipped += 1
            continue
        if host in seen or host in cache:
            continue
        seen.add(host)
        hosts_to_run.append((host, title))

    print(f"Skipped (spam/non-EN/non-practice): {skipped} | Unique candidate hosts to resolve: {len(hosts_to_run)}", flush=True)

    lock = threading.Lock()
    done = 0
    matched = 0
    t0 = time.time()

    if hosts_to_run:
        with ThreadPoolExecutor(max_workers=20) as ex:
            futs = {
                ex.submit(resolve_row, h, t, ws_domain_map, local_db, npi_detail_cache): h
                for h, t in hosts_to_run
            }
            for fut in as_completed(futs):
                h = futs[fut]
                try:
                    res = fut.result()
                except Exception as exc:
                    res = {"NPI ID": "", "Location": "", "Provider": "", "Matched Name": "", "Source": f"Error: {exc}"}
                with lock:
                    cache[h] = res
                    done += 1
                    if res.get("NPI ID"):
                        matched += 1
                    if done % 50 == 0 or done == len(hosts_to_run):
                        elapsed = time.time() - t0
                        rate = done / elapsed if elapsed > 0 else 0
                        print(f"[{done}/{len(hosts_to_run)}] Matched={matched} | {rate:.1f}/s | {elapsed:.1f}s", flush=True)
                        with open(CACHE_JSON, "w", encoding="utf-8") as f:
                            json.dump(cache, f)

    # Populate ONLY the target columns in exact input order
    npi_col, loc_col, prov_col = [], [], []
    for _, row in df.iterrows():
        host = to_host(row.get("Domain", ""))
        if is_candidate_row(host, row.get("Is spam", ""), row.get("Language", "")):
            rec = cache.get(host, {})
            npi_col.append(str(rec.get("NPI ID") or ""))
            loc_col.append(str(rec.get("Location") or ""))
            prov_col.append(str(rec.get("Provider") or ""))
        else:
            npi_col.append("")
            loc_col.append("")
            prov_col.append("")

    df["NPI ID"] = npi_col
    df["Location"] = loc_col
    df["Provider"] = prov_col

    df.to_csv(OUTPUT_CSV, index=False, encoding="utf-8-sig")
    found_df = df[df["NPI ID"].astype(str).str.strip() != ""].copy()
    found_df.to_csv(OUTPUT_FOUND_CSV, index=False, encoding="utf-8-sig")

    n_npi = (df["NPI ID"].astype(str).str.strip() != "").sum()
    n_loc = (df["Location"].astype(str).str.strip() != "").sum()
    n_prov = (df["Provider"].astype(str).str.strip() != "").sum()
    print(f"\nDONE! Saved: {OUTPUT_CSV} ({len(df)} rows)")
    print(f"Found-only saved: {OUTPUT_FOUND_CSV} ({len(found_df)} rows)")
    print(f"Summary: Skipped={skipped} | NPI ID={n_npi} | Location={n_loc} | Provider={n_prov}")


if __name__ == "__main__":
    main()
