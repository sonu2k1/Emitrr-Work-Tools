#!/usr/bin/env python3
"""
High-Speed Precision Valentin Domain Scraper for EclinicalWorks FHIR Dataset (18,173 records)
Pipeline:
  0A. CMS NPPES Official Endpoints & DBAs (from pre-fetched nppes_ecw_extras.json)
  0B. Workspace & Specialty Verified Caches (by Name, NPI, Phone)
  1.  Expanded Smart-Slug & Medical-Abbreviation Probe (TCP fast-fail + 4.0s HTTP + footer-safe Location Verification)
  2.  Strict Unlocated Multi-Word Medical Probe (Zero solo-doctor / zero generic false positives)
  3.  Clean Clearbit Autocomplete & Valentin Localized Google Suggest (UULE)
"""

import sys
import os
import re
import json
import glob
import time
import base64
import socket
import subprocess
import argparse
import threading
import warnings
import urllib.parse
from urllib.parse import urlparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import requests
from requests.adapters import HTTPAdapter
from bs4 import BeautifulSoup
import pandas as pd

warnings.filterwarnings('ignore')

INPUT_CSV = "/Users/sonusingh/Emitrr-Works-Tools/Valentin-Search/input_ecw_domains.csv"
SHEET2_CSV = "/Users/sonusingh/Emitrr-Works-Tools/NPI-IDiFInder/EclinicalWorks FHIR-  copy - Sheet2.csv"
ENRICHED_CSV = "/Users/sonusingh/Emitrr-Works-Tools/NPI-IDiFInder/EclinicalWorks_FHIR_NPI_Enriched.csv"
NPPES_EXTRAS_JSON = "/Users/sonusingh/Emitrr-Works-Tools/Valentin-Search/nppes_ecw_extras.json"
OUTPUT_CSV = "/Users/sonusingh/Emitrr-Works-Tools/Valentin-Search/output_ecw_domains.csv"
OUTPUT_FOUND_CSV = "/Users/sonusingh/Emitrr-Works-Tools/Valentin-Search/output_ecw_domains_found_only.csv"
CHECKPOINT_CSV = "/Users/sonusingh/Emitrr-Works-Tools/Valentin-Search/.ecw_domains_checkpoint.csv"

US_STATE_MAP = {
    'ALABAMA': 'AL', 'ALASKA': 'AK', 'ARIZONA': 'AZ', 'ARKANSAS': 'AR', 'CALIFORNIA': 'CA',
    'COLORADO': 'CO', 'CONNECTICUT': 'CT', 'DELAWARE': 'DE', 'DISTRICT OF COLUMBIA': 'DC',
    'FLORIDA': 'FL', 'GEORGIA': 'GA', 'HAWAII': 'HI', 'IDAHO': 'ID', 'ILLINOIS': 'IL',
    'INDIANA': 'IN', 'IOWA': 'IA', 'KANSAS': 'KS', 'KENTUCKY': 'KY', 'LOUISIANA': 'LA',
    'MAINE': 'ME', 'MARYLAND': 'MD', 'MASSACHUSETTS': 'MA', 'MICHIGAN': 'MI', 'MINNESOTA': 'MN',
    'MISSISSIPPI': 'MS', 'MISSOURI': 'MO', 'MONTANA': 'MT', 'NEBRASKA': 'NE', 'NEVADA': 'NV',
    'NEW HAMPSHIRE': 'NH', 'NEW JERSEY': 'NJ', 'NEW MEXICO': 'NM', 'NEW YORK': 'NY',
    'NORTH CAROLINA': 'NC', 'NORTH DAKOTA': 'ND', 'OHIO': 'OH', 'OKLAHOMA': 'OK', 'OREGON': 'OR',
    'PENNSYLVANIA': 'PA', 'RHODE ISLAND': 'RI', 'SOUTH CAROLINA': 'SC', 'SOUTH DAKOTA': 'SD',
    'TENNESSEE': 'TN', 'TEXAS': 'TX', 'UTAH': 'UT', 'VERMONT': 'VT', 'VIRGINIA': 'VA',
    'WASHINGTON': 'WA', 'WEST VIRGINIA': 'WV', 'WISCONSIN': 'WI', 'WYOMING': 'WY',
    'PUERTO RICO': 'PR'
}
US_STATE_ABBRS = set(US_STATE_MAP.values())
ABBR_TO_STATE = {v: k for k, v in US_STATE_MAP.items()}

ALLOWED_TLDS = {
    'com', 'org', 'net', 'us', 'ca', 'co', 'info', 'biz', 'clinic', 'health',
    'care', 'med', 'md', 'dental', 'vision', 'center', 'group', 'nyc', 'miami', 'la',
    'edu', 'gov', 'on.ca', 'qc.ca', 'bc.ca', 'ab.ca', 'mb.ca', 'sk.ca', 'ns.ca', 'gc.ca'
}

IGNORED_DOMAINS = {
    'linkedin.com', 'facebook.com', 'instagram.com', 'twitter.com', 'x.com',
    'youtube.com', 'pinterest.com', 'tiktok.com', 'threads.net', 'reddit.com',
    'quora.com', 'google.com', 'google.ca', 'goo.gl', 'share.google', 'yahoo.com', 'bing.com',
    'duckduckgo.com', 'wikipedia.org', 'wikimedia.org', 'yelp.com', 'yelp.ca',
    'yellowpages.com', 'yellowpages.ca', 'whitepages.com', 'mapquest.com',
    'bbb.org', 'dnb.com', 'bloomberg.com', 'reuters.com', 'crunchbase.com',
    'glassdoor.com', 'indeed.com', 'zoominfo.com', 'apollo.io', 'owler.com',
    'pitchbook.com', 'trustpilot.com', 'sec.gov', 'opencorporates.com', 'bizapedia.com',
    'chamberofcommerce.com', 'manta.com', 'superpages.com', 'citysearch.com',
    'localdatabase.com', 'foursquare.com', 'patch.com', 'merchantcircle.com',
    'ezlocal.com', 'alignable.com', 'nextdoor.com', 'loc8nearme.com', 'cybo.com',
    'opendi.us', 'allpages.com', 'hotfrog.com', 'brownbook.net', 'showmelocal.com',
    'healthgrades.com', 'zocdoc.com', 'vitals.com', 'doximity.com', 'webmd.com',
    'sharecare.com', 'ratemds.com', 'opencare.com', '1800dentist.com',
    'drchrono.com', 'castleconnolly.com', 'wellness.com', 'threebestrated.ca', 'threebestrated.com',
    'psychologytoday.com', 'allaboutvision.com', 'oracle.com', 'younglife.org',
    'michiana.younglife.org', 'github.com', 'apple.com', 'microsoft.com',
    'npino.com', 'npiprofile.com', 'npidb.org', 'topnpi.com', 'hipaspace.com', 'hipaaspace.com',
    'ourhealthnetwork.com', 'doctorapex.com', 'medicarelist.com', 'findatopdoc.com',
    'usnews.com', 'caredash.com', 'docspot.com', 'medifind.com', 'solvhealth.com',
    'providers.com', 'healthcare4ppl.com', 'caremark.com', 'urologytimes.com',
    'cms.gov', 'hhs.gov', 'medicare.gov', 'nih.gov', 'cdc.gov',
    'waze.com', 'apple.co', 'bit.ly', 'tinyurl.com', 'linktr.ee', 'godaddy.com',
    'hugedomains.com', 'dan.com', 'sedo.com', 'afternic.com', 'squarespace.com', 'wix.com',
    'gmail.com', 'hotmail.com', 'aol.com', 'outlook.com', 'icloud.com', 'me.com',
    'comcast.net', 'verizon.net', 'att.net', 'sbcglobal.net', 'live.com', 'msn.com',
    'medalliesdirect.net', 'directmdemail.com', 'midasplus.com', 'surescripts.com',
    'kno2fy.com', 'kno2.com', 'max.md', 'phimail.com', 'datafied.com', 'eclinicalworks.com',
    'athenahealth.com', 'nextgen.com', 'cerner.com', 'epic.com'
}

