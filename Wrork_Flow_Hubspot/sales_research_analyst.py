#!/usr/bin/env python3
"""
Emitrr Sales Research Analyst Tool
Author: Sonu Singh / Emitrr Tools
Description:
  Automates the Sales Research Analyst role for healthcare companies from a CSV file.
  Researches each company domain and generates:
    1. Number of Locations (retail/clinic location count)
    2. Tech Stack (EHR / EMR / Practice Management behind portal, bill pay, scheduling)
    3. Current communication/engagement tools (Webchat / competitor widgets: Klara, Podium, Weave, Emitrr, etc.)
    4. Number of Providers (doctors, physicians, dentists, therapists, NPs, PAs, etc.)
    5. Reviews (Google review count and average rating)
    6. Patient Forms (online digital intake or downloadable PDF patient forms)
    7. Concise Bullet-point Output matching the exact prompt specification.

Output:
  A clean CSV file with individual structured columns and a full bulleted summary column.
"""

import os
import sys
import re
import json
import time
import argparse
import urllib3
import requests
from bs4 import BeautifulSoup
import pandas as pd
from urllib.parse import urljoin, urlparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from tqdm import tqdm

# Suppress insecure SSL warnings
urllib3.disable_warnings()

# Default Browser Headers to bypass WAF / ModSecurity
HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36',
    'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8',
    'Accept-Language': 'en-US,en;q=0.9',
    'Sec-Ch-Ua': '"Chromium";v="124", "Google Chrome";v="124"',
    'Sec-Ch-Ua-Mobile': '?0',
    'Sec-Ch-Ua-Platform': '"macOS"',
    'Upgrade-Insecure-Requests': '1'
}

# Regex Patterns for Addresses
STATE_ZIP_RE = re.compile(
    r"\b(?:AL|AK|AZ|AR|CA|CO|CT|DE|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|MT|NE|NV|NH|NJ|NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY)\s+(\d{5})(?:-\d{4})?\b",
    re.IGNORECASE
)

STREET_ADDR_RE = re.compile(
    r"\b\d{1,6}\s+[A-Za-z0-9\s.,#-]{3,40},\s*[A-Za-z\s]{2,25},?\s*(?:AL|AK|AZ|AR|CA|CO|CT|DE|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|MT|NE|NV|NH|NJ|NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY)(?:\s+\d{5}(?:-\d{4})?)?\b",
    re.IGNORECASE
)

EXPLICIT_LOC_RE = re.compile(
    r"\b(?:we have|operating|across|visit our|serving you at|with)\s+([1-9]\d?)\s+(?:convenient\s+|clinic\s+|office\s+|different\s+)?locations\b",
    re.IGNORECASE
)

