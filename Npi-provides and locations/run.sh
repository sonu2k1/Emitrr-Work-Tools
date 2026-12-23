#!/bin/bash
# Convenience runner for NPI Location & Provider Counter / Scraper
DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" >/dev/null 2>&1 && pwd )"
cd "$DIR"

echo "================================================"
echo "🚀 Starting NPI Location & Provider Scraper"
echo "================================================"

python3 npi_scraper.py --threads 25 "$@"
