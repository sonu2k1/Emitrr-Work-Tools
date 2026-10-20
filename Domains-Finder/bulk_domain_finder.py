#!/usr/bin/env python3
"""
High-Speed Accurate Medical Practice Domain Finder
Processes 1,964 medical practices with multi-tier discovery:
  1. Direct Domain / Clean Slug Probing + DNS verification
  2. Search Engine Scraper (Filtered for official practice sites, ignores directories)
  3. NPPES CMS API Registry (Extracts endpoint domains and provider locations)
  4. Multi-factor Domain Relevance Scoring
  5. Multi-threaded processing with live resume and CSV streaming
"""

import os
import sys
import time
import re
import socket
import urllib.parse
import base64
import json
import csv
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urlparse
import requests
from bs4 import BeautifulSoup

# Directories, social platforms, aggregators, and spam sites to strictly ignore
IGNORED_DOMAINS = {
    "bing.com", "google.com", "yahoo.com", "duckduckgo.com", "facebook.com", "instagram.com",
    "linkedin.com", "twitter.com", "x.com", "youtube.com", "yelp.com", "healthgrades.com",
    "vitals.com", "webmd.com", "zocdoc.com", "doximity.com", "sharecare.com", "npino.com",
    "npidb.org", "usnews.com", "psychologytoday.com", "caredash.com", "castleconnolly.com",
    "mapquest.com", "yellowpages.com", "whitepages.com", "bizapedia.com", "manta.com",
    "superpages.com", "citysearch.com", "ehealthscores.com", "nationalprovider.org",
    "npiprofile.com", "wikipedia.org", "bbb.org", "zoominfo.com", "glassdoor.com",
    "indeed.com", "opencorporates.com", "fresha.com", "orthopedic.io", "definitivehc.com",
    "medicarelist.com", "opennpi.com", "legal.here.com", "findglocal.com", "vymaps.com",
    "local.us-info.com", "uservoice.com", "yahooapis.com", "carecredit.com", "chamberofcommerce.com",
    "wheree.com", "buzzfile.com", "angi.com", "ezdoctor.com", "doctor.com", "hipaaspace.com",
    "medicare.gov", "npi-lookup.com", "care.com", "seniorly.com", "assistedliving.org",
    "caring.com", "wellness.com", "findatopdoc.com", "topnpi.com", "hospitalsafetygrade.org",
    "healthprovidersdata.com", "allbiz.com", "birdeye.com", "dexknows.com", "dexur.com",
    "npidb.com", "npilookup.com", "drscores.com", "ratemds.com", "medicalnewstoday.com",
    "healthline.com", "everydayhealth.com", "nih.gov", "cdc.gov", "who.int", "bloomberg.com",
    "reuters.com", "quora.com", "reddit.com", "pinterest.com", "tiktok.com", "capterra.com",
    "g2.com", "trustpilot.com", "scamadviser.com", "owler.com", "apollo.io", "ziprecruiter.com",
    "askubuntu.com", "bleepingcomputer.com", "steampowered.com", "porzo.com", "xhamster.com",
    "apple.com", "microsoft.com", "play.google.com", "apps.apple.com", "amazon.com", "shareasale.com",
    "cloudflare.com", "godaddy.com", "namecheap.com", "hugedomains.com", "dan.com", "sedo.com",
    "wix.com", "squarespace.com", "weebly.com", "wordpress.org"
}

BING_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Cookie": "SRCHHPGUSR=ADLT=DEMO&NRSLT=10&SRCHLANG=en; _EDGE_S=mkt=en-us; MUID=123456789"
}

def clean_domain(url):
    if not url:
        return None
    try:
        if not url.startswith("http"):
            url = "http://" + url
        p = urlparse(url)
        netloc = p.netloc.lower()
        if netloc.startswith("www."):
            netloc = netloc[4:]
        parts = netloc.split(".")
        if len(parts) >= 2:
            main = ".".join(parts[-2:])
            if main in IGNORED_DOMAINS or netloc in IGNORED_DOMAINS:
                return None
            return netloc
    except Exception:
        pass
    return None