# EHR / Practice Management Signatures
EHR_SIGNATURES = [
    {
        "name": "AdvancedMD",
        "patterns": [
            r"patientportal\.advancedmd\.com",
            r"advancedmd\.com",
            r"advancedmobiledoc\.com",
            r"pp-wfe-\d+\.advancedmd\.com",
            r"onlineintake\.advancedmd\.com"
        ]
    },
    {
        "name": "Athenahealth",
        "patterns": [
            r"portal\.athenahealth\.com",
            r"platform\.athenahealth\.com",
            r"athenanet\.athenahealth\.com",
            r"athenacommunicator\.com",
            r"athenapatient\.com",
            r"athenahealth\.com"
        ]
    },
    {
        "name": "eClinicalWorks (Healow)",
        "patterns": [
            r"healow\.com",
            r"mycw\.net",
            r"ecwcloud\.com",
            r"eclinicalweb\.com",
            r"eclinicalworks\.com",
            r"healowpay\.com"
        ]
    },
    {
        "name": "ModMed (EMA)",
        "patterns": [
            r"\.ema\.md",
            r"modernizingmedicine\.com",
            r"gmed\.com"
        ]
    },
    {
        "name": "Epic (MyChart)",
        "patterns": [
            r"mychart",
            r"epichosted\.com",
            r"mycslink\.org",
            r"patientgateway"
        ]
    },
    {
        "name": "Cerner / Oracle Health",
        "patterns": [
            r"healthelife\.com",
            r"cerner\.com",
            r"myhealthrec"
        ]
    },
    {
        "name": "Kareo (Tebra)",
        "patterns": [
            r"kareo\.com",
            r"tebra\.com",
            r"patientportal\.kareo\.com"
        ]
    },
    {
        "name": "Nextech",
        "patterns": [
            r"nextech\.com",
            r"myaestheticcare\.com",
            r"mynextpatient\.com"
        ]
    },
    {
        "name": "DrChrono",
        "patterns": [
            r"drchrono\.com",
            r"onpatient\.com"
        ]
    },
    {
        "name": "WebPT",
        "patterns": [
            r"webpt\.com",
            r"therabill\.com"
        ]
    },
    {
        "name": "SimplePractice",
        "patterns": [
            r"simplepractice\.com"
        ]
    },
    {
        "name": "TherapyNotes",
        "patterns": [
            r"therapynotes\.com"
        ]
    },
    {
        "name": "Jane App",
        "patterns": [
            r"janeapp\.com",
            r"\.jane\.app"
        ]
    },
    {
        "name": "Osmind",
        "patterns": [
            r"osmind\.org",
            r"osmind\.app"
        ]
    },
    {
        "name": "Dentrix / Dentrix Ascend",
        "patterns": [
            r"dentrix\.com",
            r"dentrixascend\.com"
        ]
    },
    {
        "name": "Curve Dental",
        "patterns": [
            r"curvedental\.com",
            r"curvehero\.com"
        ]
    },
    {
        "name": "Carestack",
        "patterns": [
            r"carestack\.com"
        ]
    },
    {
        "name": "ChiroTouch",
        "patterns": [
            r"chirotouch\.com",
            r"ctappointments"
        ]
    },
    {
        "name": "NextGen Healthcare",
        "patterns": [
            r"nextgen\.com",
            r"medfusion\.net"
        ]
    },
    {
        "name": "Allscripts / Veradigm",
        "patterns": [
            r"followmyhealth\.com",
            r"veradigm\.com",
            r"allscripts\.com"
        ]
    },
    {
        "name": "Elation Health",
        "patterns": [
            r"elationemr\.com",
            r"elationhealth\.com",
            r"passport\.elationhealth\.com"
        ]
    },
    {
        "name": "CharmHealth",
        "patterns": [
            r"charmhealth\.com",
            r"charmphr\.com"
        ]
    },
    {
        "name": "Practice Fusion",
        "patterns": [
            r"practicefusion\.com",
            r"patientfusion\.com"
        ]
    },
    {
        "name": "Greenway Health",
        "patterns": [
            r"greenwayhealth\.com",
            r"myhealthrecord\.com",
            r"primesuite"
        ]
    }
]

# Communication & Engagement Tool Signatures (Competitors / Webchat / SMS)
COMM_SIGNATURES = [
    {"name": "Podium", "patterns": [r"connect\.podium\.com", r"widget\.podium\.com", r"podium-widget", r"booking\.podium\.com", r"podium\.com"]},
    {"name": "Klara", "patterns": [r"klara\.com", r"patient\.klara\.com", r"klara-widget", r"klara\.js"]},
    {"name": "Weave", "patterns": [r"getweave\.com", r"weavecommunications\.com", r"weave\.com", r"weave-widget"]},
    {"name": "Emitrr", "patterns": [r"widget\.emitrr\.com", r"emitrr\.com", r"emitrr_chat"]},
    {"name": "Birdeye", "patterns": [r"tag\.birdeye\.com", r"birdeye\.com", r"bidirectional\.birdeye\.com"]},
    {"name": "Solutionreach", "patterns": [r"solutionreach\.com", r"srconversations\.com", r"limelight"]},
    {"name": "Well Health (Artera)", "patterns": [r"wellapp\.com", r"wellhealth\.com", r"artera\.io"]},
    {"name": "NexHealth", "patterns": [r"nexhealth\.com", r"nexhealth\.info", r"nexhealth-widget"]},
    {"name": "Curogram", "patterns": [r"curogram\.com"]},
    {"name": "Swell", "patterns": [r"swellcx\.com", r"swell-widget"]},
    {"name": "RevenueWell", "patterns": [r"revenuewell\.com"]},
    {"name": "LeadConnector (GoHighLevel)", "patterns": [r"leadconnectorhq\.com", r"msgsndr\.com", r"chat-widget\.js", r"leadconnector"]},
    {"name": "ApexChat", "patterns": [r"apexchat\.com"]},
    {"name": "Zingit", "patterns": [r"zingitmobile\.com"]},
    {"name": "OhMD", "patterns": [r"ohmd\.com"]},
    {"name": "Zocdoc", "patterns": [r"zocdoc\.com/widget", r"zocdoc\.com/booking"]},
    {"name": "Intercom", "patterns": [r"widget\.intercom\.io", r"intercom\.com"]},
    {"name": "Drift", "patterns": [r"js\.driftt\.com", r"drift\.com"]},
    {"name": "Zendesk", "patterns": [r"static\.zdassets\.com", r"zopim\.com", r"zendesk\.com"]},
    {"name": "LiveChat", "patterns": [r"livechatinc\.com", r"cdn\.livechatinc\.com"]},
    {"name": "Tidio", "patterns": [r"code\.tidio\.co", r"tidio\.com"]},
    {"name": "Tawk.to", "patterns": [r"embed\.tawk\.to", r"tawk\.to"]},
    {"name": "Crisp", "patterns": [r"client\.crisp\.chat"]},
    {"name": "HubSpot Chat", "patterns": [r"js\.hs-scripts\.com", r"conversations-embed"]},
    {"name": "Olark", "patterns": [r"olark\.com"]},
    {"name": "Freshchat", "patterns": [r"freshchat\.com", r"wchat\.freshchat\.com"]}
]

