# 🏡 US Home Senior Care Clinics Finder (Clinic Name & Domain Scraper)

A fast, parallel Python scraper built to find the **Best Home Senior Care Clinics in any US State** with **Clinic Name**, **Official Domain**, **Rating**, and **Reviews**.

## Features
- **All 50 US States + DC Supported**: Pre-configured with 219 major city/metro hubs across all 50 states + DC.
- **Parallel Browser Workers (`--workers 4`)**: Scrapes multiple cities simultaneously (~4x faster than sequential runs).
- **Valentin.app Geocoding + Google Maps Localized Search**: Searches `"Best home senior care clinics in <city/state>"` and `"Top rated senior home care agency in <city/state>"` with infinite scroll & website extraction.
- **Directory Filtering & Deduplication**: Excludes aggregator directories (`caring.com`, `aplaceformom.com`, `care.com`, `senioradvisor.com`, `yelp.com`, `healthgrades.com`, etc.) and deduplicates by domain and clinic name.

## Setup
```bash
cd "/Users/sonusingh/Emitrr-Works-Tools/Home Senior - sefali"
python3 -m pip install -r requirements.txt
python3 -m playwright install chromium
```

## Usage
Interactive mode:
```bash
python3 main.py
```

Direct CLI mode:
```bash
python3 main.py --state "Texas" --limit 100
python3 main.py --state "TX, FL, CA" --limit 50 --workers 4
python3 main.py --state all --workers 4
```

## Output
Results are saved in `output/<State>_home_senior_care_1.csv` and `.json` with columns:
`Clinic Name, Domain, Rating, Reviews, State, Location, Website URL, Source`