PARKED_IPS = {
    '0.0.0.0', '127.0.0.1', '198.54.117.211', '198.54.117.212', '198.54.117.213',
    '198.54.117.214', '198.54.117.215', '198.54.117.216', '34.102.136.180',
    '64.190.63.111', '64.190.63.222', '199.59.243.225', '208.91.197.27', '208.91.197.132'
}

GENERIC_DOMAINS = {
    'google.com', 'microsoft.com', 'apple.com', 'amazon.com', 'health.com',
    'care.com', 'medicine.com', 'clinic.com', 'center.com', 'group.com',
    'hospital.com', 'medical.com', 'therapy.com', 'wellness.com', 'doctor.com',
    'specialists.com', 'linkedin.com', 'facebook.com', 'yelp.com', 'yellowpages.com',
    'wikipedia.org', 'webmd.com', 'healthgrades.com', 'vitals.com', 'doximity.com',
    'zocdoc.com', 'dan.com', 'sedo.com', 'hugedomains.com', 'godaddy.com', 'oracle.com',
    'pediatrics.com', 'urgentcare.com', 'recovery.com', 'healthwellness.com', 'firstchoice.com',
    'chroniccaremanagement.com', 'medicalconsulting.com', 'doctor.org', 'pediatric.com',
    'primarycare.com', 'familymedicine.com', 'familycare.com', 'internalmedicine.com',
    'cardiology.com', 'dermatology.com', 'neurology.com', 'urology.com', 'podiatry.com',
    'orthopedics.com', 'ophthalmology.com', 'optometry.com', 'psychiatry.com', 'obgyn.com',
    'painmanagement.com', 'rehab.com', 'doctors.com', 'physicians.com', 'practice.com',
    'doctorofcredit.com', '12thstreet.net', 'painandspine.com', '10611.com', '6thave.com',
    'aaron.com', 'aaron.org', 'aaplus.com', 'aaplus.org', 'abbas.com', 'abbas.org',
    'healthcare.com', 'healthcare.org', 'womenshealth.com', 'abckids.com', 'abckids.org'
}

GENERIC_SLUGS = {
    'pediatrics', 'pediatric', 'healthcare', 'health', 'wellness', 'medicine', 'medical',
    'clinic', 'clinics', 'care', 'doctor', 'doctors', 'recovery', 'urgentcare', 'hospital',
    'therapy', 'specialists', 'associates', 'institute', 'center', 'centers', 'group',
    'solutions', 'services', 'partners', 'firstchoice', 'healthwellness', 'office', 'offices',
    'familymedicine', 'familypractice', 'chroniccaremanagement', 'medicalconsulting',
    'womenshealth', 'sportsmed', 'rehab', 'rehabilitation', 'surgery', 'surgical', 'eyecare',
    'dermatology', 'urology', 'cardiology', 'orthopedics', 'orthopedic', 'chiro',
    'family', 'primary', 'primarycare', 'priority', 'practice', 'consulting', 'management',
    'internalmedicine', 'obgyn', 'podiatry', 'neurology', 'psychiatry', 'behavioralhealth',
    'gastroenterology', 'endocrinology', 'pulmonary', 'sleep', 'oncology', 'allergy',
    'pain', 'spine', 'vision', 'dental', 'physicians', 'integrated', 'comprehensive',
    'advanced', 'premier', 'complete', 'total', 'unified', 'community', 'regional',
    'professional', 'southwest', 'northwest', 'southeast', 'northeast', 'midwest',
    'southern', 'northern', 'eastern', 'western', 'central', 'coastal', 'metro',
    'metrohealth', 'valley', 'heart', 'vascular', 'kidney', 'mobile', 'virtual',
    'west', 'east', 'north', 'south', '12thstreet', 'firstpriority', '1stpriority',
    '1stchoice', 'aaron', 'aaronj', 'aaplus', 'abbas', '6thave', '10611', 'womens', 'abckids'
}

SECOND_LEVEL_TLDS = {
    'co.uk', 'org.uk', 'co.in', 'net.in', 'com.au', 'net.au', 'com.br',
    'gc.ca', 'on.ca', 'qc.ca', 'bc.ca', 'ab.ca', 'mb.ca', 'sk.ca', 'ns.ca'
}

HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36',
    'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8',
    'Accept-Language': 'en-US,en;q=0.9'
}

STOP_WORDS = {'of', 'and', 'the', 'for', 'in', 'on', 'at', 'to', 'a', 'an', 'with', 'by', 'de', 'la', 'le', 'et', '&', '+'}

PARKED_PATTERNS = [
    'is for sale', 'domain for sale', 'buy this domain', 'domain is available',
    'hugedomains', 'sedo.com', 'dan.com', 'afternic', 'godaddy.com/domain-search',
    'this domain name is', 'parked free', 'domainpark', 'namecheap.com/domains',
    'domain has expired', 'purchase this domain', 'this domain is for sale',
    'buy domain', 'domain for purchase', 'domain name for sale', 'domain is listed',
    'parkingcrew', 'bodis.com', 'this webpage is parked', 'domain maybe for sale',
    'website is under construction', 'site is under construction', 'under maintenance',
    'courtesy of network solutions', 'get your domain', 'this site can’t be reached',
    'welcome to nginx', 'apache2 ubuntu default page', 'future home of something'
]

# Strong unambiguous clinical keywords (must appear for unlocated matches)
STRONG_MEDICAL_KEYWORDS = (
    'patient', 'physician', 'clinic', 'medical center', 'medical group', 'medical associates',
    'hospital', 'appointment', 'telehealth', 'patient portal', 'pediatric', 'cardiology',
    'dermatology', 'orthopedic', 'urology', 'podiatry', 'neurology', 'psychiatry',
    'behavioral health', 'urgent care', 'primary care', 'internal medicine', 'family medicine',
    'gynecology', 'obstetrics', 'ob/gyn', 'obgyn', 'ophthalmology', 'optometry',
    'endocrinology', 'gastroenterology', 'pulmonary', 'oncology', 'allergy', 'pain management',
    'chiropractic', 'physical therapy', 'dentistry', 'healthcare', 'doctor', 'npi', 'accepting new patients'
)

FILE_LOCK = threading.Lock()
CACHE_LOCK = threading.Lock()
DNS_SEM = threading.Semaphore(16)
DNS_CACHE = {}
HTML_META_CACHE = {}
THREAD_LOCAL = threading.local()

ANIMAL_KEYWORDS = ('animal hospital', 'veterinary', 'veterinarian', 'pet clinic', 'dog and cat', 'veterinary clinic')
DENTAL_PAGE_KEYWORDS = ('dentist', 'dentistry', 'dental', 'orthodontics', 'orthodontist', 'endodontist', 'periodontist')
SAAS_KEYWORDS = ('pricing', 'free trial', 'sign up free', 'request a demo', 'saas', 'software platform', 'book a demo')


def get_session():
    if not hasattr(THREAD_LOCAL, 'session'):
        s = requests.Session()
        adapter = HTTPAdapter(pool_connections=16, pool_maxsize=16)
        s.mount('https://', adapter)
        s.mount('http://', adapter)
        THREAD_LOCAL.session = s
    return THREAD_LOCAL.session


def check_dns(domain: str) -> bool:
    if not domain or domain in GENERIC_DOMAINS or domain in IGNORED_DOMAINS:
        return False
    with CACHE_LOCK:
        if domain in DNS_CACHE:
            return DNS_CACHE[domain]
    ok = False
    is_nxdomain = False
    with DNS_SEM:
        for attempt in range(2):
            try:
                ip = socket.gethostbyname(domain)
                ok = ip not in PARKED_IPS
                break
            except socket.gaierror as e:
                if e.errno in (getattr(socket, 'EAI_NONAME', 8), 8):
                    is_nxdomain = True
                    break
                time.sleep(0.08)
            except Exception:
                time.sleep(0.05)
    if ok or is_nxdomain:
        with CACHE_LOCK:
            DNS_CACHE[domain] = ok
    return ok


def tcp_open(host: str, port: int, timeout: float = 1.4) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except Exception:
        return False


def normalize_string(s: str) -> str:
    if not s:
        return ""
    return re.sub(r'[\'`’]', '', s).strip()


def strip_network_prefix(name: str) -> str:
    if not name:
        return ""
    stripped = re.sub(r'^[A-Z0-9]{2,12}\s*-\s*', '', name.strip())
    return stripped.strip() if len(stripped.strip()) >= 3 else name.strip()