# Online Intake Providers
ONLINE_INTAKE_PATTERNS = [
    (r"intakeq\.com", "IntakeQ"),
    (r"jotform\.com", "Jotform"),
    (r"docusign\.net", "DocuSign"),
    (r"adobesign\.com|echosign\.com", "Adobe Sign"),
    (r"formdr\.com", "FormDr"),
    (r"formstack\.com", "Formstack"),
    (r"phreesia\.net", "Phreesia"),
    (r"patientportal\.advancedmd\.com/[^/]+/onlineintake", "AdvancedMD Online Intake"),
    (r"advancedmd\.com.*intake", "AdvancedMD Online Intake"),
    (r"typeform\.com", "Typeform")
]

# Doctor Credentials & Titles Patterns
CREDENTIALS_RE = re.compile(
    r"\b(?:MD|M\.D\.|DO|D\.O\.|DDS|D\.D\.S\.|DMD|D\.M\.D\.|FNP|FNP-C|FNP-BC|APRN|NP|PA-C|PA|DC|D\.C\.|DPM|D\.P\.M\.|OD|O\.D\.|PsyD|PhD|Ph\.D\.|LCSW|LMFT|LPC|PT|DPT)\b"
)
NAME_WITH_CRED_RE = re.compile(
    r"\b([A-Z][a-z]+(?:\s+[A-Z]\.?)?\s+[A-Z][a-z]+),?\s+(?:MD|M\.D\.|DO|D\.O\.|DDS|D\.D\.S\.|DMD|D\.M\.D\.|FNP|FNP-C|FNP-BC|APRN|NP|PA-C|PA|DC|D\.C\.|DPM|D\.P\.M\.|OD|O\.D\.|PsyD|PhD|Ph\.D\.|LCSW|LMFT|LPC)\b"
)
DR_NAME_RE = re.compile(
    r"\b(?:Dr\.|Doctor)\s+([A-Z][a-z]+(?:\s+[A-Z]\.?)?\s+[A-Z][a-z]+)\b"
)


def clean_domain(raw_domain):
    """Normalize input domain or URL to pure hostname."""
    if not raw_domain or not isinstance(raw_domain, str):
        return ""
    d = raw_domain.strip().lower()
    d = re.sub(r"^https?://", "", d)
    d = re.sub(r"^www\.", "", d)
    d = d.split("/")[0].split("?")[0].split("#")[0].strip()
    return d


def fetch_url(url, timeout=8):
    """Fetches a URL with robust headers and SSL fallback."""
    try:
        resp = requests.get(
            url,
            headers=HEADERS,
            timeout=timeout,
            verify=False,
            allow_redirects=True
        )
        if resp.status_code < 400 and len(resp.text) > 200:
            return resp.text, resp.url
    except Exception:
        pass
    return None, None


def fetch_site(domain, timeout=8):
    """Tries HTTPS first, then HTTP."""
    if not domain:
        return None, None
    for proto in ["https://", "https://www.", "http://", "http://www."]:
        html, final_url = fetch_url(f"{proto}{domain}", timeout=timeout)
        if html:
            return html, final_url
    return None, None


