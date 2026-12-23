import warnings
warnings.filterwarnings("ignore")

import csv
import json
import os
import sys
import time
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import threading
import requests
from requests.adapters import HTTPAdapter
from urllib3.util import Retry
from tqdm import tqdm

API_URL = "https://npiregistry.cms.hhs.gov/api/"

def get_session():
    session = requests.Session()
    retries = Retry(
        total=5,
        backoff_factor=1,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["GET"]
    )
    adapter = HTTPAdapter(max_retries=retries, pool_connections=100, pool_maxsize=100)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    session.headers.update({
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    })
    return session

rate_limit_lock = threading.Lock()
rate_limit_pause_until = 0

def fetch_npi_data(session, npi):
    global rate_limit_pause_until
    params = {
        "number": npi,
        "version": "2.1"
    }
    for attempt in range(15):
        now = time.time()
        if now < rate_limit_pause_until:
            time.sleep(rate_limit_pause_until - now + 1)

        try:
            resp = session.get(API_URL, params=params, timeout=15)
            if resp.status_code == 200:
                return resp.json()
            elif resp.status_code == 403 or resp.status_code == 429:
                with rate_limit_lock:
                    if time.time() >= rate_limit_pause_until:
                        rate_limit_pause_until = time.time() + 180
                        print(f"\n[Rate Limit {resp.status_code}] CloudFront throttled. Pausing all workers for 3 minutes to cooldown...")
                time.sleep(5)
                continue
            else:
                return None
        except Exception:
            time.sleep(2)
            continue
    return None

def process_npi(session, npi):
    data = fetch_npi_data(session, npi)
    if not data or not data.get("results"):
        return [{"npi": npi, "provider_name": "", "endpoint": "", "endpoint_type": "", "endpoint_desc": "", "use": "", "content_type": "", "affiliation": "", "location": "", "status": "Not Found / Error"}]
    
    result = data["results"][0]
    
    # Provider name
    basic = result.get("basic", {})
    if basic.get("organization_name"):
        provider_name = basic.get("organization_name")
    else:
        first = basic.get("first_name", "")
        last = basic.get("last_name", "")
        provider_name = f"{first} {last}".strip()

    endpoints = result.get("endpoints", [])
    
    if not endpoints:
        return [{
            "npi": npi,
            "provider_name": provider_name,
            "endpoint": "",
            "endpoint_type": "",
            "endpoint_desc": "",
            "use": "",
            "content_type": "",
            "affiliation": "",
            "location": "",
            "status": "No Endpoint"
        }]

    rows = []
    for ep in endpoints:
        endpoint_val = ep.get("endpoint", "").strip()
        endpoint_type = ep.get("endpointTypeDescription") or ep.get("endpointType", "")
        endpoint_desc = ep.get("endpointDescription", "")
        use_desc = ep.get("useDescription") or ep.get("use", "")
        content_type = ep.get("contentTypeDescription") or ep.get("contentType", "")
        affiliation = ep.get("affiliation", "")
        
        # Build location
        addr_parts = [
            ep.get("address_1", ""),
            ep.get("address_2", ""),
            ep.get("city", ""),
            ep.get("state", ""),
            ep.get("postal_code", ""),
            ep.get("country_name", "")
        ]
        location = ", ".join([p.strip() for p in addr_parts if p and p.strip()])

        rows.append({
            "npi": npi,
            "provider_name": provider_name,
            "endpoint": endpoint_val,
            "endpoint_type": endpoint_type,
            "endpoint_desc": endpoint_desc,
            "use": use_desc,
            "content_type": content_type,
            "affiliation": affiliation,
            "location": location,
            "status": "Found"
        })
    return rows

