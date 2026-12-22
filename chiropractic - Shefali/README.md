# 🦴 US Chiropractic Practices Finder (Practice Name & Domain Scraper)

A targeted Python scraper built to find the **Best Chiropractic Practices in any US State** with **Practice Name**, **Official Domain**, **Rating**, and **Reviews**.

## Features
- **All 50 US States + DC Supported**: Pre-configured with top city/metro hubs per state for deep coverage.
- **Valentin.app Geocoding + Google Maps Localized Search**: Searches `"Best chiropractic practices in <city/state>"` and `"Top rated chiropractor in <city/state>"` with automatic infinite scroll & website extraction.
- **Best-Practice Ranking**: Extracts Google Maps Star Rating & Review count and sorts results highest-rated first.
- **Directory Filtering & Deduplication**: Automatically excludes generic directories (`yelp.com`, `healthgrades.com`, `zocdoc.com`, `chirodirectory.com`, etc.) and deduplicates by domain and practice name.
- **Interactive & CLI Modes**: Run interactively or pass `--state` and `--limit` flags.

## Setup
```bash
cd "/Users/sonusingh/Emitrr-Works-Tools/chiropractic - Shefali"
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
python3 main.py --state "TX, FL, CA" --limit 50
python3 main.py --state all --limit 50
```

## Output
Results are saved in `output/<State>_chiropractic_1.csv` and `.json` with columns:
`Practice Name, Domain, Rating, Reviews, State, Location, Website URL, Source`
