#!/usr/bin/env python3
"""
Healthcare Domain Location Counter
Author: Sonu Singh / Emitrr Tools
Description:
  Scans healthcare/clinic domains from a CSV file, crawls homepage,
  headers, footers, locations pages, and contact pages to determine
  the total number of physical clinic/office locations for each company/domain.
  
Output:
  CSV with:
    - Domain
    - Number of locations
"""

import os
import sys
import re
import time
import json
import socket
import argparse
from urllib.parse import urljoin, urlparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import urllib3
import requests
from bs4 import BeautifulSoup
import pandas as pd
from tqdm import tqdm

# Suppress insecure SSL warnings
urllib3.disable_warnings()

# User agents for resilient fetching across different WAFs
UAS = [
    "Mozilla/5.0",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"
]

# US State abbreviations + 5-digit ZIP pattern (e.g. FL 33168 or Miami, FL 33168)
STATE_ZIP_RE = re.compile(
    r"\b(?:AL|AK|AZ|AR|CA|CO|CT|DE|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|MT|NE|NV|NH|NJ|NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY)\s+(\d{5})(?:-\d{4})?\b",
    re.IGNORECASE
)

# Street Address pattern (e.g. 14040 NW 7th Ave, Miami FL or 620 N Main St, Blacksburg, VA 24060)
STREET_ADDR_RE = re.compile(
    r"\b\d{1,6}\s+[A-Za-z0-9\s.,#-]{3,40},\s*[A-Za-z\s]{2,25},?\s*(?:AL|AK|AZ|AR|CA|CO|CT|DE|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|MT|NE|NV|NH|NJ|NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY)(?:\s+\d{5}(?:-\d{4})?)?\b",
    re.IGNORECASE
)

# Text cues e.g. "5 convenient locations", "we have 3 clinic locations", "locations across 4 cities"
EXPLICIT_LOC_RE = re.compile(
    r"\b(?:we have|operating|across|visit our|serving you at|with)\s+([2-9]|[1-9]\d)\s+(?:convenient\s+|clinic\s+|office\s+|different\s+)?locations\b",
    re.IGNORECASE
)

def clean_domain(raw_domain):
    """Normalize domain string to clean domain without protocol or path."""
    if not raw_domain or not isinstance(raw_domain, str):
        return ""
    d = raw_domain.strip().lower()
    d = re.sub(r"^https?://", "", d)
    d = re.sub(r"^www\.", "", d)
    d = d.split("/")[0].split("?")[0].split("#")[0].strip()
    return d

def check_domain_dns(domain):
    try:
        socket.gethostbyname(domain)
        return True
    except Exception:
        try:
            socket.gethostbyname(f"www.{domain}")
            return True
        except Exception:
            return False

def fetch_robust(domain, timeout=(2.5, 3.5)):
    """
    Fetches HTML content with DNS pre-check, canonical URL attempts,
    and fast WAF fallback.
    """
    if not check_domain_dns(domain):
        return None, None

    urls_to_try = [
        f"https://www.{domain}",
        f"https://{domain}",
        f"http://www.{domain}"
    ]
    ua = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    for url in urls_to_try:
        try:
            resp = requests.get(
                url,
                headers={"User-Agent": ua},
                timeout=timeout,
                verify=False,
                allow_redirects=True
            )
            if resp.status_code < 400 and len(resp.text) > 300:
                return resp.text, resp.url
            elif resp.status_code in (403, 401):
                resp_fallback = requests.get(
                    url,
                    headers={"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 Safari/605.1.15"},
                    timeout=timeout,
                    verify=False,
                    allow_redirects=True
                )
                if resp_fallback.status_code < 400 and len(resp_fallback.text) > 300:
                    return resp_fallback.text, resp_fallback.url
        except Exception:
            continue
    return None, None

def fetch_subpage(url, timeout=(2.5, 3.5)):
    """Fetches a specific subpage URL with error handling."""
    ua = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    try:
        resp = requests.get(
            url,
            headers={"User-Agent": ua},
            timeout=timeout,
            verify=False,
            allow_redirects=True
        )
        if resp.status_code < 400 and len(resp.text) > 200:
            return resp.text, resp.url
    except Exception:
        pass
    return None, None

def extract_json_ld_locations(soup):
    """Extracts clinic/business locations from schema.org JSON-LD."""
    addresses = set()
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or "")
            items = data if isinstance(data, list) else [data]
            for item in items:
                if not isinstance(item, dict):
                    continue
                sub_locations = item.get("department") or item.get("subOrganization") or item.get("location")
                if isinstance(sub_locations, list):
                    for sub in sub_locations:
                        if isinstance(sub, dict) and "address" in sub:
                            addresses.add(json.dumps(sub["address"]))
                item_type = str(item.get("@type", "")).lower()
                if any(t in item_type for t in ["medical", "clinic", "hospital", "physician", "localbusiness"]):
                    if "address" in item:
                        addresses.add(json.dumps(item["address"]))
        except Exception:
            continue
    return len(addresses)

