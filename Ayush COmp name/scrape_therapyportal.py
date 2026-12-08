#!/usr/bin/env python3
"""
TherapyPortal Practice Name Scraper (Colab Reference Implementation)
Mirrors the Colab notebook logic using Selenium + ChromeDriverManager
for 'TherapyPortal EHR Data - Ahrefs - Top Pages.csv'.
"""

import os
import re
import sys
import time
import argparse
import pandas as pd
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.support.ui import WebDriverWait
from selenium.common.exceptions import TimeoutException
from webdriver_manager.chrome import ChromeDriverManager

BASE_DIR = "/Users/sonusingh/Emitrr-Works-Tools/Ayush COmp name"
URL_COLUMN = "URL"
ELEMENT_ID = "ctl00_ctl00_BodyContent_FooterPracticeName"
BATCH_SIZE = 100
DEFAULT_INPUT = os.path.join(BASE_DIR, "TherapyPortal EHR Data - Ahrefs - Top Pages.csv")
DEFAULT_OUTPUT = os.path.join(BASE_DIR, "therapyportal_practice_names.csv")


def extract_slug(url: str) -> str:
    if not isinstance(url, str):
        return ""
    m = re.search(r"therapyportal\.com/(?:p/)?([^/?#]+)", url.strip(), re.I)
    return m.group(1).lower() if m else url.strip().lower()


def scrape_practice_name(driver, url: str) -> str:
    try:
        if pd.isna(url) or not str(url).strip():
            return "Empty URL"

        driver.get(str(url).strip())

        if "just a moment" in (driver.title or "").lower():
            return "Cloudflare Challenge"

        element = WebDriverWait(driver, 10).until(
            lambda d: d.find_element(By.ID, ELEMENT_ID)
        )
        return element.get_attribute("innerText").strip()
    except TimeoutException:
        return "Element Not Found"
    except Exception as e:
        return f"Error: {str(e)[:150]}"


def main():
    parser = argparse.ArgumentParser(description="TherapyPortal Scraper (Colab Reference)")
    parser.add_argument("-i", "--input", default=DEFAULT_INPUT, help="Input CSV or Excel file")
    parser.add_argument("-o", "--output", default=DEFAULT_OUTPUT, help="Output CSV file")
    parser.add_argument("--no-headless", action="store_true", help="Run Chrome with visible UI")
    parser.add_argument("--limit", type=int, default=None, help="Limit rows for testing")
    args = parser.parse_args()

    if not os.path.exists(args.input):
        print(f"Error: Input file not found: {args.input}")
        sys.exit(1)

    if args.input.endswith((".xlsx", ".xls")):
        df = pd.read_excel(args.input)
    else:
        df = pd.read_csv(args.input)

    if args.limit:
        df = df.head(args.limit)

    options = Options()
    if not args.no_headless:
        options.add_argument("--headless")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--disable-gpu")
    options.add_argument("--window-size=1920,1080")

    chrome_service = Service(ChromeDriverManager().install())
    driver = webdriver.Chrome(service=chrome_service, options=options)

    results = []
    slug_cache = {}
    try:
        for i, url in enumerate(df[URL_COLUMN], start=1):
            slug = extract_slug(url)
            if slug and slug in slug_cache:
                result = slug_cache[slug]
            else:
                result = scrape_practice_name(driver, url)
                if result == "Cloudflare Challenge":
                    if not args.no_headless:
                        print(f"\n[BLOCKED] Cloudflare challenge at row {i}: {url}")
                        print("Run with --no-headless and complete the verification in Chrome.")
                        break
                    else:
                        print(f"\n[PAUSED] Cloudflare challenge at {url}. Complete it in Chrome, then press ENTER...")
                        input()
                        result = scrape_practice_name(driver, url)
                if result not in ("Element Not Found", "Empty URL", "Cloudflare Challenge") and not result.startswith("Error:") and slug:
                    slug_cache[slug] = result

            results.append(result)
            print(f"{i}/{len(df)} | {result}")

            if i % BATCH_SIZE == 0 or i == len(df):
                print(f"\n---> Batch completed. Saving progress for the first {i} rows... <---")
                df_temp = df.copy().iloc[:len(results)]
                df_temp["Practice Name"] = results
                df_temp.to_csv(args.output, index=False)
                print(f"Saved progress to {args.output}\n")

            time.sleep(1)
    finally:
        driver.quit()

    if len(results) == len(df):
        df["Practice Name"] = results
        df.to_csv(args.output, index=False)
        print(f"\nScraping completed! Saved to: {args.output}")


if __name__ == "__main__":
    main()