def extract_locations(soup, base_url, home_html):
    """
    Counts retail/clinic locations from:
    1. Schema.org JSON-LD
    2. Sub-location slugs (/locations/phoenix, /clinics/mesa)
    3. Addresses & ZIP codes across homepage, location pages, and contact pages
    4. Explicit text ('we have 3 convenient locations')
    """
    # Check explicit statement
    exp_m = EXPLICIT_LOC_RE.search(home_html)
    if exp_m:
        return exp_m.group(1)

    # Check JSON-LD
    json_ld_addresses = set()
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or "")
            items = data if isinstance(data, list) else [data]
            for item in items:
                if not isinstance(item, dict):
                    continue
                item_type = str(item.get("@type", "")).lower()
                if any(t in item_type for t in ["medical", "clinic", "hospital", "physician", "localbusiness"]):
                    if "address" in item:
                        json_ld_addresses.add(json.dumps(item["address"]))
                subs = item.get("department") or item.get("subOrganization") or item.get("location")
                if isinstance(subs, list):
                    for sub in subs:
                        if isinstance(sub, dict) and "address" in sub:
                            json_ld_addresses.add(json.dumps(sub["address"]))
        except Exception:
            continue
    if len(json_ld_addresses) > 1:
        return str(len(json_ld_addresses))

    # Check sub-location links
    sub_loc_paths = set()
    loc_subpages_to_crawl = []
    base_netloc = urlparse(base_url).netloc.lower()

    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        full_link = urljoin(base_url, href)
        parsed = urlparse(full_link)
        link_netloc = parsed.netloc.lower()

        if link_netloc != base_netloc and not link_netloc.endswith("." + base_netloc):
            continue

        path = parsed.path.lower()
        anchor = a.get_text().strip().lower()

        # Dedicated sublocation slug (e.g. /locations/dallas, /locations/frisco)
        if re.search(r"^/(?:locations?|clinics?|offices?)/[a-z0-9-]+(?:/[a-z0-9-]+)?/?$", path):
            if not any(skip in path for skip in ["contact", "about", "team", "privacy", "term", "portal", "schedule", "search", "faq"]):
                sub_loc_paths.add(path)

        # General location / contact pages
        elif any(k in path or k in anchor for k in ["/locations", "/location", "/our-locations", "locations", "clinics", "offices", "/contact", "/contacts"]):
            if full_link not in loc_subpages_to_crawl and len(loc_subpages_to_crawl) < 3:
                loc_subpages_to_crawl.append(full_link)

    if len(sub_loc_paths) >= 2:
        return str(len(sub_loc_paths))

    # Extract addresses & ZIPs from homepage
    home_text = soup.get_text(separator=" ")
    found_zips = set(STATE_ZIP_RE.findall(home_text))
    found_streets = set(STREET_ADDR_RE.findall(home_text))

    # Crawl discovered location/contact subpages
    for subpage in loc_subpages_to_crawl:
        sub_html, _ = fetch_url(subpage, timeout=5)
        if sub_html:
            sub_soup = BeautifulSoup(sub_html, "html.parser")
            sub_text = sub_soup.get_text(separator=" ")
            found_zips.update(STATE_ZIP_RE.findall(sub_text))
            found_streets.update(STREET_ADDR_RE.findall(sub_text))

            # Check explicit text in subpage
            exp_sub = EXPLICIT_LOC_RE.search(sub_text)
            if exp_sub:
                return exp_sub.group(1)

    distinct_count = max(len(found_zips), len(found_streets))
    if distinct_count > 0:
        return str(distinct_count)

    # If phone numbers or address exists, at least 1 retail location
    if re.search(r"\b(?:\+?1[-.]?)?\(?[2-9]\d{2}\)?[-.\s]?\d{3}[-.\s]?\d{4}\b", home_text):
        return "1"

    return "Unknown"


def extract_tech_stack(soup, base_url, home_html, full_subpages_html):
    """
    Identifies EHR / EMR / Practice Management system:
    Checks patient portal links, bill pay, online scheduling, and scripts.
    """
    combined_html = home_html + " " + " ".join(full_subpages_html)
    
    # Check all href links
    all_hrefs = [a["href"].strip() for a in soup.find_all("a", href=True)]
    for subpage_html in full_subpages_html:
        sub_soup = BeautifulSoup(subpage_html, "html.parser")
        all_hrefs.extend([a["href"].strip() for a in sub_soup.find_all("a", href=True)])

    # Check script tags
    all_scripts = [s.get("src", "") for s in soup.find_all("script", src=True)]
    all_iframes = [i.get("src", "") for i in soup.find_all("iframe", src=True)]

    search_targets = all_hrefs + all_scripts + all_iframes

    for target in search_targets:
        if not target:
            continue
        target_lower = target.lower()
        for ehr in EHR_SIGNATURES:
            for pattern in ehr["patterns"]:
                if re.search(pattern, target_lower):
                    return ehr["name"]

    # Check in combined HTML
    for ehr in EHR_SIGNATURES:
        for pattern in ehr["patterns"]:
            if re.search(pattern, combined_html, re.I):
                return ehr["name"]

    # Check for keywords like 'MyChart' or 'Healow' or 'AdvancedMD' in visible anchor text
    for a in soup.find_all("a"):
        text = a.get_text().strip().lower()
        if "mychart" in text:
            return "Epic (MyChart)"
        if "healow" in text:
            return "eClinicalWorks (Healow)"
        if "advancedmd" in text:
            return "AdvancedMD"
        if "athena" in text:
            return "Athenahealth"

    return "Unknown"