def extract_addresses_from_soup(soup):
    """
    Extracts ZIP codes and street addresses from the full HTML,
    explicitly targeting Header, Footer, Address tags, and Navigation.
    """
    zips = set()
    streets = set()

    # 1. Full text
    full_text = soup.get_text(separator=" ")
    zips.update(STATE_ZIP_RE.findall(full_text))
    streets.update(STREET_ADDR_RE.findall(full_text))

    # 2. Specifically target footers
    footers = soup.find_all(["footer", "div", "section"], class_=re.compile(r"footer", re.I))
    for f in footers:
        f_txt = f.get_text(separator=" ")
        zips.update(STATE_ZIP_RE.findall(f_txt))
        streets.update(STREET_ADDR_RE.findall(f_txt))

    # 3. Specifically target headers and topbars
    headers = soup.find_all(["header", "div", "section"], class_=re.compile(r"header|top-bar|topbar|nav", re.I))
    for h in headers:
        h_txt = h.get_text(separator=" ")
        zips.update(STATE_ZIP_RE.findall(h_txt))
        streets.update(STREET_ADDR_RE.findall(h_txt))

    # 4. Target <address> tags
    for addr_tag in soup.find_all("address"):
        a_txt = addr_tag.get_text(separator=" ")
        zips.update(STATE_ZIP_RE.findall(a_txt))
        streets.update(STREET_ADDR_RE.findall(a_txt))

    # 5. Target Google Maps links
    for a in soup.find_all("a", href=True):
        href = a.get("href", "")
        if "maps.google" in href or "goo.gl/maps" in href:
            zips.update(STATE_ZIP_RE.findall(href))

    return zips, streets

def analyze_domain(domain):
    """
    Crawls domain homepage, headers, footers, location/contact subpages
    to detect total physical location count.
    Returns:
      (domain, location_count, details)
    """
    cleaned = clean_domain(domain)
    if not cleaned:
        return cleaned, 0, "Invalid Domain"

    html, final_url = fetch_robust(cleaned)
    if not html:
        return cleaned, 0, "Site Unreachable / Inactive"

    soup = BeautifulSoup(html, "html.parser")
    base_netloc = urlparse(final_url).netloc.lower()

    # 1. Check for explicit text declaration (e.g. "We have 4 locations")
    page_text = soup.get_text(separator=" ")
    exp_match = EXPLICIT_LOC_RE.search(page_text)
    explicit_count = int(exp_match.group(1)) if exp_match else None

    # 2. Check JSON-LD structured data
    json_ld_count = extract_json_ld_locations(soup)

    # 3. Discover sub-location links and main location/contact pages
    sub_loc_paths = set()
    loc_pages_to_crawl = []

    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        full_link = urljoin(final_url, href)
        parsed = urlparse(full_link)
        link_netloc = parsed.netloc.lower()

        # Keep internal domain links
        if link_netloc != base_netloc and not link_netloc.endswith("." + base_netloc):
            continue

        path = parsed.path.lower()
        anchor_text = a.get_text().strip().lower()

        # Dedicated individual location subpage pattern:
        # e.g., /location/az/avondale, /locations/dallas, /locations/houston-tx, /clinics/austin
        if re.search(r"^/(?:locations?|clinics?|offices?)/[a-z0-9-]+(?:/[a-z0-9-]+)?/?$", path):
            if not any(skip in path for skip in ["contact", "about", "team", "privacy", "term", "portal", "schedule", "search", "faq"]):
                sub_loc_paths.add(path)

        # General location / contact page links
        elif any(k in path or k in anchor_text for k in ["/locations", "/location", "/our-locations", "locations", "clinics", "offices", "/contact", "contact-us"]):
            if full_link not in loc_pages_to_crawl and len(loc_pages_to_crawl) < 3:
                loc_pages_to_crawl.append(full_link)

    # If site has 2+ distinct sub-location pages, this is the most reliable count
    if len(sub_loc_paths) >= 2:
        return cleaned, len(sub_loc_paths), f"{len(sub_loc_paths)} dedicated sub-location pages"

    # 4. Extract distinct ZIP codes and street addresses across Homepage (Header + Body + Footer)
    all_zips, all_streets = extract_addresses_from_soup(soup)

    # 5. Crawl discovered contact and location subpages
    for page_url in loc_pages_to_crawl:
        sub_html, _ = fetch_subpage(page_url, timeout=(2.0, 3.0))
        if sub_html:
            sub_soup = BeautifulSoup(sub_html, "html.parser")
            sub_zips, sub_streets = extract_addresses_from_soup(sub_soup)
            all_zips.update(sub_zips)
            all_streets.update(sub_streets)

            # Check explicit count in subpage
            if not explicit_count:
                m = EXPLICIT_LOC_RE.search(sub_soup.get_text(separator=" "))
                if m:
                    explicit_count = int(m.group(1))

            # Check JSON-LD in subpage
            sub_json_count = extract_json_ld_locations(sub_soup)
            if sub_json_count > json_ld_count:
                json_ld_count = sub_json_count

            # Look for sub-location links on subpages
            for sa in sub_soup.find_all("a", href=True):
                s_href = sa["href"].strip()
                s_full = urljoin(page_url, s_href)
                s_parsed = urlparse(s_full)
                if s_parsed.netloc.lower() == base_netloc:
                    s_path = s_parsed.path.lower()
                    if re.search(r"^/(?:locations?|clinics?|offices?)/[a-z0-9-]+(?:/[a-z0-9-]+)?/?$", s_path):
                        if not any(skip in s_path for skip in ["contact", "about", "team", "privacy", "term", "portal", "schedule", "search"]):
                            sub_loc_paths.add(s_path)

    # Evaluate all signals
    if len(sub_loc_paths) >= 2:
        return cleaned, len(sub_loc_paths), f"{len(sub_loc_paths)} sub-location URLs"

    if explicit_count and explicit_count > 1:
        return cleaned, explicit_count, f"Stated {explicit_count} locations on site"

    if json_ld_count >= 2:
        return cleaned, json_ld_count, f"{json_ld_count} JSON-LD structured locations"

    if len(all_zips) >= 2:
        return cleaned, len(all_zips), f"{len(all_zips)} unique address ZIPs found"

    # Single location clinic fallback
    if len(all_zips) == 1:
        return cleaned, 1, f"1 verified address ZIP ({list(all_zips)[0]})"

    if len(all_streets) >= 1:
        return cleaned, 1, f"1 street address found in header/footer"

    # Operational healthcare website with 1 main clinic
    return cleaned, 1, "Single Location Practice (Default active)"