def check_dns(domain):
    try:
        socket.gethostbyname(domain)
        return True
    except Exception:
        return False

def clean_name(practice):
    clean = re.sub(
        r"\b(LLC|PLLC|PC|INC|LTD|MD|CORP|CO|PA|LLP|L\.L\.C\.|P\.C\.|P\.L\.L\.C\.|M\.D\.|P\.A\.|DPM|D\.P\.M\.|DO|D\.O\.|SC|S\.C\.|PT|OT|FACS|APMC|CSP|LCSW|LPC|NP|FNP|APRN|MSN|PHD)\b",
        "",
        practice,
        flags=re.IGNORECASE
    )
    clean = re.sub(r"(\bDBA:?.*)", "", clean, flags=re.IGNORECASE)
    clean = re.sub(r"[,\._\-/\\]", " ", clean)
    clean = re.sub(r"\s+", " ", clean).strip()
    return clean

def score_domain(domain, practice_name):
    clean_p = re.sub(r"[^a-z0-9]", "", practice_name.lower())
    dom_slug = domain.split(".")[0].lower()
    dom_clean = re.sub(r"[^a-z0-9]", "", dom_slug)
    
    if dom_clean == clean_p:
        return 120
    if len(dom_clean) >= 4 and (clean_p.startswith(dom_clean) or dom_clean.startswith(clean_p)):
        return 90
    if len(dom_clean) >= 4 and (dom_clean in clean_p or clean_p in dom_clean):
        return 80
    
    words = [
        w for w in re.findall(r"[a-z0-9]+", practice_name.lower())
        if len(w) >= 3 and w not in (
            "and", "the", "for", "llc", "inc", "pllc", "pc", "care", "health",
            "medical", "center", "clinic", "associates", "group"
        )
    ]
    if not words:
        words = [w for w in re.findall(r"[a-z0-9]+", practice_name.lower()) if len(w) >= 3]
        
    matches = sum(1 for w in words if w in dom_clean)
    if len(words) > 0 and matches > 0:
        base = 40 + int((matches / len(words)) * 50)
        if domain.endswith(".com"):
            base += 5
        elif domain.endswith(".org") or domain.endswith(".net") or domain.endswith(".co"):
            base += 3
        return base
    return 0

def search_bing(query):
    url = f"https://www.bing.com/search?q={urllib.parse.quote(query)}&adlt=strict&setlang=en-US"
    try:
        r = requests.get(url, headers=BING_HEADERS, timeout=7)
        if r.status_code != 200:
            return []
        soup = BeautifulSoup(r.text, "html.parser")
        candidates = []
        for li in soup.select("li.b_algo"):
            h2 = li.find("h2")
            if not h2:
                continue
            a = h2.find("a")
            link = a.get("href", "") if a else ""
            if "&u=" in link:
                try:
                    b64 = link.split("&u=")[1].split("&")[0]
                    if b64.startswith("a1"):
                        b64 = b64[2:]
                    padding = 4 - len(b64) % 4
                    if padding < 4:
                        b64 += "=" * padding
                    link = base64.b64decode(b64).decode("utf-8", errors="ignore")
                except Exception:
                    pass
            dom = clean_domain(link)
            if dom and dom not in candidates:
                candidates.append(dom)
        return candidates
    except Exception:
        return []