def clean_practice_name(name: str) -> str:
    if not name or not isinstance(name, str):
        return ""
    cleaned = normalize_string(name)
    cleaned = re.sub(r'\(.*?\)', ' ', cleaned)
    cleaned = re.sub(r'\[.*?\]', ' ', cleaned)
    cleaned = re.sub(r'^[A-Z]{2}\d{2,4}\s+', ' ', cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r'^0([A-Za-z]{2,})', r'\1', cleaned)
    cleaned = re.sub(r'^\s*(dr\.|dr|doctor)\s+', ' ', cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r'\bI\s*M\s+AND\s+P\b', 'INTERNAL MEDICINE AND PEDIATRICS', cleaned, flags=re.IGNORECASE)

    suffixes = [
        r'\bd\.d\.s\.?', r'\bdds\b', r'\bd\.m\.d\.?', r'\bdmd\b', r'\bm\.d\.?', r'\bmd\b',
        r'\bd\.o\.?', r'\bdo\b', r'\bd\.c\.?', r'\bdc\b', r'\bd\.p\.m\.?', r'\bdpm\b',
        r'\bo\.d\.?', r'\bod\b', r'\bf\.a\.c\.s\.?', r'\bfacs\b', r'\bf\.a\.c\.o\.g\.?', r'\bfacog\b',
        r'\bp\.a\.-c\b', r'\bpa-c\b', r'\bp\.a\.?', r'\bpa\b', r'\bnp\b', r'\baprn\b', r'\bcrna\b',
        r'\bp\.l\.l\.c\.?', r'\bpllc\b', r'\bp\.c\.?', r'\bpc\b', r'\bl\.l\.c\.?', r'\bllc\b',
        r'\bl\.l\.p\.?', r'\bllp\b', r'\bp\.l\.c\.?', r'\bplc\b', r'\bl\.p\.?',
        r'\bincorporated\b', r'\binc\.?', r'\binc\b',
        r'\bcorporation\b', r'\bcorp\.?', r'\bcorp\b', r'\bcompany\b', r'\bco\.?',
        r'\blimited\b', r'\bltd\.?', r'\bltd\b', r'\bs\.c\.?', r'\bsc\b'
    ]
    for s in suffixes:
        cleaned = re.sub(s + r'(?=\s|$|[,;])', ' ', cleaned, flags=re.IGNORECASE)

    cleaned = re.sub(r'\s*-\s*(?:NAMM|SCRIPPS|MPMG|APPLECARE|CC|FACP|ARCH)\s*$', ' ', cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r'[,;:\.\|/]+', ' ', cleaned)
    cleaned = re.sub(r'\s+', ' ', cleaned).strip()
    return cleaned if len(cleaned) > 0 else name.strip()


def is_individual_provider_name(raw_name: str) -> bool:
    if not raw_name:
        return False
    # Matches "ABDALLAH KARAM, MD, SC" or "AARON MORGAN, MD" or "ADAM CAMP, MD"
    if re.search(r'\b(MD|M\.D\.|DO|D\.O\.|DPM|D\.P\.M\.|DDS|D\.D\.S\.|DMD|OD|DC|APRN|NP|PA-C)\b', raw_name, re.I):
        if not re.search(r'\b(CLINIC|CENTER|CENTERS|GROUP|ASSOCIATES|INSTITUTE|MEDICAL|HEALTH|CARE|HOSPITAL|PEDIATRICS|URGENT|PARTNERS|PRACTICE|CONSULTING|SURGEONS|UROLOGY|CARDIOLOGY|ORTHOPEDIC|DERMATOLOGY|EYE)\b', raw_name, re.I):
            return True
    return False


def extract_clean_domain(url_str: str):
    if not url_str or not isinstance(url_str, str):
        return None
    url_str = url_str.strip()
    if '@' in url_str and '://' not in url_str:
        url_str = url_str.split('@')[-1].strip()
    if not url_str.startswith(('http://', 'https://')):
        url_str = 'http://' + url_str
    try:
        parsed = urlparse(url_str)
        hostname = parsed.hostname.lower() if parsed.hostname else ""
        if hostname.startswith('www.'):
            hostname = hostname[4:]
        if not re.match(r'^[a-z0-9.-]+\.[a-z]{2,}$', hostname):
            return None

        parts = hostname.split('.')
        if len(parts) < 2:
            return None

        tld2 = '.'.join(parts[-2:])
        tld1 = parts[-1]
        if tld2 in SECOND_LEVEL_TLDS:
            main_domain = '.'.join(parts[-3:]) if len(parts) >= 3 else hostname
            if tld2 not in ALLOWED_TLDS:
                return None
        else:
            main_domain = tld2
            if tld1 not in ALLOWED_TLDS:
                return None

        if hostname in IGNORED_DOMAINS or main_domain in IGNORED_DOMAINS or hostname in GENERIC_DOMAINS:
            return None
        if hostname.endswith(('.cloudfront.net', '.azureedge.net', '.s3.amazonaws.com')):
            return None
        if any(x in hostname for x in ('directmd', 'midasplus', 'kno2', 'max.md', 'surescripts', 'hisp.', 'direct.')):
            return None

        return hostname
    except Exception:
        return None


def is_parked_page(html_text: str, title: str = '', visible_len: int = 9999) -> bool:
    lower_html = (html_text or '')[:30000].lower()
    lower_title = (title or '').lower()
    if any(p in lower_html or p in lower_title for p in PARKED_PATTERNS):
        return True
    if ('coming soon' in lower_title) or ('coming soon' in lower_html and visible_len < 1500):
        return True
    return False


def _parse_html_meta(raw_html: str):
    raw_html = (raw_html or '')[:450000]
    soup = BeautifulSoup(raw_html, 'html.parser')
    title_orig = (soup.title.string or '').strip() if soup.title and soup.title.string else ''
    for tag in soup(['script', 'style', 'noscript']):
        tag.decompose()
    text_orig = re.sub(r'\s+', ' ', soup.get_text(' ', strip=True))
    if len(text_orig) > 60000:
        text_orig = text_orig[:30000] + ' ' + text_orig[-30000:]
    if is_parked_page(raw_html, title_orig, len(text_orig)):
        return (False, '', '', '', True, False, False, False, False)
    combined_orig = f"{title_orig} {text_orig}"
    combined_lower = combined_orig.lower()
    is_med = any(kw in combined_lower for kw in STRONG_MEDICAL_KEYWORDS)
    is_animal = any(kw in combined_lower for kw in ANIMAL_KEYWORDS)
    is_dental = any(kw in combined_lower for kw in DENTAL_PAGE_KEYWORDS)
    is_saas = any(kw in combined_lower for kw in SAAS_KEYWORDS)
    return (True, combined_orig, combined_lower, title_orig, False, is_med, is_animal, is_dental, is_saas)


def fetch_domain_meta(domain: str):
    """Fast pooled homepage check: TCP pre-check + 4.5s HTTP + TLSv1.3 curl fallback."""
    with CACHE_LOCK:
        if domain in HTML_META_CACHE:
            return HTML_META_CACHE[domain]

    sess = get_session()
    meta = (False, '', '', '', False, False, False, False, False)
    got_definitive = False

    candidates = []
    ssl_failed_url = None
    if tcp_open(domain, 443, 1.1):
        candidates.extend([f"https://{domain}", f"https://www.{domain}"])
    elif tcp_open(f"www.{domain}", 443, 1.1):
        candidates.append(f"https://www.{domain}")
    elif tcp_open(domain, 80, 1.1):
        candidates.extend([f"http://{domain}", f"http://www.{domain}"])
    elif tcp_open(f"www.{domain}", 80, 1.1):
        candidates.append(f"http://www.{domain}")

    for u in candidates:
        try:
            r = sess.get(u, headers=HEADERS, timeout=(2.0, 3.2), allow_redirects=True, verify=False)
            got_definitive = True
            if 200 <= r.status_code < 400 and r.text:
                meta = _parse_html_meta(r.text)
                break
        except requests.exceptions.SSLError:
            if not ssl_failed_url and u.startswith('https://'):
                ssl_failed_url = u
            continue
        except Exception:
            continue

    # Fallback to macOS curl for TLSv1.3-only servers that Python 3.9 LibreSSL cannot negotiate
    if not meta[0] and not meta[4] and ssl_failed_url:
        try:
            cp = subprocess.run(
                ['curl', '-sL', '--max-time', '3.5', '-A', HEADERS['User-Agent'], ssl_failed_url],
                capture_output=True, text=True, timeout=4.2
            )
            if cp.returncode == 0 and cp.stdout and len(cp.stdout) > 200:
                meta = _parse_html_meta(cp.stdout)
                got_definitive = True
        except Exception:
            pass

    if meta[0] or meta[4] or got_definitive or not candidates:
        with CACHE_LOCK:
            HTML_META_CACHE[domain] = meta
    return meta