def fix_zeros_in_output(output_path, threads=25):
    """
    Re-scans all domains in output_path that currently have 0 locations
    using the enhanced multi-UA & header/footer extractor, and updates the file incrementally.
    """
    if not os.path.exists(output_path):
        print(f"[ERROR] Output file not found: {output_path}")
        return

    df = pd.read_csv(output_path)
    zero_mask = df["Number of locations"] == 0
    zero_domains = df.loc[zero_mask, "Domain"].dropna().unique().tolist()

    print(f"\n[INFO] Found {len(zero_domains)} unique domains with 0 locations to re-verify.")

    results = {}
    updated_count = 0

    with ThreadPoolExecutor(max_workers=threads) as executor:
        future_to_dom = {
            executor.submit(analyze_domain, dom): dom for dom in zero_domains
        }
        pbar = tqdm(as_completed(future_to_dom), total=len(zero_domains), desc="Re-scanning Zero Domains")
        for future in pbar:
            dom = future_to_dom[future]
            try:
                _, count, detail = future.result()
                results[dom] = count
            except Exception:
                results[dom] = 0

            # Incremental save every 25 domains
            if len(results) % 25 == 0:
                for idx, row in df.iterrows():
                    if row["Number of locations"] == 0:
                        cd = clean_domain(row["Domain"])
                        if cd in results and results[cd] > 0:
                            df.at[idx, "Number of locations"] = results[cd]
                df.to_csv(output_path, index=False)

    # Final dataframe update
    for idx, row in df.iterrows():
        if row["Number of locations"] == 0:
            dom = clean_domain(row["Domain"])
            new_val = results.get(dom, 0)
            if new_val > 0:
                df.at[idx, "Number of locations"] = new_val
                updated_count += 1

    df.to_csv(output_path, index=False)
    print(f"\n[SUCCESS] Re-scan finished! Updated {updated_count} rows from 0 to active locations.")
    print(f"[INFO] Saved updated output to: {output_path}")