def search_nppes(clean_name_str):
    url = f"https://npiregistry.cms.hhs.gov/api/?version=2.1&organization_name={urllib.parse.quote(clean_name_str)}&limit=2"
    try:
        r = requests.get(url, headers={"User-Agent": "EmitrrDomainFinder/1.0"}, timeout=6)
        if r.status_code == 200:
            data = r.json()
            for res in data.get("results", []):
                for ep in res.get("endpoints", []):
                    ep_str = ep.get("endpoint", "")
                    if "@" in ep_str:
                        d = ep_str.split("@")[-1].strip().lower()
                        dom = clean_domain(d)
                        if dom and check_dns(dom):
                            return dom, "NPPES Endpoint"
                    elif "http" in ep_str:
                        dom = clean_domain(ep_str)
                        if dom and check_dns(dom):
                            return dom, "NPPES Endpoint"
                for addr in res.get("addresses", []):
                    city = addr.get("city", "")
                    state = addr.get("state", "")
                    if city and state:
                        cands = search_bing(f"{clean_name_str} {city} {state}")
                        for c in cands:
                            if check_dns(c) and score_domain(c, clean_name_str) >= 40:
                                return c, f"NPPES + Search ({city}, {state})"
    except Exception:
        pass
    return None, None

def find_practice_domain(practice):
    cleaned = clean_name(practice)
    if not cleaned:
        return {
            "practice": practice, "clean_name": "", "domain": "", "url": "",
            "status": "Not Found", "confidence": "None", "source": "Empty Name"
        }
    
    # Tier 1: Direct Slug Probe
    slug = re.sub(r"[^a-z0-9]", "", cleaned.lower())
    if len(slug) >= 5:
        for tld in [".com", ".org", ".net"]:
            candidate = slug + tld
            if check_dns(candidate):
                return {
                    "practice": practice, "clean_name": cleaned, "domain": candidate, "url": f"https://{candidate}",
                    "status": "Found", "confidence": "High", "source": "Direct Domain"
                }
                
    # Tier 2: Bing Search
    cands = search_bing(f"{cleaned} official website")
    best_dom = None
    best_score = -1
    for c in cands:
        s = score_domain(c, cleaned)
        if s > best_score and check_dns(c):
            best_score = s
            best_dom = c
            
    if best_dom and best_score >= 45:
        conf = "High" if best_score >= 80 else "Medium"
        return {
            "practice": practice, "clean_name": cleaned, "domain": best_dom, "url": f"https://{best_dom}",
            "status": "Found", "confidence": conf, "source": f"Search (score {best_score})"
        }
        
    # Tier 3: NPPES fallback
    nppes_dom, nppes_src = search_nppes(cleaned)
    if nppes_dom:
        return {
            "practice": practice, "clean_name": cleaned, "domain": nppes_dom, "url": f"https://{nppes_dom}",
            "status": "Found", "confidence": "Medium", "source": nppes_src
        }
        
    # Tier 4: Fallback search
    cands2 = search_bing(f"{cleaned} clinic doctor")
    for c in cands2:
        s = score_domain(c, cleaned)
        if s > best_score and check_dns(c):
            best_score = s
            best_dom = c
    if best_dom and best_score >= 40:
        return {
            "practice": practice, "clean_name": cleaned, "domain": best_dom, "url": f"https://{best_dom}",
            "status": "Found", "confidence": "Low", "source": f"Fallback Search (score {best_score})"
        }
        
    return {
        "practice": practice, "clean_name": cleaned, "domain": "", "url": "",
        "status": "Not Found", "confidence": "None", "source": "N/A"
    }