def verify_domain_context(domain: str, city: str = '', state_abbr: str = '', state_full: str = '',
                          zip5: str = '', phone_digits: str = '', org_name: str = '',
                          country: str = 'US', extra_phones=None):
    is_live, text_orig, text_lower, title_orig, is_parked, is_med, is_animal, is_dental, is_saas = fetch_domain_meta(domain)
    if not is_live or is_parked:
        return False, False, False

    org_l = (org_name or '').lower()
    if is_animal and not any(k in org_l for k in ('animal', 'vet', 'pet', 'equine')):
        return False, False, False
    if is_saas and not is_med:
        return False, False, False
    if is_dental and not any(k in org_l for k in ('dent', 'dds', 'dmd', 'oral', 'orthod', 'perio', 'endo', 'maxillo', 'tooth', 'smile')):
        # Allow multi-specialty medical clinics that happen to also offer dentistry
        non_dental_med = any(k in text_lower for k in ('primary care', 'internal medicine', 'family medicine', 'urgent care', 'pediatric', 'podiatry', 'cardiology', 'community health'))
        if not non_dental_med:
            return False, False, False

    phones_to_check = []
    if phone_digits and len(phone_digits) == 10:
        phones_to_check.append(phone_digits)
    if extra_phones:
        for ph in extra_phones:
            if ph and len(ph) == 10 and ph not in phones_to_check:
                phones_to_check.append(ph)

    loc_verified = False
    if phones_to_check:
        page_digits = re.sub(r'\D', '', text_lower)
        if any(ph in page_digits for ph in phones_to_check):
            loc_verified = True

    if not loc_verified and zip5 and len(zip5) == 5 and re.search(rf'\b{re.escape(zip5)}\b', text_orig):
        loc_verified = True

    city_l = city.lower().strip() if city else ''
    state_a_u = state_abbr.upper().strip() if state_abbr else ''
    state_f_l = state_full.lower().strip() if state_full else ''

    state_matched = False
    if state_a_u:
        if re.search(rf'\b{re.escape(state_a_u)}\s+\d{{5}}\b', text_orig):
            state_matched = True
        elif city_l and re.search(rf'{re.escape(city)},\s*{re.escape(state_a_u)}\b', text_orig, re.IGNORECASE):
            state_matched = True
    if not state_matched and state_f_l and re.search(rf'\b{re.escape(state_f_l)}\b', text_lower):
        state_matched = True

    city_matched = bool(city_l and len(city_l) >= 4 and re.search(rf'\b{re.escape(city_l)}\b', text_lower))

    if (city_matched and state_matched) or (city_matched and state_a_u and re.search(rf',\s*{re.escape(state_a_u)}\b', text_orig)):
        loc_verified = True

    if country == 'US' and domain.endswith('.ca') and not loc_verified:
        return False, False, is_med

    if state_a_u and not loc_verified and not state_matched:
        found_zip_states = set(re.findall(r'[,\s]([A-Z]{2})\s+\d{5}\b', text_orig)) & US_STATE_ABBRS
        if found_zip_states and state_a_u not in found_zip_states:
            return False, False, is_med
        title_states = set(re.findall(r',\s*([A-Z]{2})\b', title_orig)) & US_STATE_ABBRS
        if title_states and state_a_u not in title_states:
            return False, False, is_med

    return True, loc_verified, is_med


def generate_uule_v1(canonical_name: str) -> str:
    if not canonical_name:
        return ""
    encoded_str = canonical_name.strip().encode('utf-8')
    str_len = len(encoded_str)
    varint = bytearray()
    while str_len > 127:
        varint.append((str_len & 0x7F) | 0x80)
        str_len >>= 7
    varint.append(str_len & 0x7F)
    header = bytearray([0x08, 0x02, 0x10, 0x20, 0x22]) + varint
    return 'w+' + base64.b64encode(header + encoded_str).decode('utf-8')


def parse_address_info(addr: str):
    if not isinstance(addr, str) or not addr.strip():
        return {'city': '', 'state_abbr': '', 'state_full': '', 'zip5': '', 'country': 'US', 'street': ''}

    parts = [p.strip() for p in addr.split(',') if p.strip()]
    country = 'US'
    if parts and parts[-1].upper() in ('CA', 'CAN', 'CANADA'):
        country = 'CA'
    parts = [p for p in parts if p.upper() not in ('US', 'USA', 'CA', 'CAN', 'CANADA')]

    zip5 = ''
    if parts:
        zm = re.search(r'\b(\d{5})(?:-\d{4})?\b', parts[-1])
        if zm:
            zip5 = zm.group(1)
            parts.pop()
        elif re.search(r'[A-Z]\d[A-Z]\s?\d[A-Z]\d', parts[-1], re.I):
            parts.pop()

    state_abbr = ''
    state_full = ''
    if parts:
        cand = parts[-1].upper().strip()
        if cand in US_STATE_ABBRS:
            state_abbr = cand
            state_full = ABBR_TO_STATE.get(cand, '')
            parts.pop()
        elif cand in US_STATE_MAP:
            state_abbr = US_STATE_MAP[cand]
            state_full = cand
            parts.pop()
        elif len(cand) <= 3:
            state_abbr = cand
            parts.pop()

    city = parts.pop() if parts else ''
    street = parts[0] if parts else ''
    return {'city': city, 'state_abbr': state_abbr, 'state_full': state_full, 'zip5': zip5, 'country': country, 'street': street}


def name_tokens(s: str):
    cleaned = clean_practice_name(s).lower()
    words = [re.sub(r'[^a-z0-9]', '', w) for w in cleaned.split()]
    return [w for w in words if len(w) >= 3 and w not in STOP_WORDS and w not in GENERIC_SLUGS]


def calculate_score(domain: str, practice_name: str) -> int:
    if not domain or not practice_name:
        return 0
    cleaned = clean_practice_name(practice_name)
    clean_p = re.sub(r'[^a-z0-9]', '', cleaned.lower())
    clean_p_ns = ''.join(re.sub(r'[^a-z0-9]', '', w) for w in cleaned.lower().split() if w not in STOP_WORDS)
    d_slug = domain.split('.')[0].lower()
    d_parts = [re.sub(r'[^a-z0-9]', '', x) for x in d_slug.split('-') if x]
    d_clean = re.sub(r'[^a-z0-9]', '', d_slug)

    if not clean_p or not d_clean:
        return 0
    if d_clean in GENERIC_SLUGS or domain in GENERIC_DOMAINS:
        return 0

    p_words = [re.sub(r'[^a-z0-9]', '', w) for w in cleaned.lower().split() if len(w) >= 2 and w not in STOP_WORDS]
    p_words = [w for w in p_words if w]
    distinctive_words = [w for w in p_words if w not in GENERIC_SLUGS]

    def token_in_domain(tok):
        if tok in d_parts:
            return True
        if len(tok) >= 5 and tok in d_clean:
            return True
        if len(tok) >= 3 and (d_clean.startswith(tok) or d_clean.endswith(tok)):
            return True
        return False

    if distinctive_words:
        if not any(token_in_domain(w) for w in distinctive_words):
            return 0

    num_match = re.match(r'^\d+', clean_p)
    if num_match and num_match.group(0) not in d_clean:
        return 0

    base = 0
    if clean_p == d_clean or clean_p_ns == d_clean:
        base = 130
    elif d_clean.startswith(clean_p) or (len(clean_p_ns) >= 5 and d_clean.startswith(clean_p_ns)):
        base = 95
    elif clean_p.startswith(d_clean) or (len(clean_p_ns) >= 5 and clean_p_ns.startswith(d_clean)):
        ratio = len(d_clean) / max(1, len(clean_p_ns))
        base = 90 if (ratio >= 0.55 or (len(clean_p_ns) - len(d_clean)) <= 8) else 45
    elif d_clean in clean_p and len(d_clean) >= 6:
        ratio = len(d_clean) / len(clean_p)
        base = 80 if ratio >= 0.45 else 50
    else:
        init1 = ''.join(w[0] for w in p_words)
        init2 = ''.join(w[0] for w in distinctive_words)
        if (len(p_words) >= 3 and len(init1) >= 3 and d_clean == init1) or (len(distinctive_words) >= 3 and len(init2) >= 3 and d_clean == init2):
            base = 95
        else:
            match_count = sum(1 for w in distinctive_words if token_in_domain(w))
            if match_count >= 2:
                base = 70 + (match_count * 10)
            elif match_count == 1 and len(distinctive_words) <= 2:
                base = 65

    if base <= 0:
        return 0
    if domain.endswith(('.com', '.ca')):
        base += 15
    elif domain.endswith(('.org', '.net', '.clinic', '.health')):
        base += 10
    return base


