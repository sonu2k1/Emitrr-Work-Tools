# Healthcare Domain Location Counter

This tool scans websites for healthcare practices/clinics from a CSV file and calculates the **number of physical clinic/office locations** mentioned across each website.

---

## 🎯 How It Works

1. **Multi-threaded Web Crawling**:
   - Queries each domain via HTTPS (with HTTP fallback and SSL error bypass).
   - Resolves redirects to reach the canonical website.
   - Rotates realistic browser headers to bypass common bot filters.

2. **Multi-Signal Location Detection**:
   - **Dedicated Sub-Location Paths**: Finds structured location URLs (e.g., `/locations/dallas`, `/location/az/avondale`, `/clinics/phoenix`). If 2+ distinct sub-location paths exist, the count is determined directly.
   - **Structured Data (JSON-LD)**: Parses Schema.org `@type: MedicalClinic`, `LocalBusiness`, `Physician`, and `department` address blocks.
   - **Internal Crawling**: Follows links to dedicated `/locations`, `/our-locations`, and `/contact` pages.
   - **US Address Recognition**: Extracts and deduplicates distinct physical 5-digit US ZIP codes and addresses.
   - **Explicit Stated Text**: Recognizes natural phrasing (e.g., *"We have 4 convenient locations"*).
   - **Single Practice Fallback**: Verifies operational healthcare sites with 1 main clinic address.

3. **Performance & Reliability**:
   - **Caching & Deduplication**: Caches results so duplicate domain rows in the input CSV do not trigger repeated network requests.
   - **Incremental Checkpointing**: Saves progress to the output CSV every 50 domains so work is never lost if interrupted.
   - **Auto-Resume**: Re-running the script picks up exactly where it left off.

---

## 📁 Files

- [AdvancedMD FHIR - Domains of sheet1.csv](file:///Users/sonusingh/Emitrr-Works-Tools/Loction_Number/AdvancedMD%20FHIR%20-%20Domains%20of%20sheet1.csv): Input CSV with 4,410 rows (4,211 unique domains).
- [find_locations.py](file:///Users/sonusingh/Emitrr-Works-Tools/Loction_Number/find_locations.py): Python extraction script.
- [AdvancedMD_FHIR_Locations_Output.csv](file:///Users/sonusingh/Emitrr-Works-Tools/Loction_Number/AdvancedMD_FHIR_Locations_Output.csv): Generated output CSV.

---

## 🚀 Usage

```bash
# Run with default settings (25 threads, auto-resume enabled)
python3 find_locations.py

# Specify custom input/output and thread count
python3 find_locations.py --input "AdvancedMD FHIR - Domains of sheet1.csv" --output "AdvancedMD_FHIR_Locations_Output.csv" --threads 25

# Test on first 20 domains
python3 find_locations.py --limit 20 --output "test_sample.csv"
```

---

## 📋 Output Format

The output CSV strictly contains two columns matching the original row order:
- `Domain`: The domain name from the input file
- `Number of locations`: The total detected number of physical locations (e.g. `1`, `2`, `4`, `7`, or `0` if unreachable)
