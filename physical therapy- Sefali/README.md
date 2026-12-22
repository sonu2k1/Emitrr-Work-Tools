# 🏋️ US Physical Therapy Practices Finder (Practice Name & Domain Scraper)

A fast, parallel Python scraper built to find the **Best Physical Therapy Practices in any US State** with **Practice Name**, **Official Domain**, **Rating**, and **Reviews**.

## Features
- **All 50 US States + DC Supported**: Pre-configured with 219 major city/metro hubs across all 50 states + DC.
- **Parallel Browser Workers (`--workers 4`)**: Scrapes multiple cities simultaneously (~4x faster than sequential runs).
- **Valentin.app Geocoding + Google Maps Localized Search**: Searches `"Best physical therapy in <city/state>"` and `"Top rated physical therapy clinic in <city/state>"` with infinite scroll & website extraction.
- **Directory Filtering & Deduplication**: Excludes aggregator directories (`choosept.com`, `apta.org`, `yelp.com`, `healthgrades.com`, `zocdoc.com`, etc.) and deduplicates by domain and practice name.

## Setup
```bash
cd "/Users/sonusingh/Emitrr-Works-Tools/physical therapy- Sefali"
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
python3 main.py --state "Texas" --limit 100 --workers 4
python3 main.py --state "TX, FL, CA" --limit 50 --workers 4
python3 main.py --state all --workers 4
```

## Output
Results are saved in `output/<State>_physical_therapy_1.csv` and `.json` with columns:
`Practice Name, Domain, Rating, Reviews, State, Location, Website URL, Source`