MED_ABBR_RULES = [
    ('pediatrics', 'peds'), ('pediatric', 'peds'),
    ('medical', 'med'), ('medicine', 'med'),
    ('neurological', 'neurology'), ('neurology', 'neuro'),
    ('gynecology', 'gyn'), ('cardiology', 'cardio'),
    ('orthopedics', 'ortho'), ('orthopaedic', 'ortho'),
    ('dermatology', 'derm'), ('gastroenterology', 'gastro'),
    ('rehabilitation', 'rehab'), ('ophthalmology', 'eye'),
    ('chiropractic', 'chiro'), ('associates', 'assoc')
]


def generate_smart_candidates(practice_name: str, country: str, dba: str = '', city: str = '', state_abbr: str = ''):
    candidates = []
    tlds = ['.ca', '.com', '.org'] if country == 'CA' else ['.com', '.org', '.net']

    def add_slug(slug, primary=False):
        slug = re.sub(r'[^a-z0-9-]', '', slug.lower()).strip('-')
        if not slug or len(slug) < 4 or slug in GENERIC_SLUGS:
            return
        for t in tlds:
            candidates.append(f"{slug}{t}")
        if primary and country != 'CA':
            candidates.append(f"{slug}.health")
            candidates.append(f"{slug}.clinic")

    names = [practice_name]
    if dba and dba != practice_name:
        names.insert(0, dba)

    city_slug = re.sub(r'[^a-z0-9]', '', city.lower()) if city else ''
    state_slug = re.sub(r'[^a-z]', '', state_abbr.lower()) if state_abbr else ''

    for idx_n, raw in enumerate(names):
        cleaned = clean_practice_name(raw)
        if not cleaned:
            continue
        words = [re.sub(r'[^a-z0-9]', '', w.lower()) for w in cleaned.split()]
        words = [w for w in words if w]
        no_stop = [w for w in words if w not in STOP_WORDS]
        if not words:
            continue

        add_slug(''.join(words), primary=(idx_n == 0))
        if no_stop != words:
            add_slug(''.join(no_stop), primary=(idx_n == 0))
        if len(words) == 2 and len(words[0]) >= 3 and len(words[1]) >= 3:
            add_slug(f"{words[0]}-{words[1]}")

        tail_generics = {'associates', 'associate', 'group', 'center', 'centers', 'clinic', 'clinics',
                         'practice', 'solutions', 'services', 'partners', 'institute', 'specialists', 'healthcare'}
        ext_tail_generics = tail_generics | {'medical', 'medicine', 'wellness', 'health', 'care', 'physicians', 'consultants', 'management', 'professionals'}

        trimmed = list(no_stop)
        while len(trimmed) >= 2 and trimmed[-1] in tail_generics:
            trimmed.pop()
            add_slug(''.join(trimmed))

        trimmed_ext = list(no_stop)
        while len(trimmed_ext) >= 2 and trimmed_ext[-1] in ext_tail_generics:
            trimmed_ext.pop()
            if len(trimmed_ext) >= 2 or (len(trimmed_ext) == 1 and len(trimmed_ext[0]) >= 5 and trimmed_ext[0] not in GENERIC_SLUGS):
                add_slug(''.join(trimmed_ext))

        w_abbr1 = []
        changed = False
        for w in no_stop:
            rep = w
            for k, v in MED_ABBR_RULES:
                if w == k:
                    rep = v
                    changed = True
                    break
            w_abbr1.append(rep)
        if changed:
            add_slug(''.join(w_abbr1))
            t2 = list(w_abbr1)
            while len(t2) >= 2 and t2[-1] in ext_tail_generics:
                t2.pop()
                if len(t2) >= 2 or (len(t2) == 1 and len(t2[0]) >= 5 and t2[0] not in GENERIC_SLUGS):
                    add_slug(''.join(t2))

        joined_ns = ' '.join(no_stop)
        if 'obstetrics' in joined_ns and 'gynecology' in joined_ns:
            add_slug(re.sub(r'\bobstetrics\s+gynecology\b', 'obgyn', joined_ns).replace(' ', ''))
        if 'internal' in joined_ns and 'medicine' in joined_ns and 'pediatrics' in joined_ns:
            sub = re.sub(r'\binternal\s+medicine\s+pediatrics\b', 'medpeds', joined_ns).replace(' ', '')
            add_slug(sub)
        if 'physical' in joined_ns and 'therapy' in joined_ns:
            add_slug(re.sub(r'\bphysical\s+therapy\b', 'pt', joined_ns).replace(' ', ''))
        if 'family' in joined_ns and 'medicine' in joined_ns:
            add_slug(re.sub(r'\bfamily\s+medicine\b', 'familymed', joined_ns).replace(' ', ''))
        if 'internal' in joined_ns and 'medicine' in joined_ns:
            add_slug(re.sub(r'\binternal\s+medicine\b', 'internalmed', joined_ns).replace(' ', ''))
        if 'pain' in joined_ns and 'management' in joined_ns:
            add_slug(re.sub(r'\bpain\s+management\b', 'painmgmt', joined_ns).replace(' ', ''))

        base_ns = ''.join(no_stop)
        if state_slug and 4 <= len(base_ns) <= 22:
            add_slug(f"{base_ns}{state_slug}")
        if city_slug and len(city_slug) >= 4 and 4 <= len(base_ns) <= 18 and city_slug not in base_ns:
            add_slug(f"{base_ns}{city_slug}")

        if is_individual_provider_name(raw) and 2 <= len(no_stop) <= 3:
            first_l, last_l = no_stop[0], no_stop[-1]
            if len(first_l) >= 3 and len(last_l) >= 3:
                add_slug(f"{first_l}{last_l}md")
                add_slug(f"dr{first_l}{last_l}")
                add_slug(f"{first_l}{last_l}medical")
                add_slug(f"{last_l}medical")
                add_slug(f"{last_l}clinic")

    seen = set()
    return [c for c in candidates if not (c in seen or seen.add(c))]


