# Emitrr Sales Research Analyst Tool

Automated sales research tool for Emitrr to analyze healthcare companies and clinics from website domains and output structured research data + concise bullet-point summaries into CSV format.

## Features & Analysis Capabilities

Following the exact **Sales Research Analyst** prompt rules:

1. **Number of Locations**:
   - Analyzes Schema.org JSON-LD structured locations (`MedicalBusiness`, `Clinic`, `Hospital`, `Physician`, `department`, `location`).
   - Identifies sub-location slugs (`/locations/dallas`, `/clinics/phoenix`).
   - Detects US street addresses and state/ZIP codes across homepage, location pages, and contact pages.
   - Parses explicit statements (e.g., *"We have 3 convenient locations"*).

2. **Tech Stack (EHR / EMR / Practice Management)**:
   - Deep inspection of patient portal links, online bill pay, and online scheduling.
   - Comprehensive detection library for:
     - **AdvancedMD**, **Athenahealth**, **eClinicalWorks (Healow)**, **ModMed (EMA)**, **Epic (MyChart)**, **Cerner / Oracle Health**, **Kareo / Tebra**, **Nextech**, **DrChrono**, **WebPT**, **SimplePractice**, **TherapyNotes**, **Jane App**, **Osmind**, **Dentrix**, **Curve Dental**, **Carestack**, **ChiroTouch**, **NextGen**, **Elation Health**, **CharmHealth**, etc.

3. **Current Communication & Engagement Tools (Competitors / Webchat)**:
   - Inspects webchat widgets, script tags, iframes, and DOM markers for:
     - **Podium**, **Klara**, **Weave**, **Emitrr**, **Birdeye**, **Solutionreach**, **Well Health (Artera)**, **NexHealth**, **Curogram**, **Swell**, **RevenueWell**, **LeadConnector (GoHighLevel)**, **ApexChat**, **Zingit**, **OhMD**, **Intercom**, **Drift**, **Zendesk**, **LiveChat**, **Tidio**, **Tawk.to**, etc.

4. **Number of Providers**:
   - Crawls `About Us > Team or Providers` subpages (`/team`, `/our-providers`, `/doctors`, `/physicians`, `/staff`).
   - Extracts and deduplicates provider names with medical credentials (`MD`, `DO`, `DDS`, `DMD`, `NP`, `PA`, `DC`, `DPM`, `OD`, `PsyD`, etc.) and titles (`Dr.`).

5. **Reviews**:
   - Extracts Google review counts and average star ratings from Schema.org `AggregateRating` and on-page widgets.
   - Fallback query for Google reviews / Knowledge Graph snippets.

6. **Patient Forms**:
   - Identifies online intake platforms (**IntakeQ**, **Jotform**, **DocuSign**, **Adobe Sign**, **FormDr**, **Formstack**, **AdvancedMD Online Intake**, **Phreesia**).
   - Detects downloadable new patient PDF forms and dedicated forms pages (`/patient-forms`, `/forms`, `/patient-resources`).

7. **Exact Prompt Output & Rules Adherence**:
   - Concise bullet-point summary adhering strictly to the prompt format (5–10 lines total).
   - Uses `"Unknown"` when information cannot be verified.
   - Does not invent data.

---

## Output CSV Structure

The output CSV contains both individual structured columns for easy filtering in Excel / HubSpot and the exact formatted summary column:

| Column Name | Description | Example |
|---|---|---|
| `Company Name` | Original company name from input CSV | `ABC CHILDREN'S EYE SPECIALISTS` |
| `Website` | Original website from input CSV | `abckidseyes.com` |
| `Cleaned Domain` | Clean hostname | `abckidseyes.com` |
| `Number of Locations` | Retail/clinic location count | `3` |
| `Tech Stack` | EHR / Practice Management system | `AdvancedMD` |
| `Current communication/engagement tools` | Webchat / SMS engagement tool | `Podium` |
| `Number of Providers` | Estimated doctor/provider count | `6` |
| `Reviews` | Google review count & rating | `4.9 stars (313 reviews)` |
| `Patient Forms` | Online intake or PDF form status | `Yes (Online intake via AdvancedMD & PDF forms)` |
| `Sales Research Summary` | Exact prompt bulleted text block | *See below* |

### Example Summary Block (`Sales Research Summary`)

```text
- Number of Locations: 3
- Tech Stack: AdvancedMD
- Current communication/engagement tools: Unknown
- Number of Providers: 6
- Reviews: 4.9 stars (313 reviews)
- Patient Forms: Yes (Online intake via AdvancedMD Online Intake & downloadable PDF forms)
```

---

## How to Run

Navigate to `Wrork_Flow_Hubspot`:
```bash
cd /Users/sonusingh/Emitrr-Works-Tools/Wrork_Flow_Hubspot
```

### 1. Run on the Full Dataset
```bash
python3 sales_research_analyst.py --input "AdvancedMD FHIR - Domains.csv" --output "sales_research_output.csv" --threads 15
```

### 2. Test on a Sample Batch (e.g. 20 companies)
```bash
python3 sales_research_analyst.py --limit 20 --output "sample_results.csv"
```

### 3. Resume an Interrupted Run
The script automatically checkpoints every 10 rows and resumes where it left off:
```bash
python3 sales_research_analyst.py --resume
```

### Command Line Options

- `--input`, `-i`: Input CSV file path (Default: `AdvancedMD FHIR - Domains.csv`).
- `--output`, `-o`: Output CSV file path (Default: `sales_research_output.csv`).
- `--threads`, `-w`: Number of concurrent worker threads (Default: `10`).
- `--limit`, `-n`: Limit number of rows to process (useful for testing or batch runs).
- `--timeout`, `-t`: HTTP timeout in seconds (Default: `8`).
- `--resume`: Auto-resume from existing output CSV (Default: enabled).
