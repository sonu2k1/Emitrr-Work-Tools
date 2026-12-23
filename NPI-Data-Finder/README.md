# NPI Authorized Official Extractor & Scraper

This tool extracts **Authorized Official Information** (`Name`, `Title`, `Phone`) from the official CMS NPPES Registry for NPI records in a CSV file.

## Features
- **Official CMS NPPES Integration**: Uses the exact field formatting logic (`formatAoName`) used by the CMS NPPES Angular web application.
- **Dual Extraction Modes**:
  1. **API Mode (`--mode api`, Default)**:
     - Multi-threaded, ultra-fast queries via CMS NPPES API (`v2.1`).
     - Processes 1,500+ records in ~2-3 minutes with zero browser overhead or blocking.
  2. **Browser Scraper Mode (`--mode browser`)**:
     - Uses **Playwright** to automate Chromium.
     - Navigates to `https://npiregistry.cms.hhs.gov/search`, inputs each NPI into the `NPI Number` search field, submits the form, and extracts data directly from the rendered DOM table (`Authorized Official Information`).
- **Data Cleanup**:
  - Automatically formats Authorized Official full name: `[Prefix] [First] [Middle] [Last] [Suffix] [Credential]`.
  - Normalizes phone numbers.
  - Distinguishes between `NPI-2 Organization` (which have Authorized Officials) and `NPI-1 Individual` (individual practitioners).

---

## Files
- [AdvancedMD FHIR - Sheet7.csv](file:///Users/sonusingh/Emitrr-Works-Tools/NPI-Data-Finder/AdvancedMD%20FHIR%20-%20Sheet7.csv): Raw input CSV (1,587 records).
- [npi_scraper.py](file:///Users/sonusingh/Emitrr-Works-Tools/NPI-Data-Finder/npi_scraper.py): Python extraction script supporting both API and Playwright modes.
- [AdvancedMD_FHIR_Enriched.csv](file:///Users/sonusingh/Emitrr-Works-Tools/NPI-Data-Finder/AdvancedMD_FHIR_Enriched.csv): Output CSV enriched with Authorized Official details.

---

## Usage Instructions

### 1. Fast API Extraction (Recommended)
```bash
python3 npi_scraper.py --input "AdvancedMD FHIR - Sheet7.csv" --output "AdvancedMD_FHIR_Enriched.csv" --threads 12
```

### 2. Browser Scraper Mode (Playwright Automation)
```bash
# Headless mode
python3 npi_scraper.py --mode browser --input "AdvancedMD FHIR - Sheet7.csv" --output "AdvancedMD_FHIR_Enriched.csv"

# Visible browser window (Headed mode)
python3 npi_scraper.py --mode browser --headed --limit 10
```

### 3. CLI Arguments
- `--input`: Path to input CSV (default: `AdvancedMD FHIR - Sheet7.csv`)
- `--output`: Path to output enriched CSV (default: `AdvancedMD_FHIR_Enriched.csv`)
- `--mode`: `api` (default) or `browser`
- `--threads`: Number of concurrent workers for API mode (default: `10`)
- `--limit`: Process only first `N` records (useful for quick testing)
- `--headed`: Show the browser window when in `browser` mode

---

## Output Columns
- `Name`: Original Provider / Organization name from sheet
- `NPI ID`: 10-digit NPI identifier
- `NPI Type`: `NPI-2 Organization` vs `NPI-1 Individual`
- `Provider Status`: `Active` or `Deactivated`
- `Authorized Official Name`: Full name of authorized official (including prefix & credentials)
- `Authorized Official Title`: Job title / position (e.g. `President`, `CEO`, `Manager`)
- `Authorized Official Phone`: Official contact phone number
- `Match Status`: `Success` / `No Result` / `API Error`
