#!/usr/bin/env python3
"""
Enrich eClinicalWorks / Healow Ahrefs backlinks CSV with NPI ID, Location, and Provider.

Reuses enrich_onpatient_ahrefs helpers + local NPI caches (npi_cache.json, ecw/nextgen/therapyportal)
+ Referring page title parsing + live website metadata + CMS NPPES Registry API v2.1.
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
sys.path.insert(0, SCRIPT_DIR)
import enrich_onpatient_ahrefs as eoa  # noqa: E402

INPUT_CSV = os.path.join(SCRIPT_DIR, "input_healow_ahrefs.csv")
OUTPUT_CSV = os.path.join(SCRIPT_DIR, "healow_ahrefs_enriched.csv")
OUTPUT_FOUND_CSV = os.path.join(SCRIPT_DIR, "healow_ahrefs_enriched_found_only.csv")
CACHE_JSON = os.path.join(SCRIPT_DIR, "healow_ahrefs_cache.json")
NPI_DETAIL_CACHE_JSON = os.path.join(SCRIPT_DIR, "npi_cache.json")

EXTRA_BLOCKED_HOSTS = {
    "superpages.com", "dexknows.com", "yp.com", "birdeye.com", "sharecare.com",
    "carecredit.com", "waze.com", "bbb.org", "allbiz.com", "allpeople.com",
    "enigma.com", "medicai.io", "bloomberry.com", "reqly.ai", "writeradar.com",
    "healthviber.com", "healthmednearme.com", "familydoctordirectories.com",
    "southeasttexasbusinessdirectory.com", "michiganhealth.info",
    "healthbeyondinsurance.com", "healthhelpzone.com", "localmedicalclinics.com",
    "doctorfinder.com", "bizarchive.com", "rankbaron.nyc",
    "semaglutidenearme.org", "theivdirectory.com", "trtauthority.com",
    "california-list.com", "digitalpatientportal.com", "loginslink.com",
    "loginportal.live", "secretsearchenginelabs.com", "uabpatientportals.com",
    "mhsgenesispatientportal.com", "patient-portal-login.website",
    "neocities.org", "squarespace.com", "azurewebsites.net",
    "hostingersite.com", "dream.press", "myclickfunnels.com", "isolvedhire.com",
    "applicantpro.com", "comcastbiz.net", "ning.com", "papaly.com", "qgiv.com",
    "printwhatyoulike.com", "ampify.io", "modihost.com", "tecdud.com",
    "tecupdate.com", "beardenmedical.com", "wyhealth.net", "kontactr.com",
    "telegramzone.com", "bye.fyi", "healow.com", "eclinicalworks.com",
    "remedyconnect.net", "web.app",
}

SPAM_TITLE_RE = re.compile(
    r"(极速赛车|开奖|电影网|Encyclopedia Q&A|Black Hat SEO|Telegram:@|"
    r"SEOExpress|Rankvance|Buy\s+Kamagra|Buy\s+Generic\s+Drugs|"
    r"Cialis\s*\(Tadalafil\)|website list \d+|Directory website list|"
    r"A Perfect SEO Manager|Best Casino Bonuses|DMV\.ca\.gov|"
    r"aged domains and backlinks|grew domain authority|"
    r"权威|PBN\s+Backlinks|Guest\s+Posts?\s+Journey|"
    r"[\u4e00-\u9fff]{3,}|[\u3040-\u30ff]{3,})",
    re.I,
)


def is_healow_candidate(row) -> bool:
    host = eoa.to_host(row.get("Domain", ""))
    if not eoa.is_candidate_row(host, row.get("Is spam", ""), row.get("Language", "")):
        return False
    for blocked in EXTRA_BLOCKED_HOSTS:
        if host == blocked or host.endswith("." + blocked):
            return False
    title = str(row.get("Referring page title", "") or "")
    if SPAM_TITLE_RE.search(title):
        return False
    # Filter obvious hacked/scraped APLA Health mirror pages (index-NNN.html)
    url = str(row.get("Referring page URL", "") or "").lower()
    if "aplahealth" in str(row.get("Target URL", "")).lower() and "apla" not in host:
        return False
    if re.search(r"/index-\d+\.html$", url):
        return False
    return True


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

    ws_domain_map = eoa.fdn.load_workspace_domain_map()
    local_db = eoa.fdn.load_all_local_npi_caches()
    print(f"Workspace domain map: {len(ws_domain_map)} | Local NPI org cache: {len(local_db)}")

    # Pre-check candidate status per row
    cand_flags = [is_healow_candidate(row) for _, row in df.iterrows()]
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

    print(f"Skipped (spam/non-EN/non-practice): {skipped} | Unique candidate hosts to resolve: {len(hosts_to_run)}", flush=True)

    lock = threading.Lock()
    done = 0
    matched = 0
    t0 = time.time()

    if hosts_to_run:
        with ThreadPoolExecutor(max_workers=25) as ex:
            futs = {
                ex.submit(eoa.resolve_row, h, t, ws_domain_map, local_db, npi_detail_cache): h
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
                    if done % 100 == 0 or done == len(hosts_to_run):
                        elapsed = time.time() - t0
                        rate = done / elapsed if elapsed > 0 else 0
                        print(f"[{done}/{len(hosts_to_run)}] Matched={matched} | {rate:.1f}/s | {elapsed:.1f}s", flush=True)
                        with open(CACHE_JSON, "w", encoding="utf-8") as f:
                            json.dump(cache, f)

    # Populate ONLY target columns in exact input order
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
