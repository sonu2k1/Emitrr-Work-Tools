#!/usr/bin/env python3
"""
Enrich Dentrix Ahrefs backlinks CSV with NPI ID, Location, and Provider.

Reuses enrich_onpatient_ahrefs + enrich_healow_ahrefs helpers + local NPI caches
(npi_cache.json, ecw/nextgen/therapyportal) + Referring page title parsing
+ live website metadata + CMS NPPES Registry API v2.1.

Uses gentler concurrency (max_workers=10) to avoid CMS NPPES API rate-limiting.
"""

import json
import os
import re
import sys
import threading
import time
import warnings
from concurrent.futures import ThreadPoolExecutor, as_completed

import pandas as pd
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
warnings.filterwarnings("ignore")

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(SCRIPT_DIR)
sys.path.insert(0, SCRIPT_DIR)

import enrich_onpatient_ahrefs as eoa  # noqa: E402
import enrich_healow_ahrefs as eha  # noqa: E402

INPUT_CSV = os.path.join(ROOT_DIR, "Master Data Sheet - Dentrix - Ahrefs.csv")
OUTPUT_CSV = os.path.join(SCRIPT_DIR, "dentrix_ahrefs_enriched.csv")
OUTPUT_FOUND_CSV = os.path.join(SCRIPT_DIR, "dentrix_ahrefs_enriched_found_only.csv")
CACHE_JSON = os.path.join(SCRIPT_DIR, "dentrix_ahrefs_cache.json")
NPI_DETAIL_CACHE_JSON = os.path.join(SCRIPT_DIR, "npi_cache.json")

BAD_TLDS = (
    ".xyz", ".info", ".shop", ".store", ".asia", ".club", ".click", ".site",
    ".online", ".bond", ".icu", ".top", ".pw", ".ru", ".cn", ".ir", ".vn",
    ".in", ".uk", ".au", ".ca", ".de", ".fr", ".es", ".pl", ".ro", ".br",
    ".mx", ".nl", ".be", ".at", ".ch", ".dk", ".se", ".no", ".fi", ".jp",
    ".kr", ".tr", ".id", ".pk", ".bd", ".lk", ".ph", ".th", ".my", ".sg",
    ".nz", ".za", ".lt", ".cz", ".sk", ".hu", ".si", ".ge", ".ua", ".pt",
)

VENDOR_AND_DIR_BLOCKED = {
    "dentrix.com", "dentrixascend.com", "henryscheinone.com", "henryschein.com",
    "ddsonline.com", "threebestrated.com", "ezlocal.com", "usadentistdirectory.com",
    "seoflox.io", "itxoft.com", "yellowpages.com", "mapquest.com",
    "chamberofcommerce.com", "opencare.com", "docspot.com", "doctor.com",
    "dentalplans.com", "1800dentist.com", "healthsoul.com", "findatopdoc.com",
    "usnews.com", "expertise.com", "bbb.org", "yelp.com", "zocdoc.com",
    "healthgrades.com", "webmd.com", "vitals.com", "ratemds.com",
    "carecredit.com", "birdeye.com", "sharecare.com",
}

BAD_HOST_RE = re.compile(
    r"(directory|backlink|seoexpress|seoflox|guestpost|casino|payday|autoversicherung)",
    re.I,
)


def is_dentrix_candidate(row) -> bool:
    host = eoa.to_host(row.get("Domain", ""))
    if not host or "." not in host:
        return False
    if host.endswith(BAD_TLDS):
        return False
    for b in eoa.EXTRA_NON_PRACTICE_HOSTS | eha.EXTRA_BLOCKED_HOSTS | VENDOR_AND_DIR_BLOCKED:
        if host == b or host.endswith("." + b):
            return False
    if BAD_HOST_RE.search(host):
        return False
    title = str(row.get("Referring page title", "") or "")
    if eha.SPAM_TITLE_RE.search(title):
        return False
    url = str(row.get("Referring page URL", "") or "").lower()
    if re.search(r"/index-\d+\.html$", url):
        return False
    return True