def probe_direct_domain_multi(candidate_names: list, addr_info: dict, phone_digits: str = '', dba: str = '',
                              org_name: str = '', extra_phones=None):
    all_cands = []
    seen = set()
    for cn in candidate_names[:3]:
        for c in generate_smart_candidates(cn, addr_info['country'], dba if cn == candidate_names[0] else '', city=addr_info['city'], state_abbr=addr_info['state_abbr']):
            if c not in seen:
                seen.add(c)
                all_cands.append((c, cn))

    fallback_medium = None
    for candidate, ref_cn in all_cands:
        if not check_dns(candidate):
            continue
        score = max(calculate_score(candidate, ref_cn), calculate_score(candidate, dba) if dba else 0)
        if score < 50:
            continue

        accepted, loc_ok, is_med = verify_domain_context(
            candidate,
            city=addr_info['city'],
            state_abbr=addr_info['state_abbr'],
            state_full=addr_info['state_full'],
            zip5=addr_info['zip5'],
            phone_digits=phone_digits,
            org_name=org_name or ref_cn,
            country=addr_info['country'],
            extra_phones=extra_phones
        )
        if not accepted or not (is_med or loc_ok):
            continue

        if loc_ok:
            return {
                'domain': candidate,
                'url': f"https://{candidate}",
                'source': 'Direct Practice Verification (Location Verified)',
                'confidence': 'High'
            }

        if not fallback_medium and ref_cn in candidate_names[:2]:
            ref_name = dba if dba else ref_cn
            dist_cnt = len(name_tokens(ref_name))
            has_clinical_word = bool(re.search(
                r'\b(medical|medicine|clinic|clinics|center|centers|associates|pediatric|pediatrics|cardio|cardiology|neuro|neurology|derm|dermatology|ortho|orthopedic|orthopedics|urology|podiatry|family|internal|urgent|surgery|surgical|hospital|health|healthcare|wellness|institute|physicians|eye|vision|ent|obgyn|rehab|therapy|psychiatry|psych|dental|endocrinology|gastro|pulmonary|oncology|allergy|nephrology|pain|spine|foot|vascular)\b',
                ref_name, re.IGNORECASE
            ))
            if not is_individual_provider_name(ref_name) and has_clinical_word and score >= 90 and dist_cnt >= 2 and is_med:
                fallback_medium = {
                    'domain': candidate,
                    'url': f"https://{candidate}",
                    'source': 'Direct Practice Verification',
                    'confidence': 'Medium'
                }

    return fallback_medium


def search_clearbit_and_google(practice_name: str, addr_info: dict, phone_digits: str = '', dba: str = '',
                               org_name: str = '', extra_phones=None):
    sess = get_session()
    cleaned = clean_practice_name(practice_name)
    country = addr_info['country']
    city = addr_info['city']
    state = addr_info['state_abbr']
    queries = []
    if cleaned and len(cleaned) >= 4:
        queries.append(cleaned)
    if dba and dba != practice_name:
        cdba = clean_practice_name(dba)
        if cdba and len(cdba) >= 4 and cdba not in queries:
            queries.append(cdba)

    for q in queries:
        try:
            url = f"https://autocomplete.clearbit.com/v1/companies/suggest?query={urllib.parse.quote(q)}"
            resp = sess.get(url, headers=HEADERS, timeout=2.2)
            if resp.status_code == 200:
                data = resp.json()
                if isinstance(data, list):
                    for item in data:
                        d = extract_clean_domain(item.get('domain'))
                        if not d or not check_dns(d):
                            continue
                        score = max(calculate_score(d, practice_name), calculate_score(d, dba) if dba else 0)
                        if score < 65:
                            continue
                        accepted, loc_ok, is_med = verify_domain_context(
                            d, city=city, state_abbr=state, state_full=addr_info['state_full'],
                            zip5=addr_info['zip5'], phone_digits=phone_digits,
                            org_name=org_name or practice_name, country=country, extra_phones=extra_phones
                        )
                        if not (accepted and is_med):
                            continue
                        ref = dba if dba else practice_name
                        dist_cnt = len(name_tokens(ref))
                        if loc_ok or (not is_individual_provider_name(ref) and score >= 115 and dist_cnt >= 2):
                            return {
                                'domain': d,
                                'url': f"https://{d}",
                                'source': 'Clearbit Autocomplete',
                                'confidence': 'High' if loc_ok else 'Medium'
                            }
        except Exception:
            pass

    return None


def load_enriched_metadata():
    nppes_extras = {}
    if os.path.exists(NPPES_EXTRAS_JSON):
        try:
            with open(NPPES_EXTRAS_JSON, 'r') as f:
                nppes_extras = json.load(f)
        except Exception as e:
            print(f"Notice loading {NPPES_EXTRAS_JSON}: {e}")

    meta_map = {}
    if os.path.exists(ENRICHED_CSV):
        try:
            dfe = pd.read_csv(ENRICHED_CSV, low_memory=False)
            for _, r in dfe.iterrows():
                org = str(r.get('organization_name', '')).strip()
                if not org or org in meta_map:
                    continue
                addr = str(r.get('address', '')).strip() if pd.notna(r.get('address')) else ''
                npi_name = str(r.get('NPI Name', '')).strip() if pd.notna(r.get('NPI Name')) else ''
                phone = str(r.get('Phone', '')).strip() if pd.notna(r.get('Phone')) else ''
                npi_id = str(r.get('NPI ID', '')).replace('.0', '').strip() if pd.notna(r.get('NPI ID')) else ''
                match_status = str(r.get('Match Status', '')).strip()

                phone_digits = re.sub(r'\D', '', phone)
                if len(phone_digits) == 11 and phone_digits.startswith('1'):
                    phone_digits = phone_digits[1:]

                trusted_npi_name = ''
                trusted_phone = ''
                extras = nppes_extras.get(npi_id, {}) if npi_id else {}
                extra_eps = []
                extra_dbas = []
                extra_phones = []
                if match_status == 'Matched' and npi_name:
                    org_l = org.lower()
                    npi_l = npi_name.lower()
                    spec_l = str(r.get('Primary Specialty', '') or '').lower()
                    npi_addr = str(r.get('Primary Practice Address', '') or '')
                    addr_i = parse_address_info(addr)
                    npi_state_m = re.search(r',\s*([A-Z]{2})\s+\d{5}', npi_addr)
                    state_mismatch = bool(addr_i['state_abbr'] and npi_state_m and npi_state_m.group(1) != addr_i['state_abbr'])
                    spec_mismatch = (
                        (('dental' in npi_l or 'dentist' in npi_l or 'dentist' in spec_l) and not any(k in org_l for k in ('dent', 'dds', 'dmd', 'oral', 'orthod', 'tooth')))
                        or (('acupunct' in npi_l or 'acupunct' in spec_l) and 'acupunct' not in org_l)
                        or (('veterin' in npi_l or 'animal' in npi_l) and not any(k in org_l for k in ('vet', 'animal')))
                        or (('chiropract' in npi_l or 'chiropract' in spec_l) and 'chiro' not in org_l)
                    )
                    city_toks = set(name_tokens(addr_i['city'])) if addr_i['city'] else set()
                    org_toks = set(name_tokens(strip_network_prefix(org)))
                    npi_toks = set(name_tokens(npi_name))
                    non_city_overlap = (org_toks & npi_toks) - city_toks
                    if not state_mismatch and not spec_mismatch and (non_city_overlap or (org_toks & npi_toks and len(org_toks & npi_toks) >= 2) or (not org_toks and npi_name)):
                        trusted_npi_name = npi_name
                        if len(phone_digits) == 10:
                            trusted_phone = phone_digits
                        extra_eps = extras.get('endpoints', [])
                        extra_dbas = extras.get('dbas', [])
                        extra_phones = [p for p in extras.get('phones', []) if p and len(p) == 10]

                meta_map[org] = {
                    'address': addr,
                    'npi_name': trusted_npi_name,
                    'phone_digits': trusted_phone,
                    'npi_id': npi_id,
                    'nppes_endpoints': extra_eps,
                    'nppes_dbas': extra_dbas,
                    'nppes_phones': extra_phones
                }
        except Exception as e:
            print(f"Notice loading enriched CSV: {e}")

    if os.path.exists(SHEET2_CSV):
        try:
            df2 = pd.read_csv(SHEET2_CSV, low_memory=False)
            for _, r in df2.iterrows():
                org = str(r.get('organization_name', '')).strip()
                addr = str(r.get('address', '')).strip() if pd.notna(r.get('address')) else ''
                if org and org not in meta_map:
                    meta_map[org] = {'address': addr, 'npi_name': '', 'phone_digits': '', 'npi_id': '', 'nppes_endpoints': [], 'nppes_dbas': [], 'nppes_phones': []}
                elif org and addr and not meta_map[org]['address']:
                    meta_map[org]['address'] = addr
        except Exception as e:
            print(f"Notice loading Sheet2: {e}")

    return meta_map


