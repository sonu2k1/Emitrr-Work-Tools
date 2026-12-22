"""
Chiropractic Practice Name & Domain Scraper (USA State-Targeted).

Uses Valentin.app geocoding + Playwright Google Maps localized search
for "Best chiropractic practices in <city/state>" (with web search fallback),
extracting Practice Name, Domain, Rating, Reviews, State, and Location.
"""

import re
import urllib.parse
from typing import Callable, Dict, List, Optional, Set, Tuple
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright

from valentin import geocode_location

EXCLUDED_DOMAINS = {
    "yelp.com", "healthgrades.com", "zocdoc.com", "vitals.com", "webmd.com",
    "doximity.com", "linkedin.com", "facebook.com", "instagram.com", "twitter.com",
    "x.com", "wikipedia.org", "youtube.com", "google.com", "mapquest.com",
    "yellowpages.com", "superpages.com", "bbb.org", "indeed.com", "glassdoor.com",
    "usnews.com", "carecredit.com", "valentin.app", "reddit.com", "quora.com",
    "patch.com", "chamberofcommerce.com", "bizapedia.com", "buzzfile.com",
    "apple.com", "bing.com", "yahoo.com", "duckduckgo.com", "tripadvisor.com",
    "groupon.com", "angi.com", "thumbtack.com", "nextdoor.com", "whitepages.com",
    "dexknows.com", "citysearch.com", "manta.com", "chirodirectory.com",
    "acatoday.org", "spineuniverse.com", "chiroeco.com", "threebestrated.com",
    "expertise.com", "findatopdoc.com", "sharecare.com", "opencare.com",
    "birdeye.com", "trustpilot.com", "alignable.com", "foursquare.com",
}

CHIRO_QUERY_TEMPLATES = [
    "Best chiropractic practices in {location}",
    "Top rated chiropractor in {location}",
]


def clean_domain(url_or_domain: str) -> str:
    if not url_or_domain:
        return ""
    if "://" not in url_or_domain:
        url_or_domain = "http://" + url_or_domain
    try:
        parsed = urlparse(url_or_domain)
        domain = parsed.netloc.lower().strip()
        if domain.startswith("www."):
            domain = domain[4:]
        return domain.split(":")[0]
    except Exception:
        return ""


def is_valid_practice_domain(domain: str) -> bool:
    if not domain or len(domain) < 4 or "." not in domain:
        return False
    if any(domain == ex or domain.endswith("." + ex) for ex in EXCLUDED_DOMAINS):
        return False
    if domain.endswith((".gov", ".edu.cn", ".pdf", ".jpg", ".png", ".svg")):
        return False
    return True


def clean_practice_name(name: str) -> str:
    if not name:
        return ""
    name = re.sub(
        r"\s*[-\u2013|•·:]\s*(Home|Welcome|About Us|Official Site|Contact Us|Best Chiropractor|Top Rated|Reviews|Near Me).*$",
        "",
        name,
        flags=re.IGNORECASE,
    )
    return re.sub(r"\s+", " ", name).strip(' "\'`-,:')


def parse_rating_reviews(card) -> Tuple[Optional[float], int]:
    """Extract (rating, review_count) from a Google Maps result card."""
    rating = None
    reviews = 0
    try:
        r_el = card.query_selector("span.MW4etd")
        if r_el:
            txt = r_el.inner_text().strip().replace(",", ".")
            rating = float(txt)
        rev_el = card.query_selector("span.UY7F9")
        if rev_el:
            m = re.search(r"([\d,]+)", rev_el.inner_text())
            if m:
                reviews = int(m.group(1).replace(",", ""))
        if rating is None:
            aria_el = card.query_selector('span[role="img"][aria-label*="star" i]')
            if aria_el:
                aria = aria_el.get_attribute("aria-label") or ""
                m_r = re.search(r"([\d.]+)\s*star", aria, re.I)
                m_c = re.search(r"([\d,]+)\s*review", aria, re.I)
                if m_r:
                    rating = float(m_r.group(1))
                if m_c:
                    reviews = int(m_c.group(1).replace(",", ""))
    except Exception:
        pass
    return rating, reviews