def extract_communication_tools(soup, home_html, full_subpages_html):
    """
    Identifies competitor communication tools, webchat, and two-way texting widgets
    (e.g., Klara, Podium, Weave, Emitrr, Birdeye, etc.).
    """
    combined_html = home_html + " " + " ".join(full_subpages_html)

    # 1. Inspect script sources & iframes
    sources = [s.get("src", "") for s in soup.find_all("script", src=True)]
    sources += [i.get("src", "") for i in soup.find_all("iframe", src=True)]
    sources += [a.get("href", "") for a in soup.find_all("a", href=True)]

    detected = []
    for src in sources:
        src_lower = src.lower()
        for tool in COMM_SIGNATURES:
            for pat in tool["patterns"]:
                if re.search(pat, src_lower):
                    if tool["name"] not in detected:
                        detected.append(tool["name"])

    # 2. Inspect raw HTML
    for tool in COMM_SIGNATURES:
        if tool["name"] in detected:
            continue
        for pat in tool["patterns"]:
            if re.search(pat, combined_html, re.I):
                if tool["name"] not in detected:
                    detected.append(tool["name"])

    if detected:
        return ", ".join(detected)
    return "Unknown"


def extract_providers(soup, base_url, home_html):
    """
    Estimates total number of healthcare providers (MD, DO, DDS, NP, PA, etc.)
    found under About Us > Team or Providers tabs.
    """
    team_subpages = []
    base_netloc = urlparse(base_url).netloc.lower()

    # Discover team/providers subpages
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        full_link = urljoin(base_url, href)
        parsed = urlparse(full_link)
        link_netloc = parsed.netloc.lower()

        if link_netloc != base_netloc and not link_netloc.endswith("." + base_netloc):
            continue

        path = parsed.path.lower()
        anchor = a.get_text().strip().lower()

        if any(k in path or k in anchor for k in [
            "team", "provider", "doctor", "physician", "practitioner", "therapist",
            "staff", "meet-our", "about-us/team", "about-us/providers"
        ]):
            if not any(skip in path for skip in ["privacy", "term", "career", "job", "employment"]):
                if full_link not in team_subpages and len(team_subpages) < 3:
                    team_subpages.append(full_link)

    # Pages to check: team subpages first, then homepage
    pages_to_check = []
    for team_url in team_subpages:
        t_html, _ = fetch_url(team_url, timeout=6)
        if t_html:
            pages_to_check.append(t_html)
    if not pages_to_check:
        pages_to_check.append(home_html)

    all_provider_names = set()

    for p_html in pages_to_check:
        p_soup = BeautifulSoup(p_html, "html.parser")

        # 1. JSON-LD Physician / Person
        for script in p_soup.find_all("script", type="application/ld+json"):
            try:
                data = json.loads(script.string or "")
                items = data if isinstance(data, list) else [data]
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    itype = str(item.get("@type", "")).lower()
                    if any(t in itype for t in ["physician", "person", "dentist"]):
                        p_name = item.get("name")
                        if p_name and isinstance(p_name, str):
                            all_provider_names.add(p_name.strip())
            except Exception:
                pass

        # 2. Headings & provider card text
        for el in p_soup.find_all(["h1", "h2", "h3", "h4", "h5", "strong", "p"]):
            txt = el.get_text().strip()
            if not txt or len(txt) > 80:
                continue

            # Check Dr. Name
            dr_m = DR_NAME_RE.search(txt)
            if dr_m:
                cand = dr_m.group(0).strip()
                # filter out non-person words
                if not any(skip in cand.lower() for skip in ["schedule", "contact", "appointment", "about", "welcome"]):
                    all_provider_names.add(cand)

            # Check Name, MD / DO / DDS / NP / PA
            cred_m = NAME_WITH_CRED_RE.search(txt)
            if cred_m:
                cand = cred_m.group(0).strip()
                if not any(skip in cand.lower() for skip in ["contact", "service", "review", "location"]):
                    all_provider_names.add(cand)

    # Filter out empty or duplicate normalized names
    filtered = set()
    for name in all_provider_names:
        norm = re.sub(r"^(?:Dr\.|Doctor)\s+", "", name, flags=re.I).split(",")[0].strip()
        norm = CREDENTIALS_RE.sub("", norm).strip()
        if len(norm.split()) >= 2:
            filtered.add(norm)

    if filtered:
        return str(len(filtered))
    return "Unknown"