def main():
    parser = argparse.ArgumentParser(description="Scrape Health Information Exchange endpoints from NPPES registry for given NPIs.")
    parser.add_argument("--input", default="family practice -cms data - Sheet3.csv", help="Input CSV file path containing NPIs")
    parser.add_argument("--output", default="npi_endpoints_output.csv", help="Output CSV file path")
    parser.add_argument("--emails-output", default=None, help="Optional separate CSV file path to save found emails only")
    parser.add_argument("--workers", type=int, default=10, help="Number of concurrent threads (default: 10)")
    parser.add_argument("--limit", type=int, default=None, help="Limit number of unique NPIs to process (for testing)")
    parser.add_argument("--only-found", action="store_true", help="Only save rows that have an endpoint")
    args = parser.parse_args()

    input_file = args.input
    output_file = args.output
    emails_file = args.emails_output

    if not os.path.exists(input_file):
        print(f"Error: Input file '{input_file}' not found.")
        sys.exit(1)

    print(f"Reading NPIs from '{input_file}'...")
    all_npis = []
    with open(input_file, mode="r", encoding="utf-8-sig") as f:
        reader = csv.reader(f)
        header = next(reader, None)
        for row in reader:
            if row and row[0].strip():
                all_npis.append(row[0].strip())

    total_rows = len(all_npis)
    unique_npis = list(dict.fromkeys(all_npis)) # Preserves order while deduping
    print(f"Total rows in CSV: {total_rows}")
    print(f"Unique NPIs to process: {len(unique_npis)}")

    # Check for resume support
    processed_npis = set()
    file_exists = os.path.exists(output_file)
    if file_exists:
        try:
            with open(output_file, mode="r", encoding="utf-8") as f:
                reader = csv.DictReader(f)
                for row in reader:
                    if "NPI" in row and row["NPI"]:
                        processed_npis.add(row["NPI"].strip())
            print(f"Resuming: Found {len(processed_npis)} unique NPIs already processed in '{output_file}'.")
        except Exception as e:
            print(f"Warning: Could not read existing output file ({e}). Starting fresh.")
            processed_npis = set()

    npis_to_process = [npi for npi in unique_npis if npi not in processed_npis]
    if args.limit:
        npis_to_process = npis_to_process[:args.limit]
        print(f"Limit applied: processing next {len(npis_to_process)} NPIs.")

    print(f"Remaining NPIs to process: {len(npis_to_process)}")

    if not npis_to_process:
        print("All NPIs have already been processed! Nothing to do.")
        return

    csv_headers = [
        "NPI",
        "Provider Name",
        "Endpoint",
        "Endpoint Type",
        "Endpoint Description",
        "Use",
        "Content Type",
        "Affiliation",
        "Endpoint Location",
        "Status"
    ]

    email_headers = [
        "NPI",
        "Provider Name",
        "Email",
        "Endpoint Type",
        "Endpoint Description",
        "Use",
        "Affiliation",
        "Endpoint Location"
    ]

    write_lock = threading.Lock()
    mode = "a" if file_exists else "w"
    
    emails_f = None
    emails_writer = None
    if emails_file:
        emails_file_exists = os.path.exists(emails_file)
        emails_mode = "a" if emails_file_exists else "w"
        emails_f = open(emails_file, mode=emails_mode, newline="", encoding="utf-8")
        emails_writer = csv.writer(emails_f)
        if not emails_file_exists or os.path.getsize(emails_file) == 0:
            emails_writer.writerow(email_headers)
            emails_f.flush()

    try:
        with open(output_file, mode=mode, newline="", encoding="utf-8") as out_f:
            writer = csv.writer(out_f)
            if not file_exists or os.path.getsize(output_file) == 0:
                writer.writerow(csv_headers)
                out_f.flush()

            session = get_session()
            found_endpoints_count = 0
            found_emails_count = 0

            with ThreadPoolExecutor(max_workers=args.workers) as executor:
                future_to_npi = {executor.submit(process_npi, session, npi): npi for npi in npis_to_process}
                
                pbar = tqdm(as_completed(future_to_npi), total=len(npis_to_process), desc="Scraping Endpoints", unit="NPI")
                for future in pbar:
                    npi = future_to_npi[future]
                    try:
                        rows = future.result()
                        with write_lock:
                            for r in rows:
                                if args.only_found and not r["endpoint"]:
                                    continue
                                if r["endpoint"]:
                                    found_endpoints_count += 1
                                    # Check if endpoint is email / Direct Address
                                    is_email = "@" in r["endpoint"] and not r["endpoint"].lower().startswith("http")
                                    if is_email:
                                        found_emails_count += 1
                                        if emails_writer:
                                            emails_writer.writerow([
                                                r["npi"],
                                                r["provider_name"],
                                                r["endpoint"],
                                                r["endpoint_type"],
                                                r["endpoint_desc"],
                                                r["use"],
                                                r["affiliation"],
                                                r["location"]
                                            ])
                                            emails_f.flush()

                                writer.writerow([
                                    r["npi"],
                                    r["provider_name"],
                                    r["endpoint"],
                                    r["endpoint_type"],
                                    r["endpoint_desc"],
                                    r["use"],
                                    r["content_type"],
                                    r["affiliation"],
                                    r["location"],
                                    r["status"]
                                ])
                            out_f.flush()
                    except Exception as e:
                        # write error row
                        with write_lock:
                            writer.writerow([npi, "", "", "", "", "", "", "", "", f"Exception: {str(e)}"])
                            out_f.flush()

                    pbar.set_postfix(endpoints=found_endpoints_count, emails=found_emails_count)

        print(f"\nDone! Endpoints saved in '{output_file}'. Found {found_endpoints_count} endpoints ({found_emails_count} emails).")
        if emails_file:
            print(f"Filtered emails saved in '{emails_file}'.")
    finally:
        if emails_f:
            emails_f.close()

if __name__ == "__main__":
    main()
