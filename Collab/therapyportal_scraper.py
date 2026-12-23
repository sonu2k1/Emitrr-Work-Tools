#!/usr/bin/env python3
"""
TherapyPortal Practice Name Scraper (Adapted from Google Colab Notebook)
Extracts Practice Name from element ID 'ctl00_ctl00_BodyContent_FooterPracticeName'
for each URL in the input CSV/Excel file.
"""

import os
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

URL_COLUMN = "URL"
ELEMENT_ID = "ctl00_ctl00_BodyContent_FooterPracticeName"
BATCH_SIZE = 100
DEFAULT_INPUT = "/Users/sonusingh/Emitrr-Works-Tools/Collab/input_urls.csv"
DEFAULT_OUTPUT = "/Users/sonusingh/Emitrr-Works-Tools/Collab/therapyportal_practice_names.csv"


def scrape_practice_name(driver, url):
    try:
        if pd.isna(url) or not str(url).strip():
            return "Empty URL"

        driver.get(str(url).strip())
        element = WebDriverWait(driver, 10).until(
            lambda d: d.find_element(By.ID, ELEMENT_ID)
        )
        return element.get_attribute("innerText").strip()
    except TimeoutException:
        return "Element Not Found"
    except Exception as e:
        return f"Error: {str(e)[:150]}"


def main():
    parser = argparse.ArgumentParser(description="TherapyPortal Practice Name Scraper")
    parser.add_argument("-i", "--input", default=DEFAULT_INPUT, help="Input CSV or Excel file")
    parser.add_argument("-o", "--output", default=DEFAULT_OUTPUT, help="Output CSV file")
    parser.add_argument("--no-headless", action="store_true", help="Run Chrome with visible UI")
    args = parser.parse_args()

    if not os.path.exists(args.input):
        print(f"Error: Input file not found: {args.input}")
        sys.exit(1)

    if args.input.endswith((".xlsx", ".xls")):
        df = pd.read_excel(args.input)
    else:
        df = pd.read_csv(args.input)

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
    try:
        for i, url in enumerate(df[URL_COLUMN], start=1):
            result = scrape_practice_name(driver, url)
            results.append(result)
            print(f"{i}/{len(df)} | {result}")

            if i % BATCH_SIZE == 0 or i == len(df):
                df_temp = df.copy().iloc[:i]
                df_temp["Practice Name"] = results
                df_temp.to_csv(args.output, index=False)
                print(f"Saved progress ({i} rows) to {args.output}")

            time.sleep(1)
    finally:
        driver.quit()

    df["Practice Name"] = results
    df.to_csv(args.output, index=False)
    print(f"\nScraping completed! Output saved to: {args.output}")


if __name__ == "__main__":
    main()
