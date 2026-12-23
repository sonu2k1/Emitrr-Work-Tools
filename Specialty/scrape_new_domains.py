#!/usr/bin/env python3
"""
Scrape homepage SEO metadata for new custom domains and cache them.
"""
import os
import sys
import json
import time
import socket
import urllib3
import requests
from bs4 import BeautifulSoup
from concurrent.futures import ThreadPoolExecutor, as_completed
import pandas as pd

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

BASE_DIR = "/Users/sonusingh/Emitrr-Works-Tools/Specialty"
INPUT_CSV = os.path.join(BASE_DIR, "Internal_Master_Data_Sheet_-_All_customers_(july).csv")
DOMAIN_CACHE_FILE = os.path.join(BASE_DIR, "domain_metadata_cache.json")

WEBMAIL = {
    'gmail.com', 'yahoo.com', 'hotmail.com', 'outlook.com', 'aol.com',
    'icloud.com', 'msn.com', 'comcast.net', 'sbcglobal.net', 'att.net',
    'verizon.net', 'live.com', 'me.com', 'mac.com', 'ymail.com', 'protonmail.com'
}

HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
}

def scrape_dom(dom):
    try:
        socket.gethostbyname(dom)
    except Exception:
        try:
            socket.gethostbyname(f"www.{dom}")
        except Exception:
            return dom, {'status': 'dead_dns', 'title': '', 'desc': '', 'snippet': ''}
    
    for proto in ['https', 'http']:
        for prefix in ['', 'www.']:
            test_url = f"{proto}://{prefix}{dom}"
            try:
                r = requests.get(test_url, headers=HEADERS, timeout=3.5, verify=False, allow_redirects=True)
                if r.status_code < 400 and r.text:
                    soup = BeautifulSoup(r.text, 'html.parser')
                    title = soup.title.string.strip() if soup.title and soup.title.string else ''
                    desc = ''
                    d_tag = soup.find('meta', attrs={'name': lambda x: x and x.lower() == 'description'}) or \
                            soup.find('meta', attrs={'property': 'og:description'})
                    if d_tag and d_tag.get('content'):
                        desc = d_tag['content'].strip()
                    for s in soup(['script', 'style', 'nav', 'footer', 'noscript']):
                        s.extract()
                    text = soup.get_text(separator=' ', strip=True)
                    snippet = ' '.join(text.split()[:200])
                    return dom, {'status': 'ok', 'title': title[:200], 'desc': desc[:300], 'snippet': snippet[:600]}
            except Exception:
                continue
    return dom, {'status': 'unreachable', 'title': '', 'desc': '', 'snippet': ''}

def main():
    print("Loading data and cache...")
    df = pd.read_csv(INPUT_CSV)
    df['Domain'] = df['Email'].astype(str).str.extract(r'@([a-zA-Z0-9.-]+)')[0].str.lower().fillna('')
    
    with open(DOMAIN_CACHE_FILE, "r", encoding="utf-8") as f:
        cache = json.load(f)
    print(f"Existing cached domains: {len(cache)}")

    domains_to_scrape = [d for d in df['Domain'].unique() if d and d not in WEBMAIL and d not in cache]
    print(f"New domains to scrape: {len(domains_to_scrape)}")

    if not domains_to_scrape:
        print("All domains already cached!")
        return

    t0 = time.time()
    completed = 0
    batch_size = 50

    with ThreadPoolExecutor(max_workers=35) as executor:
        future_to_dom = {executor.submit(scrape_dom, d): d for d in domains_to_scrape}
        for future in as_completed(future_to_dom):
            d, res = future.result()
            cache[d] = res
            completed += 1
            if completed % 100 == 0 or completed == len(domains_to_scrape):
                print(f"Progress: {completed}/{len(domains_to_scrape)} ({completed/len(domains_to_scrape)*100:.1f}%) in {time.time()-t0:.1f}s")
                with open(DOMAIN_CACHE_FILE, "w", encoding="utf-8") as f:
                    json.dump(cache, f, indent=2)

    with open(DOMAIN_CACHE_FILE, "w", encoding="utf-8") as f:
        json.dump(cache, f, indent=2)

    print(f"Finished scraping {len(domains_to_scrape)} domains in {time.time()-t0:.2f}s!")
    print(f"Total domains now cached: {len(cache)}")

if __name__ == "__main__":
    main()