def extract_reviews(company_name, domain, soup, home_html):
    """
    Finds total Google review count and average rating.
    1. Checks Schema.org AggregateRating on site.
    2. Checks on-page review widgets & rating badges.
    3. Falls back to search query for Company Name Google reviews.
    """
    # 1. Schema.org AggregateRating
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or "")
            items = data if isinstance(data, list) else [data]
            for item in items:
                if not isinstance(item, dict):
                    continue
                agg = item.get("aggregateRating")
                if isinstance(agg, dict):
                    rating = agg.get("ratingValue")
                    count = agg.get("reviewCount") or agg.get("ratingCount")
                    if rating and count:
                        try:
                            r_val = round(float(rating), 1)
                            c_val = int(count)
                            if 0 < r_val <= 5.0 and c_val > 0:
                                return f"{r_val} stars ({c_val} reviews)"
                        except Exception:
                            pass
        except Exception:
            pass

    # 2. Text badges & widgets on homepage
    patterns = [
        r"(\d(?:\.\d)?)\s*(?:stars?|/5|\s*★|\s*out of 5)\s*(?:based on|\(|over)?\s*(\d[\d,]*)\s*(?:google\s+)?reviews?",
        r"(\d[\d,]*)\s+google reviews\s*[-–•|]\s*(\d(?:\.\d)?)\s*(?:stars?|rating)?",
        r"google rating:\s*(\d(?:\.\d)?)\s*\((\d[\d,]*)\s*reviews?\)",
        r"rating of\s+(\d(?:\.\d)?)\s*(?:out of 5)?.*?(\d[\d,]*)\s*reviews?"
    ]
    for p in patterns:
        m = re.search(p, home_html, re.I)
        if m:
            g1, g2 = m.group(1).replace(",", ""), m.group(2).replace(",", "")
            try:
                f1, f2 = float(g1), float(g2)
                if f1 <= 5.0 and f2 > 0:
                    return f"{round(f1, 1)} stars ({int(f2)} reviews)"
                elif f2 <= 5.0 and f1 > 0:
                    return f"{round(f2, 1)} stars ({int(f1)} reviews)"
            except Exception:
                pass

    # 3. Search query fallback for Google Reviews
    if company_name:
        clean_company = re.sub(r",?\s*(?:LLC|INC\.?|PC|PLLC|L\.L\.C\.|P\.C\.|ENCOUNTER)\b", "", company_name, flags=re.I).strip()
        search_query = f"{clean_company} reviews"
        try:
            r = requests.get(
                "https://html.duckduckgo.com/html/",
                params={"q": search_query},
                headers=HEADERS,
                timeout=5
            )
            if r.status_code == 200:
                s_soup = BeautifulSoup(r.text, "html.parser")
                snippets = [sn.get_text().strip() for sn in s_soup.find_all(class_="result__snippet")]
                combined = " ".join(snippets)

                m_search = re.search(r"(\d[\d,]*)\s+(?:customer\s+|patient\s+|google\s+)?reviews\s+(?:with an average rating of|rated)\s+([0-5](?:\.\d+)?)", combined, re.I)
                if m_search:
                    return f"{round(float(m_search.group(2)), 1)} stars ({m_search.group(1)} reviews)"

                m_search2 = re.search(r"average rating of\s+([0-5](?:\.\d+)?)\s*(?:out of 5)?\s*stars?.*?(\d[\d,]*)\s*reviews?", combined, re.I)
                if m_search2:
                    return f"{round(float(m_search2.group(1)), 1)} stars ({m_search2.group(2)} reviews)"

                m_search3 = re.search(r"Read\s+(\d[\d,]*)\s+customer reviews.*?([0-5](?:\.\d+)?)\s*(?:out of 5|stars|★)", combined, re.I)
                if m_search3:
                    return f"{round(float(m_search3.group(2)), 1)} stars ({m_search3.group(1)} reviews)"
        except Exception:
            pass

    return "Unknown"


