#!/usr/bin/env python3
import os
import json
import time
import re
import threading
import pandas as pd
import requests
from requests.adapters import HTTPAdapter
from concurrent.futures import ThreadPoolExecutor, as_completed

ENRICHED_CSV = "/Users/sonusingh/Emitrr-Works-Tools/NPI-IDiFInder/EclinicalWorks_FHIR_NPI_Enriched.csv"
OUT_JSON = "/Users/sonusingh/Emitrr-Works-Tools/Valentin-Search/nppes_ecw_extras.json"
THREAD_LOCAL = threading.local()

def get_sess():
    if not hasattr(THREAD_LOCAL, 's'):
        s = requests.Session()
        s.mount('https://', HTTPAdapter(pool_connections=4, pool_maxsize=4))
        THREAD_LOCAL.s = s
    return THREAD_LOCAL.s

def main():
    df = pd.read_csv(ENRICHED_CSV, low_memory=False)
    matched = df[df['Match Status'] == 'Matched']
    npis = matched['NPI ID'].dropna().astype(str).str.replace(r'\.0$', '', regex=True).str.strip().unique().tolist()

    cache = {}
    if os.path.exists(OUT_JSON):
        try:
            with open(OUT_JSON, 'r') as f:
                cache = json.load(f)
        except Exception:
            cache = {}

    rem = [n for n in npis if n not in cache and re.match(r'^\d{10}$', n)]
    print(f"Total matched NPIs: {len(npis)} | Cached: {len(cache)} | Remaining: {len(rem)}", flush=True)
    if not rem:
        return

    headers = {'User-Agent': 'EmitrrDomainEnricher/1.0'}

    def fetch_one(npi):
        sess = get_sess()
        for attempt in range(3):
            try:
                time.sleep(0.18)
                r = sess.get(f"https://npiregistry.cms.hhs.gov/api/?version=2.1&number={npi}", headers=headers, timeout=6)
                if r.status_code == 200:
                    res = r.json().get('results', [])
                    if not res:
                        return npi, {'endpoints': [], 'dbas': [], 'phones': []}
                    item = res[0]
                    eps = []
                    for e in item.get('endpoints', []):
                        ep = (e.get('endpoint') or '').strip()
                        if ep and ep not in eps:
                            eps.append(ep)
                    dbas = []
                    for o in item.get('other_names', []):
                        on = (o.get('organization_name') or '').strip()
                        if on and on.upper() != 'NONE' and on not in dbas:
                            dbas.append(on)
                    phones = []
                    for a in item.get('addresses', []):
                        ph = re.sub(r'\D', '', str(a.get('telephone_number') or ''))
                        if len(ph) == 11 and ph.startswith('1'):
                            ph = ph[1:]
                        if len(ph) == 10 and ph not in phones:
                            phones.append(ph)
                    return npi, {'endpoints': eps, 'dbas': dbas, 'phones': phones}
                elif r.status_code in (403, 429, 503):
                    time.sleep(2.5 * (attempt + 1))
            except Exception:
                time.sleep(0.4)
        return npi, None

    t0 = time.time()
    done = 0
    ep_hits = 0
    dba_hits = 0
    with ThreadPoolExecutor(max_workers=10) as ex:
        futures = {ex.submit(fetch_one, n): n for n in rem}
        for fut in as_completed(futures):
            npi, data = fut.result()
            done += 1
            if data is not None:
                cache[npi] = data
                if data['endpoints']:
                    ep_hits += 1
                if data['dbas']:
                    dba_hits += 1
            if done % 500 == 0 or done == len(rem):
                tmp_path = OUT_JSON + '.tmp'
                with open(tmp_path, 'w') as f:
                    json.dump(cache, f)
                os.replace(tmp_path, OUT_JSON)
                dt = time.time() - t0
                rate = done / max(0.1, dt)
                eta = (len(rem) - done) / max(0.1, rate)
                print(f"[{done:>5}/{len(rem)}] ({done/len(rem)*100:5.1f}%) | Endpoints: {ep_hits} | DBAs: {dba_hits} | ETA: {eta:.0f}s", flush=True)

    print(f"Done! Saved {len(cache)} NPIs to {OUT_JSON} in {time.time()-t0:.1f}s")

if __name__ == '__main__':
    main()