def load_workspace_cache():
    name_cache = {}
    phone_cache = {}
    npi_cache = {}

    csv_files = [
        '/Users/sonusingh/Emitrr-Works-Tools/Valentin-Search/output_practices_domains.csv',
        '/Users/sonusingh/Emitrr-Works-Tools/Valentin-Search/output_practices_7k_domains.csv',
        '/Users/sonusingh/Emitrr-Works-Tools/Domains-Finder/organization_domains_enriched.csv',
        '/Users/sonusingh/Emitrr-Works-Tools/Domains-Finder/medical_practices_enriched_domains.csv',
        '/Users/sonusingh/Emitrr-Works-Tools/Tebra-extends/tebra_providers_scraped.csv',
        '/Users/sonusingh/Emitrr-Works-Tools/WebPT/webpt_practices.csv',
        '/Users/sonusingh/Emitrr-Works-Tools/Wrork_Flow_Hubspot/AdvancedMD FHIR - Domains.csv',
        '/Users/sonusingh/Emitrr-Works-Tools/Wrork_Flow_Hubspot/sales_research_results.csv',
        '/Users/sonusingh/Emitrr-Works-Tools/ModMed-Scrapper/modmed_fhir_endpoints.csv',
    ]
    for f in csv_files:
        if not os.path.exists(f):
            continue
        try:
            df = pd.read_csv(f, low_memory=False)
            dom_col = next((c for c in df.columns if c.strip().lower() in (
                'domain', 'website', 'cleaned domain', 'fhir url', 'practice domian(according to practice name column)'
            )), None)
            if not dom_col:
                continue
            valid = df[df[dom_col].notna() & (df[dom_col].astype(str).str.strip() != '') & (df[dom_col].astype(str).str.lower() != 'nan')]
            for _, r in valid.iterrows():
                dom = extract_clean_domain(str(r[dom_col]).strip())
                if not dom:
                    continue
                entry = {'domain': dom}
                for col in ('Practice Name', 'Doing Business As (DBA)', 'Organization Name', 'Company Name', 'practice_name'):
                    if col in r and pd.notna(r[col]):
                        k = str(r[col]).strip().upper()
                        if k and k not in name_cache:
                            name_cache[k] = entry
                for pcol in ('Phone', 'phone'):
                    if pcol in r and pd.notna(r[pcol]):
                        ph = re.sub(r'\D', '', str(r[pcol]))
                        if len(ph) == 11 and ph.startswith('1'):
                            ph = ph[1:]
                        if len(ph) == 10 and ph not in phone_cache:
                            phone_cache[ph] = entry
                for ncol in ('NPI', 'NPI Number', 'NPI ID'):
                    if ncol in r and pd.notna(r[ncol]):
                        npi = str(r[ncol]).replace('.0', '').strip()
                        if npi and npi not in npi_cache:
                            npi_cache[npi] = entry
        except Exception:
            pass

    tebra_json = '/Users/sonusingh/Emitrr-Works-Tools/Tebra-extends/practice_domains_cache.json'
    if os.path.exists(tebra_json):
        try:
            with open(tebra_json, 'r') as f:
                tc = json.load(f)
            for k, v in tc.items():
                dom = extract_clean_domain(str(v))
                if k and dom:
                    ku = str(k).strip().upper()
                    if ku not in name_cache:
                        name_cache[ku] = {'domain': dom}
        except Exception:
            pass

    for f in glob.glob('/Users/sonusingh/Emitrr-Works-Tools/NPI-Email-Finder/*_endpoints.csv'):
        try:
            df = pd.read_csv(f, low_memory=False)
            for _, r in df.iterrows():
                npi = str(r.get('NPI', '')).replace('.0', '').strip()
                ep = str(r.get('Endpoint', '')).strip()
                dom = extract_clean_domain(ep)
                if npi and dom and npi not in npi_cache:
                    npi_cache[npi] = {'domain': dom}
        except Exception:
            pass

    spec_cache_path = '/Users/sonusingh/Emitrr-Works-Tools/Specialty/domain_metadata_cache.json'
    if os.path.exists(spec_cache_path):
        try:
            with open(spec_cache_path, 'r') as f:
                sc = json.load(f)
            for raw_dom, info in sc.items():
                dom = extract_clean_domain(raw_dom)
                if not dom or not isinstance(info, dict):
                    continue
                snip = (info.get('snippet', '') + ' ' + info.get('title', ''))[:4000]
                for m in re.findall(r'\(?\b([2-9]\d{2})\)?[-.\s]?([2-9]\d{2})[-.\s]?(\d{4})\b', snip):
                    ph = ''.join(m)
                    if ph not in phone_cache:
                        phone_cache[ph] = {'domain': dom}
        except Exception:
            pass

    return name_cache, phone_cache, npi_cache, {
        clean_practice_name(k).upper(): v
        for k, v in name_cache.items()
        if len(clean_practice_name(k)) >= 8 and len(name_tokens(k)) >= 2
    }


def find_organization_domain(org_name: str, meta: dict, caches: tuple):
    raw_name = str(org_name).strip()
    addr = meta.get('address', '')
    npi_name = meta.get('npi_name', '')
    phone_digits = meta.get('phone_digits', '')
    npi_id = meta.get('npi_id', '')
    nppes_eps = meta.get('nppes_endpoints', [])
    nppes_dbas = meta.get('nppes_dbas', [])
    nppes_phones = meta.get('nppes_phones', [])

    addr_info = parse_address_info(addr)
    country = addr_info['country']

    if (re.match(r'^(test[\s\d_\-\.]|test$|demo[\s\d_\-\.]|ztest|sample\s+clinic|ecw\s+test)', raw_name, re.IGNORECASE)
            or re.search(r'(?:^|[\s_\-])test$', raw_name, re.IGNORECASE)
            or (re.search(r'\btest\b', raw_name, re.IGNORECASE) and '2 TECHNOLOGY DRIVE' in addr.upper())):
        return {
            'organization_name': raw_name,
            'address': addr,
            'Cleaned Name': raw_name,
            'Country': country,
            'Domain': '',
            'Website URL': '',
            'Domain Status': 'Test Facility',
            'Confidence': 'None',
            'Domain Source': 'Excluded Test Entity'
        }

    primary_name = raw_name
    dba_name = ''
    dba_split = re.split(r'\s+(?:dba|d/b/a|d\.b\.a\.?|\bdoing business as\b)\s+', raw_name, flags=re.IGNORECASE)
    if len(dba_split) == 2:
        primary_name = dba_split[0].strip()
        dba_name = dba_split[1].strip()

    stripped_prefix = strip_network_prefix(primary_name)
    best_dba = dba_name or (nppes_dbas[0] if nppes_dbas else '')
    display_cleaned = clean_practice_name(best_dba if best_dba else stripped_prefix)

    # Tier 0A: NPPES Official Endpoints
    for ep in nppes_eps:
        dom = extract_clean_domain(ep)
        if dom and check_dns(dom):
            ok, loc_ok, is_med = verify_domain_context(
                dom, city=addr_info['city'], state_abbr=addr_info['state_abbr'],
                state_full=addr_info['state_full'], zip5=addr_info['zip5'],
                phone_digits=phone_digits, org_name=raw_name, country=country, extra_phones=nppes_phones
            )
            if ok and (is_med or loc_ok):
                return {
                    'organization_name': raw_name,
                    'address': addr,
                    'Cleaned Name': display_cleaned,
                    'Country': country,
                    'Domain': dom,
                    'Website URL': f"https://{dom}",
                    'Domain Status': 'Found',
                    'Confidence': 'High',
                    'Domain Source': 'NPPES Endpoint'
                }

    # Tier 0B: Workspace & Specialty Cache (re-verified: never accept non-located generic multi-branch mismatch)
    name_cache, phone_cache, npi_cache, clean_name_cache = caches
    cached = (npi_cache.get(npi_id) if (npi_id and npi_name) else None) or (phone_cache.get(phone_digits) if phone_digits else None)
    if not cached and nppes_phones:
        for nph in nppes_phones:
            if nph in phone_cache:
                cached = phone_cache[nph]
                break
    if not cached:
        cached = (
            name_cache.get(raw_name.upper())
            or (name_cache.get(best_dba.upper()) if best_dba else None)
            or clean_name_cache.get(clean_practice_name(stripped_prefix).upper())
            or (clean_name_cache.get(clean_practice_name(best_dba).upper()) if best_dba else None)
        )
    if cached:
        dom = cached['domain']
        if check_dns(dom):
            ok, loc_ok, is_med = verify_domain_context(
                dom, city=addr_info['city'], state_abbr=addr_info['state_abbr'],
                state_full=addr_info['state_full'], zip5=addr_info['zip5'],
                phone_digits=phone_digits, org_name=raw_name, country=country, extra_phones=nppes_phones
            )
            if ok and is_med and (loc_ok or (not is_individual_provider_name(raw_name) and calculate_score(dom, display_cleaned) >= 85)):
                return {
                    'organization_name': raw_name,
                    'address': addr,
                    'Cleaned Name': display_cleaned,
                    'Country': country,
                    'Domain': dom,
                    'Website URL': f"https://{dom}",
                    'Domain Status': 'Found',
                    'Confidence': 'High' if loc_ok else 'Medium',
                    'Domain Source': 'Workspace Cache'
                }

    candidate_names = []
    for cn in [dba_name] + list(nppes_dbas) + [stripped_prefix, primary_name, npi_name]:
        if cn and cn.strip() and cn.strip() not in candidate_names:
            candidate_names.append(cn.strip())

    # Tier 1 & 2: Single-Pass Deduplicated Smart-Slug Direct Probe (Location Verified first, Strict Multi-Word fallback)
    res = probe_direct_domain_multi(
        candidate_names, addr_info, phone_digits=phone_digits, dba=best_dba,
        org_name=raw_name, extra_phones=nppes_phones
    )

    # Tier 3: Clean Clearbit Autocomplete
    if not res:
        for cn in candidate_names[:1]:
            res = search_clearbit_and_google(
                cn, addr_info, phone_digits=phone_digits, dba=best_dba,
                org_name=raw_name, extra_phones=nppes_phones
            )
            if res:
                break

    if res:
        return {
            'organization_name': raw_name,
            'address': addr,
            'Cleaned Name': display_cleaned,
            'Country': country,
            'Domain': res['domain'],
            'Website URL': res['url'],
            'Domain Status': 'Found',
            'Confidence': res['confidence'],
            'Domain Source': res['source']
        }

    return {
        'organization_name': raw_name,
        'address': addr,
        'Cleaned Name': display_cleaned,
        'Country': country,
        'Domain': '',
        'Website URL': '',
        'Domain Status': 'Not Found',
        'Confidence': 'None',
        'Domain Source': 'N/A'
    }