def extract_patient_forms(soup, base_url, home_html):
    """
    Determines whether the customer is using patient forms on the website
    (under patient resources, patient forms section, digital intake, or PDF forms).
    """
    online_intakes = []
    pdf_forms = []
    has_forms_page = False

    all_links = soup.find_all("a", href=True)
    base_netloc = urlparse(base_url).netloc.lower()

    # Discover forms subpages
    forms_subpages = []
    for a in all_links:
        href = a["href"].strip()
        full_link = urljoin(base_url, href)
        parsed = urlparse(full_link)
        path = parsed.path.lower()
        anchor = a.get_text().strip().lower()

        # Check online intake integrations
        for pat, name in ONLINE_INTAKE_PATTERNS:
            if re.search(pat, href, re.I):
                if name not in online_intakes:
                    online_intakes.append(name)

        # Check PDF forms
        if path.endswith(".pdf"):
            if any(k in path or k in anchor for k in ["form", "packet", "intake", "registration", "new-patient", "paperwork", "history", "consent"]):
                pdf_forms.append(full_link)

        # Check forms pages
        if any(k in path or k in anchor for k in ["/patient-forms", "/forms", "/patient-resources/forms", "/new-patient-forms", "/patient-resources", "/patient-center"]):
            has_forms_page = True
            link_netloc = parsed.netloc.lower()
            if (link_netloc == base_netloc or link_netloc.endswith("." + base_netloc)) and len(forms_subpages) < 2:
                if full_link not in forms_subpages:
                    forms_subpages.append(full_link)

    # Inspect discovered forms subpage
    for f_url in forms_subpages:
        f_html, _ = fetch_url(f_url, timeout=5)
        if f_html:
            f_soup = BeautifulSoup(f_html, "html.parser")
            for sub_a in f_soup.find_all("a", href=True):
                sub_href = sub_a["href"].strip()
                for pat, name in ONLINE_INTAKE_PATTERNS:
                    if re.search(pat, sub_href, re.I):
                        if name not in online_intakes:
                            online_intakes.append(name)
                if sub_href.lower().endswith(".pdf"):
                    pdf_forms.append(sub_href)

    # Determine status
    if online_intakes and pdf_forms:
        return f"Yes (Online intake via {online_intakes[0]} & downloadable PDF forms)"
    elif online_intakes:
        return f"Yes (Online intake via {online_intakes[0]})"
    elif pdf_forms:
        return f"Yes (Downloadable PDF forms found)"
    elif has_forms_page:
        return "Yes (Patient forms page available)"
    else:
        return "Unknown"


def research_company(company_name, raw_website, timeout=8):
    """
    Researches a single company domain and returns structured dictionary
    along with exact prompt formatted summary.
    """
    domain = clean_domain(raw_website)
    
    if not domain or domain in ["nan", "none", "null"]:
        summary_text = (
            "- Number of Locations: Unknown\n"
            "- Tech Stack: Unknown\n"
            "- Current communication/engagement tools: Unknown\n"
            "- Number of Providers: Unknown\n"
            "- Reviews: Unknown\n"
            "- Patient Forms: Unknown"
        )
        return {
            "Company Name": company_name,
            "Website": raw_website,
            "Cleaned Domain": "",
            "Number of Locations": "Unknown",
            "Tech Stack": "Unknown",
            "Current communication/engagement tools": "Unknown",
            "Number of Providers": "Unknown",
            "Reviews": "Unknown",
            "Patient Forms": "Unknown",
            "Sales Research Summary": summary_text
        }

    # Fetch homepage
    home_html, final_url = fetch_site(domain, timeout=timeout)
    if not home_html:
        summary_text = (
            "- Number of Locations: Unknown\n"
            "- Tech Stack: Unknown\n"
            "- Current communication/engagement tools: Unknown\n"
            "- Number of Providers: Unknown\n"
            "- Reviews: Unknown\n"
            "- Patient Forms: Unknown"
        )
        return {
            "Company Name": company_name,
            "Website": raw_website,
            "Cleaned Domain": domain,
            "Number of Locations": "Unknown",
            "Tech Stack": "Unknown",
            "Current communication/engagement tools": "Unknown",
            "Number of Providers": "Unknown",
            "Reviews": "Unknown",
            "Patient Forms": "Unknown",
            "Sales Research Summary": summary_text
        }

    soup = BeautifulSoup(home_html, "html.parser")
    base_url = final_url or f"https://{domain}"

    # Pre-crawl key subpages (portal, contact, team) to assist tech stack & comm tools detection
    full_subpages_html = []
    base_netloc = urlparse(base_url).netloc.lower()
    discovered_subpages = []
    
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        full_link = urljoin(base_url, href)
        parsed = urlparse(full_link)
        if parsed.netloc.lower() == base_netloc or parsed.netloc.lower().endswith("." + base_netloc):
            p_lower = parsed.path.lower()
            if any(k in p_lower for k in ["/portal", "/patient", "/login", "/schedule", "/pay", "/contact", "/team"]):
                if full_link not in discovered_subpages and len(discovered_subpages) < 3:
                    discovered_subpages.append(full_link)

    for sp_url in discovered_subpages:
        sp_html, _ = fetch_url(sp_url, timeout=5)
        if sp_html:
            full_subpages_html.append(sp_html)

    # 1. Number of Locations
    locations = extract_locations(soup, base_url, home_html)

    # 2. Tech Stack (EHR / EMR / PM)
    tech_stack = extract_tech_stack(soup, base_url, home_html, full_subpages_html)

    # 3. Current communication/engagement tools
    comm_tools = extract_communication_tools(soup, home_html, full_subpages_html)

    # 4. Number of Providers
    providers = extract_providers(soup, base_url, home_html)

    # 5. Reviews
    reviews = extract_reviews(company_name, domain, soup, home_html)

    # 6. Patient Forms
    patient_forms = extract_patient_forms(soup, base_url, home_html)

    # Format Output strictly as required by prompt
    summary_text = (
        f"- Number of Locations: {locations}\n"
        f"- Tech Stack: {tech_stack}\n"
        f"- Current communication/engagement tools: {comm_tools}\n"
        f"- Number of Providers: {providers}\n"
        f"- Reviews: {reviews}\n"
        f"- Patient Forms: {patient_forms}"
    )

    return {
        "Company Name": company_name,
        "Website": raw_website,
        "Cleaned Domain": domain,
        "Number of Locations": locations,
        "Tech Stack": tech_stack,
        "Current communication/engagement tools": comm_tools,
        "Number of Providers": providers,
        "Reviews": reviews,
        "Patient Forms": patient_forms,
        "Sales Research Summary": summary_text
    }