class ChiropracticScraper:
    def __init__(self, headless: bool = True):
        self.headless = headless
        self.headers = {
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            "Accept-Language": "en-US,en;q=0.9",
        }

    def scrape_location(
        self,
        location: str,
        state_name: str,
        limit: int = 100,
        seen_domains: Optional[Set[str]] = None,
        seen_names: Optional[Set[str]] = None,
        progress_callback: Optional[Callable] = None,
    ) -> List[Dict]:
        results: List[Dict] = []
        if seen_domains is None:
            seen_domains = set()
        if seen_names is None:
            seen_names = set()

        geo = geocode_location(location)
        lat, lng = geo["lat"], geo["lng"]
        resolved_loc = geo["address"]

        if progress_callback:
            progress_callback(f"[cyan]Valentin.app:[/] Geocoded [green]{resolved_loc}[/] ({lat:.4f}, {lng:.4f})")

        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=self.headless)
                context = browser.new_context(user_agent=self.headers["User-Agent"], locale="en-US")
                page = context.new_page()

                for tmpl in CHIRO_QUERY_TEMPLATES:
                    if len(results) >= limit:
                        break
                    query = tmpl.format(location=location)
                    maps_url = f"https://www.google.com/maps/search/{urllib.parse.quote(query)}/@{lat},{lng},12z"
                    page.goto(maps_url, timeout=30000)
                    page.wait_for_timeout(2500)

                    # Scroll feed to load up to ~60-100 cards
                    feed = page.query_selector('div[role="feed"]')
                    if feed:
                        prev_count = 0
                        stagnant = 0
                        for _ in range(20):
                            page.evaluate('el = document.querySelector("div[role=feed]"); if(el) el.scrollTop += 3500;')
                            page.wait_for_timeout(850)
                            curr_places = page.query_selector_all('div[role="article"], div.Nv2PK')
                            if len(curr_places) == prev_count:
                                stagnant += 1
                                if stagnant >= 3:
                                    break
                            else:
                                stagnant = 0
                            prev_count = len(curr_places)
                            if page.query_selector('span:has-text("You\'ve reached the end of the list")'):
                                break
                            if len(curr_places) >= limit * 2:
                                break

                    places = page.query_selector_all('div[role="article"], div.Nv2PK')
                    cards_to_inspect = []

                    # Pass 1: direct website link on card
                    for place in places:
                        if len(results) >= limit:
                            break
                        name_el = place.query_selector('.qBF1Pd, .fontHeadlineSmall, [class*="headline"]')
                        raw_name = name_el.inner_text().strip() if name_el else ""
                        name = clean_practice_name(raw_name)
                        if not name:
                            continue

                        rating, reviews = parse_rating_reviews(place)
                        web_el = place.query_selector('a[data-value="Website"], a[aria-label*="website" i], a.lcr4fd')
                        href = web_el.get_attribute("href") if web_el else ""
                        domain = clean_domain(href)

                        if is_valid_practice_domain(domain):
                            norm_name = name.lower()
                            if domain not in seen_domains and norm_name not in seen_names:
                                seen_domains.add(domain)
                                seen_names.add(norm_name)
                                item = {
                                    "Practice Name": name,
                                    "Domain": domain,
                                    "Rating": rating if rating is not None else "",
                                    "Reviews": reviews,
                                    "State": state_name,
                                    "Location": location,
                                    "Website URL": f"https://{domain}",
                                    "Source": "Google Maps",
                                }
                                results.append(item)
                                if progress_callback:
                                    progress_callback(item)
                        elif not domain and len(cards_to_inspect) < 20:
                            cards_to_inspect.append((place, name, rating, reviews))

                    # Pass 2: click cards without direct website button
                    for place, name, rating, reviews in cards_to_inspect:
                        if len(results) >= limit:
                            break
                        try:
                            place.click(timeout=1200)
                            page.wait_for_timeout(600)
                            detail_web = page.query_selector('a[data-item-id="authority"], a[aria-label*="website" i]')
                            if detail_web:
                                href = detail_web.get_attribute("href") or ""
                                domain = clean_domain(href)
                                if is_valid_practice_domain(domain):
                                    norm_name = name.lower()
                                    if domain not in seen_domains and norm_name not in seen_names:
                                        seen_domains.add(domain)
                                        seen_names.add(norm_name)
                                        item = {
                                            "Practice Name": name,
                                            "Domain": domain,
                                            "Rating": rating if rating is not None else "",
                                            "Reviews": reviews,
                                            "State": state_name,
                                            "Location": location,
                                            "Website URL": f"https://{domain}",
                                            "Source": "Google Maps",
                                        }
                                        results.append(item)
                                        if progress_callback:
                                            progress_callback(item)
                        except Exception:
                            pass

                browser.close()
        except Exception as exc:
            if progress_callback:
                progress_callback(f"[yellow]Maps note ({location}):[/] {str(exc)[:90]}")

        return results

    def fallback_web_search(
        self,
        state_name: str,
        limit: int = 50,
        seen_domains: Optional[Set[str]] = None,
        seen_names: Optional[Set[str]] = None,
    ) -> List[Dict]:
        """Fallback Yahoo/DuckDuckGo search if Google Maps yields too few results."""
        results: List[Dict] = []
        if seen_domains is None:
            seen_domains = set()
        if seen_names is None:
            seen_names = set()

        query = f"Best chiropractic practices in {state_name} USA"
        url = f"https://search.yahoo.com/search?p={urllib.parse.quote(query)}&n=30"
        try:
            r = requests.get(url, headers=self.headers, timeout=10)
            if r.status_code == 200:
                soup = BeautifulSoup(r.text, "html.parser")
                for a in soup.select("div.algo h3 a, h3.title a"):
                    if len(results) >= limit:
                        break
                    href = a.get("href", "")
                    # Unwrap Yahoo redirect /RU=.../
                    m_ru = re.search(r"/RU=([^/]+)/", href)
                    if m_ru:
                        href = urllib.parse.unquote(m_ru.group(1))
                    domain = clean_domain(href)
                    name = clean_practice_name(a.get_text(" ", strip=True))
                    if name and is_valid_practice_domain(domain):
                        norm = name.lower()
                        if domain not in seen_domains and norm not in seen_names:
                            seen_domains.add(domain)
                            seen_names.add(norm)
                            results.append({
                                "Practice Name": name,
                                "Domain": domain,
                                "Rating": "",
                                "Reviews": 0,
                                "State": state_name,
                                "Location": state_name,
                                "Website URL": f"https://{domain}",
                                "Source": "Web Search Fallback",
                            })
        except Exception:
            pass
        return results