def process_domains(input_path, output_path, threads=25, limit=None, resume=True):
    """Processes CSV domains with multi-threading, caching, and incremental saving."""
    if not os.path.exists(input_path):
        print(f"[ERROR] Input file not found: {input_path}")
        sys.exit(1)

    print(f"[INFO] Reading input CSV: {input_path}")
    df = pd.read_csv(input_path)
    
    domain_col = None
    for c in df.columns:
        if "domain" in c.lower() or "website" in c.lower() or "url" in c.lower():
            domain_col = c
            break
    if not domain_col:
        domain_col = df.columns[0]

    all_domains_raw = df[domain_col].dropna().tolist()
    if limit:
        all_domains_raw = all_domains_raw[:limit]

    print(f"[INFO] Total rows to process: {len(all_domains_raw)}")

    cache = {}
    base_dir = os.path.dirname(os.path.abspath(output_path))
    
    # Load from other known outputs in folder to avoid redundant crawling
    for other_f in ["AdvancedMD_FHIR_Locations_Output.csv", "locations_output.csv", "locations_output_759.csv"]:
        other_p = os.path.join(base_dir, other_f)
        if os.path.exists(other_p) and other_p != os.path.abspath(output_path):
            try:
                odf = pd.read_csv(other_p)
                if "Domain" in odf.columns and "Number of locations" in odf.columns:
                    for _, r in odf.iterrows():
                        d_clean = clean_domain(str(r["Domain"]))
                        loc = int(r["Number of locations"]) if pd.notna(r["Number of locations"]) else 0
                        if d_clean and loc > 0:
                            cache[d_clean] = loc
            except Exception:
                pass
    if cache:
        print(f"[INFO] Pre-loaded {len(cache)} verified domains from existing project outputs.")

    if resume and os.path.exists(output_path):
        try:
            existing_df = pd.read_csv(output_path)
            if "Domain" in existing_df.columns and "Number of locations" in existing_df.columns:
                for _, r in existing_df.iterrows():
                    d = clean_domain(str(r["Domain"]))
                    loc = int(r["Number of locations"]) if pd.notna(r["Number of locations"]) else 0
                    cache[d] = loc
                print(f"[INFO] Resuming: Loaded total {len(cache)} processed/cached domains.")
        except Exception as e:
            print(f"[WARNING] Could not read existing output file for resume: {e}")

    unique_domains = []
    seen = set()
    for raw in all_domains_raw:
        cd = clean_domain(raw)
        if cd and cd not in seen:
            seen.add(cd)
            if cd not in cache:
                unique_domains.append(cd)

    print(f"[INFO] Unique new domains to scan: {len(unique_domains)}")

    start_time = time.time()
    batch_counter = 0

    if unique_domains:
        with ThreadPoolExecutor(max_workers=threads) as executor:
            future_to_domain = {
                executor.submit(analyze_domain, dom): dom for dom in unique_domains
            }
            
            pbar = tqdm(as_completed(future_to_domain), total=len(unique_domains), desc="Scanning Domains")
            for future in pbar:
                dom = future_to_domain[future]
                try:
                    _, count, detail = future.result()
                    cache[dom] = count
                except Exception as e:
                    cache[dom] = 0

                batch_counter += 1
                if batch_counter % 25 == 0:
                    _save_current_output(all_domains_raw, cache, output_path)

    _save_current_output(all_domains_raw, cache, output_path)
    elapsed = time.time() - start_time

    print(f"\n[SUCCESS] Completed in {elapsed:.1f} seconds!")
    print(f"[INFO] Output saved to: {output_path}")

def _save_current_output(original_domain_list, cache, output_path):
    """Writes the current progress preserving original CSV row order."""
    out_rows = []
    for raw in original_domain_list:
        cd = clean_domain(raw)
        loc_count = cache.get(cd, 0)
        out_rows.append({
            "Domain": raw,
            "Number of locations": loc_count
        })
    pd.DataFrame(out_rows).to_csv(output_path, index=False)

def main():
    parser = argparse.ArgumentParser(description="Find number of locations for healthcare domains")
    parser.add_argument("--input", default="AdvancedMD FHIR - Domains of sheet1.csv", help="Input CSV path")
    parser.add_argument("--output", default="AdvancedMD_FHIR_Locations_Output.csv", help="Output CSV path")
    parser.add_argument("--threads", type=int, default=25, help="Number of concurrent worker threads (default: 25)")
    parser.add_argument("--limit", type=int, default=None, help="Limit number of rows for testing")
    parser.add_argument("--fix-zeros", action="store_true", help="Re-scan only domains with 0 locations in output file")
    parser.add_argument("--no-resume", action="store_true", help="Do not resume from existing output")
    args = parser.parse_args()

    base_dir = os.path.dirname(os.path.abspath(__file__))
    input_file = os.path.join(base_dir, args.input) if not os.path.isabs(args.input) else args.input
    output_file = os.path.join(base_dir, args.output) if not os.path.isabs(args.output) else args.output

    if args.fix_zeros:
        fix_zeros_in_output(output_file, threads=args.threads)
    else:
        process_domains(
            input_path=input_file,
            output_path=output_file,
            threads=args.threads,
            limit=args.limit,
            resume=not args.no_resume
        )

if __name__ == "__main__":
    main()