def main():
    parser = argparse.ArgumentParser(description="Emitrr Sales Research Analyst Tool")
    parser.add_argument("--input", "-i", default="AdvancedMD FHIR - Domains.csv", help="Input CSV filepath")
    parser.add_argument("--output", "-o", default="sales_research_output.csv", help="Output CSV filepath")
    parser.add_argument("--limit", "-n", type=int, default=None, help="Limit number of rows to process")
    parser.add_argument("--threads", "-w", type=int, default=10, help="Number of concurrent worker threads")
    parser.add_argument("--timeout", "-t", type=int, default=8, help="HTTP request timeout in seconds")
    parser.add_argument("--resume", action="store_true", default=True, help="Auto-resume from existing output CSV")
    args = parser.parse_args()

    # Resolve paths relative to working directory or script directory
    script_dir = os.path.dirname(os.path.abspath(__file__))
    input_path = args.input if os.path.isabs(args.input) else os.path.join(script_dir, args.input)
    output_path = args.output if os.path.isabs(args.output) else os.path.join(script_dir, args.output)

    if not os.path.exists(input_path):
        print(f"Error: Input file '{input_path}' not found.")
        sys.exit(1)

    print(f"Loading input data from: {input_path}")
    df = pd.read_csv(input_path)

    # Detect Company Name and Website columns
    name_col = "Company Name" if "Company Name" in df.columns else df.columns[0]
    web_col = "Website" if "Website" in df.columns else df.columns[1]

    if args.limit:
        df = df.head(args.limit)

    total_rows = len(df)
    print(f"Total companies to research: {total_rows}")

    # Resume support: check already processed domains
    processed_domains = set()
    existing_results = []
    if os.path.exists(output_path) and args.resume:
        try:
            prev_df = pd.read_csv(output_path)
            if "Cleaned Domain" in prev_df.columns:
                processed_domains = set(prev_df["Cleaned Domain"].dropna().str.lower().tolist())
                existing_results = prev_df.to_dict("records")
                print(f"Resuming: Found {len(processed_domains)} already processed domains in '{output_path}'.")
        except Exception as e:
            print(f"Warning: Could not read previous output file for resume: {e}")

    # Filter rows to process
    rows_to_process = []
    for idx, row in df.iterrows():
        comp_name = str(row.get(name_col, "") or "").strip()
        web_val = str(row.get(web_col, "") or "").strip()
        c_dom = clean_domain(web_val)
        if c_dom and c_dom in processed_domains:
            continue
        rows_to_process.append((comp_name, web_val))

    print(f"New companies to process: {len(rows_to_process)} across {args.threads} worker threads")

    if not rows_to_process:
        print("All records have already been processed! Output file is up to date.")
        return

    results = list(existing_results)
    save_counter = 0

    with ThreadPoolExecutor(max_workers=args.threads) as executor:
        future_to_item = {
            executor.submit(research_company, item[0], item[1], args.timeout): item
            for item in rows_to_process
        }

        with tqdm(total=len(rows_to_process), desc="Researching Companies", unit="co") as pbar:
            for future in as_completed(future_to_item):
                item = future_to_item[future]
                try:
                    res = future.result()
                    results.append(res)
                except Exception as e:
                    print(f"\nError processing '{item[0]}': {e}")
                finally:
                    pbar.update(1)
                    save_counter += 1

                # Periodically checkpoint results every 10 items
                if save_counter % 10 == 0:
                    out_df = pd.DataFrame(results)
                    out_df.to_csv(output_path, index=False)

    # Final Save
    out_df = pd.DataFrame(results)
    out_df.to_csv(output_path, index=False)
    print(f"\nCompleted! Saved {len(results)} researched companies to: {output_path}")


if __name__ == "__main__":
    main()