def main():
    df = pd.read_csv(INPUT_CSV, dtype=str).fillna("")
    print(f"Loaded {len(df)} rows, {len(df.columns)} columns from {INPUT_CSV}")

    npi_col_name = "NPI ID" if "NPI ID" in df.columns else "NPI"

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

    ws_domain_map = eoa.fdn.load_workspace_domain_map()
    local_db = eoa.fdn.load_all_local_npi_caches()
    print(f"Workspace domain map: {len(ws_domain_map)} | Local NPI org cache: {len(local_db)}")

    cand_flags = [is_dentrix_candidate(row) for _, row in df.iterrows()]
    skipped = sum(1 for f in cand_flags if not f)

    hosts_to_run = []
    seen = set()
    for is_cand, (_, row) in zip(cand_flags, df.iterrows()):
        if not is_cand:
            continue
        host = eoa.to_host(row.get("Domain", ""))
        title = row.get("Referring page title", "")
        if host in seen or host in cache:
            continue
        seen.add(host)
        hosts_to_run.append((host, title))

    print(
        f"Skipped (spam/non-US/directory/vendor): {skipped} | Unique candidate hosts to resolve: {len(hosts_to_run)}",
        flush=True,
    )

    lock = threading.Lock()
    done = 0
    matched = 0
    t0 = time.time()

    if hosts_to_run:
        with ThreadPoolExecutor(max_workers=10) as ex:
            futs = {
                ex.submit(eoa.resolve_row, h, t, ws_domain_map, local_db, npi_detail_cache): h
                for h, t in hosts_to_run
            }
            for fut in as_completed(futs):
                h = futs[fut]
                try:
                    res = fut.result()
                except Exception as exc:
                    res = {
                        "NPI ID": "",
                        "Location": "",
                        "Provider": "",
                        "Matched Name": "",
                        "Source": f"Error: {exc}",
                    }
                with lock:
                    cache[h] = res
                    done += 1
                    if res.get("NPI ID"):
                        matched += 1
                    if done % 100 == 0 or done == len(hosts_to_run):
                        elapsed = time.time() - t0
                        rate = done / elapsed if elapsed > 0 else 0
                        print(
                            f"[{done}/{len(hosts_to_run)}] Matched={matched} ({100.0 * matched / done:.1f}%) | {rate:.1f}/s | {elapsed:.1f}s",
                            flush=True,
                        )
                        with open(CACHE_JSON, "w", encoding="utf-8") as f:
                            json.dump(cache, f)

    npi_col, loc_col, prov_col = [], [], []
    for is_cand, (_, row) in zip(cand_flags, df.iterrows()):
        if is_cand:
            host = eoa.to_host(row.get("Domain", ""))
            rec = cache.get(host, {})
            npi_col.append(str(rec.get("NPI ID") or ""))
            loc_col.append(str(rec.get("Location") or ""))
            prov_col.append(str(rec.get("Provider") or ""))
        else:
            npi_col.append("")
            loc_col.append("")
            prov_col.append("")

    df[npi_col_name] = npi_col
    df["Location"] = loc_col
    df["Provider"] = prov_col

    df.to_csv(OUTPUT_CSV, index=False, encoding="utf-8-sig")
    found_df = df[df[npi_col_name].astype(str).str.strip() != ""].copy()
    found_df.to_csv(OUTPUT_FOUND_CSV, index=False, encoding="utf-8-sig")

    n_npi = (df[npi_col_name].astype(str).str.strip() != "").sum()
    n_loc = (df["Location"].astype(str).str.strip() != "").sum()
    n_prov = (df["Provider"].astype(str).str.strip() != "").sum()
    print(f"\nDONE! Saved: {OUTPUT_CSV} ({len(df)} rows)")
    print(f"Found-only saved: {OUTPUT_FOUND_CSV} ({len(found_df)} rows)")
    print(f"Summary: Skipped={skipped} | {npi_col_name}={n_npi} | Location={n_loc} | Provider={n_prov}")


if __name__ == "__main__":
    main()