def main():
    parser = argparse.ArgumentParser(description="Valentin Domain Scraper for ECW Dataset")
    parser.add_argument('-i', '--input', default=INPUT_CSV, help="Input CSV path")
    parser.add_argument('-o', '--output', default=OUTPUT_CSV, help="Output CSV path")
    parser.add_argument('-w', '--workers', type=int, default=24, help="Number of worker threads (default: 24)")
    parser.add_argument('--limit', type=int, default=None, help="Process only first N rows (for testing)")
    parser.add_argument('--fresh', action='store_true', help="Start fresh instead of resuming checkpoint")
    args = parser.parse_args()

    print("==================================================================")
    print(" VALENTIN-SEARCH FAST DOMAIN SCRAPER: ECLINICALWORKS FHIR (v5)")
    print("==================================================================")
    print(f"Input File:      {args.input}")
    print(f"Output File:     {args.output}")
    print(f"Worker Threads:  {args.workers}")

    df_in = pd.read_csv(args.input, low_memory=False)
    if args.limit:
        df_in = df_in.head(args.limit)

    total_records = len(df_in)
    print(f"Total Records:   {total_records}")

    meta_map = load_enriched_metadata()
    print(f"Metadata Loaded: {len(meta_map)} orgs (with NPPES endpoints/DBAs)")

    caches = load_workspace_cache()
    print(f"Workspace Cache: {len(caches[0])} names, {len(caches[1])} phones, {len(caches[2])} NPIs")

    columns = [
        'organization_name', 'address', 'Cleaned Name', 'Country',
        'Domain', 'Website URL', 'Domain Status', 'Confidence', 'Domain Source'
    ]

    if args.fresh and os.path.exists(CHECKPOINT_CSV):
        os.remove(CHECKPOINT_CSV)

    processed_map = {}
    if not args.fresh and os.path.exists(CHECKPOINT_CSV):
        try:
            chk_df = pd.read_csv(CHECKPOINT_CSV, low_memory=False)
            for _, r in chk_df.iterrows():
                k = str(r['organization_name']).strip()
                processed_map[k] = {c: ('' if pd.isna(r.get(c)) else r.get(c)) for c in columns}
            print(f"Resuming checkpoint: {len(processed_map)} already processed.")
        except Exception as e:
            print(f"Creating fresh checkpoint ({e})")
            pd.DataFrame(columns=columns).to_csv(CHECKPOINT_CSV, index=False)
    else:
        pd.DataFrame(columns=columns).to_csv(CHECKPOINT_CSV, index=False)

    ordered_names = [str(r['organization_name']).strip() for _, r in df_in.iterrows()]
    seen_rem = set()
    unique_remaining = []
    for n in ordered_names:
        if n not in processed_map and n not in seen_rem:
            seen_rem.add(n)
            unique_remaining.append(n)

    completed_count = len(processed_map)
    found_count = sum(1 for v in processed_map.values() if v.get('Domain Status') == 'Found')
    print(f"Remaining to query: {len(unique_remaining)}\n", flush=True)

    start_time = time.time()

    def worker_task(name):
        meta = meta_map.get(name, {})
        res = find_organization_domain(name, meta, caches)
        return name, res

    if unique_remaining:
        with ThreadPoolExecutor(max_workers=args.workers) as executor:
            futures = {executor.submit(worker_task, n): n for n in unique_remaining}
            for future in as_completed(futures):
                name, res = future.result()
                completed_count += 1
                processed_map[name] = res

                if res['Domain Status'] == 'Found':
                    found_count += 1
                    sym = "FOUND"
                    dom_info = f"{res['Domain']} ({res['Domain Source']})"
                elif res['Domain Status'] == 'Test Facility':
                    sym = "TEST "
                    dom_info = "(Excluded)"
                else:
                    sym = "MISS "
                    dom_info = ""

                with FILE_LOCK:
                    pd.DataFrame([res], columns=columns).to_csv(CHECKPOINT_CSV, mode='a', header=False, index=False)

                if completed_count <= 20 or completed_count % 500 == 0 or completed_count == total_records:
                    pct = (completed_count / total_records) * 100
                    elapsed = max(0.1, time.time() - start_time)
                    rate = (completed_count - (total_records - len(unique_remaining))) / elapsed
                    eta_min = ((total_records - completed_count) / rate / 60.0) if rate > 0 else 0
                    print(f"[{completed_count:>5}/{total_records}] ({pct:5.1f}%) | Found: {found_count} ({found_count/completed_count*100:4.1f}%) | ETA: {eta_min:4.1f}m | {sym} {name[:32]:<32} -> {dom_info}", flush=True)

    final_rows = [processed_map[n] for n in ordered_names if n in processed_map]
    final_df = pd.DataFrame(final_rows, columns=columns)
    final_df.to_csv(args.output, index=False)

    found_df = final_df[final_df['Domain Status'] == 'Found']
    out_dir = os.path.dirname(os.path.abspath(args.output))
    found_path = OUTPUT_FOUND_CSV if os.path.abspath(args.output) == os.path.abspath(OUTPUT_CSV) else os.path.join(out_dir, 'test_found_only.csv')
    found_df.to_csv(found_path, index=False)

    elapsed = time.time() - start_time
    total_found = len(found_df)
    test_cnt = (final_df['Domain Status'] == 'Test Facility').sum()
    print("\n==================================================================")
    print("SCRAPING COMPLETE!")
    print(f"Total Time:     {elapsed/60:.2f} minutes")
    print(f"Processed:      {len(final_df)}/{total_records}")
    print(f"Domains Found:  {total_found} ({total_found/len(final_df)*100:.1f}%) | Test Entities: {test_cnt}")
    print(f"Source Stats:   {final_df['Domain Source'].value_counts().to_dict()}")
    print(f"Full Output:    {args.output}")
    print(f"Found-Only:     {found_path} ({total_found} rows)")
    print("==================================================================")


if __name__ == '__main__':
    main()