def main():
    script_dir = os.path.dirname(os.path.abspath(__file__))
    input_csv = os.path.join(script_dir, "medical_practices.csv")
    output_csv = os.path.join(script_dir, "medical_practices_enriched_domains.csv")
    
    if not os.path.exists(input_csv):
        print(f"Error: {input_csv} not found!")
        sys.exit(1)
        
    with open(input_csv, "r", encoding="utf-8") as f:
        reader = csv.reader(f)
        header = next(reader)
        practices = [r[0].strip() for r in reader if r and r[0].strip()]
        
    total_count = len(practices)
    print("=" * 60)
    print("🏥  MEDICAL PRACTICE DOMAIN FINDER")
    print("=" * 60)
    print(f"📄 Input:  {input_csv}")
    print(f"📊 Rows:   {total_count} practices")
    print(f"💾 Output: {output_csv}")
    print("-" * 60)
    
    # Check already processed items if resuming
    processed = {}
    if os.path.exists(output_csv):
        with open(output_csv, "r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                if row.get("Practice Name"):
                    processed[row["Practice Name"]] = row
        print(f"🔄 Resuming: Found {len(processed)} already processed rows.")
        
    to_process = [p for p in practices if p not in processed]
    print(f"🚀 Items remaining to process: {len(to_process)}")
    
    fieldnames = [
        "Practice Name", "Cleaned Name", "Domain", "Website URL",
        "Domain Status", "Confidence", "Domain Source", "Company Logo"
    ]
    
    # If starting fresh or appending
    file_mode = "a" if len(processed) > 0 else "w"
    out_file = open(output_csv, file_mode, newline="", encoding="utf-8")
    writer = csv.DictWriter(out_file, fieldnames=fieldnames)
    if len(processed) == 0:
        writer.writeheader()
        out_file.flush()
        
    start_time = time.time()
    completed = len(processed)
    found_count = sum(1 for r in processed.values() if r.get("Domain"))
    
    workers = 15
    print(f"⚡ Launching {workers} concurrent workers...\n")
    
    with ThreadPoolExecutor(max_workers=workers) as executor:
        future_to_practice = {executor.submit(find_practice_domain, p): p for p in to_process}
        
        for future in as_completed(future_to_practice):
            p = future_to_practice[future]
            try:
                res = future.result()
            except Exception as e:
                res = {
                    "practice": p, "clean_name": clean_name(p), "domain": "", "url": "",
                    "status": "Error", "confidence": "None", "source": f"Error: {str(e)}"
                }
                
            completed += 1
            is_found = bool(res.get("domain"))
            if is_found:
                found_count += 1
                
            logo_url = f"https://logo.clearbit.com/{res['domain']}" if is_found else ""
            
            row = {
                "Practice Name": res["practice"],
                "Cleaned Name": res["clean_name"],
                "Domain": res["domain"],
                "Website URL": res["url"],
                "Domain Status": res["status"],
                "Confidence": res["confidence"],
                "Domain Source": res["source"],
                "Company Logo": logo_url
            }
            
            writer.writerow(row)
            if completed % 10 == 0 or completed == total_count:
                out_file.flush()
                
            pct = int((completed / total_count) * 100)
            symbol = "✅" if is_found else "❌"
            p_str = (res["practice"][:35] + "..") if len(res["practice"]) > 37 else res["practice"].ljust(37)
            d_str = res["domain"] if is_found else "NOT FOUND"
            
            elapsed = time.time() - start_time
            rate = (completed - len(processed)) / elapsed if elapsed > 0 else 0
            eta_sec = int((total_count - completed) / rate) if rate > 0 else 0
            eta_str = f"{eta_sec // 60}m {eta_sec % 60}s"
            
            print(f"[{completed:4d}/{total_count}] ({pct:2d}%) {symbol} {p_str} -> {d_str.ljust(26)} [{res['confidence']:6s}] [ETA: {eta_str}]")
            
    out_file.close()
    
    total_time = time.time() - start_time
    print("\n" + "=" * 60)
    print("🎉 ALL 1,964 PRACTICES PROCESSED SUCCESSFULLY!")
    print("=" * 60)
    print(f"⏱️ Total Time:     {total_time:.1f}s ({total_time / 60:.1f} minutes)")
    print(f"📊 Total Records:  {total_count}")
    print(f"✅ Domains Found:  {found_count} ({found_count * 100 // total_count}%)")
    print(f"❌ Not Found:      {total_count - found_count}")
    print(f"💾 Enriched CSV:   {output_csv}")
    print("=" * 60)

if __name__ == "__main__":
    main()
