#!/usr/bin/env python3
"""
Medical Specialty Classifier for Healthcare & Provider Contact Sheets
Classifies contacts by:
1. Domain Intelligence (SEO metadata, title, meta description, and homepage content)
2. Domain Slug Heuristics (60+ clinical keyword roots)
3. Curated Healthcare Systems, Multi-Specialty Clinics & Corporate Directory (150+ mappings)
4. Local CMS NPI Registry Cache (25,741 primary taxonomy records)
5. Live CMS NPPES Registry API Cache (495+ webmail provider records)
6. Webmail Local-Part Heuristics (clinical vs. corporate keyword analysis)
"""

import os
import sys
import json
import re
import socket
import time
import argparse
import urllib3
import requests
from bs4 import BeautifulSoup
from concurrent.futures import ThreadPoolExecutor, as_completed
import pandas as pd

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# Default Paths
BASE_DIR = "/Users/sonusingh/Emitrr-Works-Tools/Specialty"
DEFAULT_INPUT_CSV = os.path.join(BASE_DIR, "Internal_Master_Data_Sheet_-_All_customers_(july).csv")
DEFAULT_OUTPUT_CSV = os.path.join(BASE_DIR, "Internal_Master_Data_Sheet_-_All_customers_(july)_Specialties_Enriched.csv")
DOMAIN_CACHE_FILE = os.path.join(BASE_DIR, "domain_metadata_cache.json")
WEBMAIL_CACHE_FILE = os.path.join(BASE_DIR, "webmail_npi_cache.json")
LOCAL_NPI_CACHE_FILE = "/Users/sonusingh/Emitrr-Works-Tools/NPI to PN/npi_cache.json"

# Public / Webmail Domains
WEBMAIL_DOMAINS = {
    'gmail.com', 'yahoo.com', 'hotmail.com', 'outlook.com', 'aol.com',
    'icloud.com', 'msn.com', 'comcast.net', 'sbcglobal.net', 'att.net',
    'verizon.net', 'live.com', 'me.com', 'mac.com', 'ymail.com', 'protonmail.com'
}

# 30 Standardized Medical Specialties with Regex Patterns
SPECIALTIES = {
    "Primary Care & Family Medicine": [
        r"\b(primary\s+care|family\s+medicine|family\s+practice|family\s+physician|family\s+physicians|family\s+doctor|internal\s+medicine|internist|general\s+practitioner|general\s+practice|preventive\s+medicine|concierge\s+medicine|annual\s+physical|wellness\s+exam|adult\s+medicine|community\s+health\s+center|federally\s+qualified|fqhc)\b"
    ],
    "Pediatrics & Adolescent Medicine": [
        r"\b(pediatric|pediatrics|pediatrician|pediatricians|child\s+health|children\'?s\s+health|children\'?s\s+clinic|adolescent\s+medicine|neonatal|neonatology|newborn|infant\s+care|pediatric\s+care)\b"
    ],
    "Orthopedics & Sports Medicine": [
        r"\b(orthopedic|orthopedics|orthopaedics|orthopaedic|orthopedist|sports\s+medicine|joint\s+replacement|knee\s+replacement|hip\s+replacement|shoulder\s+surgery|arthroscopy|fracture\s+care|musculoskeletal|bone\s+and\s+joint)\b"
    ],
    "Cardiology & Heart Care": [
        r"\b(cardiology|cardiologist|cardiologists|cardiovascular|cardiac|heart\s+center|heart\s+care|electrophysiology|echocardiogram|arrhythmia|heart\s+failure|angioplasty|heart\s+institute)\b"
    ],
    "Dermatology & Skin Health": [
        r"\b(dermatology|dermatologist|dermatologists|skin\s+cancer|mohs\s+surgery|dermatologic|psoriasis|eczema|acne|cosmetic\s+dermatology|botox|injectables|laser\s+skin|aesthetic\s+medicine|med\s+spa|medspa)\b"
    ],
    "Obstetrics & Gynecology (OB/GYN)": [
        r"\b(obstetrics|gynecology|gynecologist|gynecologists|ob/?gyn|obgyn|women\'?s\s+health|maternal|maternity|prenatal|pelvic\s+health|mammogram|pap\s+smear|in\s+vitro\s+fertilization|fertility|midwife|midwifery|reproductive\s+medicine)\b"
    ],
    "Gastroenterology & Digestive Health": [
        r"\b(gastroenterology|gastroenterologist|gastroenterologists|colonoscopy|endoscopy|digestive|gi\s+health|gi\s+clinic|hepatology|crohn\'?s|colitis|gerd|acid\s+reflux|liver\s+disease)\b"
    ],
    "Nephrology & Kidney Care": [
        r"\b(nephrology|nephrologist|nephrologists|dialysis|kidney\s+disease|kidney\s+specialist|kidney\s+care|renal|hemodialysis|peritoneal\s+dialysis|hypertension\s+and\s+kidney)\b"
    ],
    "Neurology & Neurosurgery": [
        r"\b(neurology|neurologist|neurologists|neurosurgery|neurosurgeon|neurosurgeons|neurological|epilepsy|neuropathy|parkinson\'?s|stroke\s+care|dementia|alzheimer\'?s|headache|migraine)\b"
    ],
    "Ophthalmology & Eye Care": [
        r"\b(ophthalmology|ophthalmologist|ophthalmologists|optometry|optometrist|optometrists|eye\s+care|eye\s+center|cataract|glaucoma|retina|cornea|lasik|vision\s+care|eye\s+exam)\b"
    ],
    "Ear, Nose & Throat (ENT / Otolaryngology)": [
        r"\b(otolaryngology|otolaryngologist|otolaryngologists|ent\s+specialist|ear\s+nose\s+and\s+throat|ent\s+clinic|audiology|audiologist|hearing\s+aid|hearing\s+aids|sinus|sinusitis|tinnitus|hearing\s+loss)\b"
    ],
    "Urology & Men's Health": [
        r"\b(urology|urologist|urologists|prostate|kidney\s+stones|bladder\s+health|vasectomy|urological|erectile\s+dysfunction|urinary\s+incontinence|male\s+fertility)\b"
    ],
    "Oncology & Hematology (Cancer Care)": [
        r"\b(oncology|oncologist|oncologists|cancer\s+center|cancer\s+care|chemotherapy|radiation\s+therapy|radiation\s+oncology|hematology|hematologist|infusion\s+center|tumor)\b"
    ],
    "Pain Management & Spine Care": [
        r"\b(pain\s+management|pain\s+medicine|interventional\s+pain|chronic\s+pain|spine\s+care|spine\s+center|spine\s+institute|epidural\s+injection|nerve\s+block|pain\s+specialist)\b"
    ],
    "Physical Therapy & Rehabilitation": [
        r"\b(physical\s+therapy|physical\s+therapist|physiotherapy|rehabilitation|rehab\s+center|kinesiology|sports\s+rehab|occupational\s+therapy|occupational\s+therapist|speech\s+therapy)\b"
    ],
    "Mental & Behavioral Health": [
        r"\b(psychiatry|psychiatrist|psychiatrists|psychology|psychologist|psychotherapy|mental\s+health|counseling|behavioral\s+health|therapist|licensed\s+clinical\s+social\s+worker|lcsw|addiction\s+treatment|substance\s+abuse|aba\s+therapy|applied\s+behavior|trauma\s+informed|therapeutic\s+residential)\b"
    ],
    "Urgent Care & Walk-In Clinic": [
        r"\b(urgent\s+care|walk-in\s+clinic|walk-in\s+medical|immediate\s+care|express\s+care|after-hours\s+clinic|same-day\s+care)\b"
    ],
    "Dental & Oral Surgery": [
        r"\b(dentist|dentistry|dental|dental\s+care|orthodontics|orthodontist|periodontics|oral\s+surgery|teeth\s+cleaning|dental\s+implants|cavities|cavity|veneers)\b"
    ],
    "Podiatry (Foot & Ankle)": [
        r"\b(podiatry|podiatrist|podiatrists|foot\s+and\s+ankle|foot\s+care|foot\s+health|bunion|heel\s+pain|plantar\s+fasciitis|orthotics|diabetic\s+foot)\b"
    ],
    "Chiropractic & Wellness": [
        r"\b(chiropractic|chiropractor|chiropractors|subluxation|spinal\s+adjustment|wellness\s+center|holistic\s+health|acupuncture)\b"
    ],
    "Endocrinology & Diabetes": [
        r"\b(endocrinology|endocrinologist|endocrinologists|diabetes|diabetic|thyroid|hormone|metabolism|metabolic|cgm|insulin)\b"
    ],
    "Pulmonology & Sleep Medicine": [
        r"\b(pulmonology|pulmonologist|pulmonary|respiratory|sleep\s+medicine|sleep\s+center|sleep\s+apnea|cpap|copd|lung\s+disease|asthma\s+clinic)\b"
    ],
    "Allergy & Immunology": [
        r"\b(allergy|allergist|allergists|immunology|immunologist|allergy\s+shots|immunotherapy|food\s+allergies|hay\s+fever)\b"
    ],
    "Rheumatology": [
        r"\b(rheumatology|rheumatologist|rheumatologists|arthritis|lupus|rheumatoid\s+arthritis|autoimmune\s+disease|fibromyalgia|gout)\b"
    ],
    "Surgery (General & Vascular)": [
        r"\b(general\s+surgery|general\s+surgeon|surgical\s+group|surgical\s+associates|vascular\s+surgery|vascular\s+surgeon|vascular\s+experts|bariatric\s+surgery|weight\s+loss\s+surgery|hernia\s+repair|gallbladder|vein\s+care|vein\s+clinic|plastic\s+surgery)\b"
    ],
    "Hospital & Multi-Specialty Health System": [
        r"\b(hospital|health\s+system|medical\s+center|healthcare\s+system|regional\s+medical|memorial\s+hospital|trauma\s+center|inpatient)\b"
    ],
    "Home Health, Hospice & Senior Living": [
        r"\b(home\s+health|hospice|palliative\s+care|senior\s+living|assisted\s+living|memory\s+care|nursing\s+home|skilled\s+nursing|elderly\s+care|pace\s+program|in-home\s+care|home\s+care|attendant\s+care|respite\s+care)\b"
    ],
    "Pharmacy & Clinical Pharmacology": [
        r"\b(pharmacy|pharmacist|pharmaceutical|rx\s+care|compounding\s+pharmacy|infusion\s+pharmacy|specialty\s+pharmacy)\b"
    ],
    "Radiology & Diagnostic Imaging": [
        r"\b(radiology|radiologist|imaging\s+center|mri|ct\s+scan|ultrasound|x-ray|mammography|diagnostic\s+imaging)\b"
    ],
    "Veterinary & Animal Health": [
        r"\b(veterinary|veterinarian|animal\s+hospital|pet\s+clinic|vet\s+care|pet\s+care)\b"
    ]
}

# Domain Slug Heuristics
SLUG_HINTS = {
    'pain': 'Pain Management & Spine Care',
    'spine': 'Pain Management & Spine Care',
    'vein': 'Surgery (General & Vascular)',
    'vascular': 'Surgery (General & Vascular)',
    'surgery': 'Surgery (General & Vascular)',
    'surgical': 'Surgery (General & Vascular)',
    'ortho': 'Orthopedics & Sports Medicine',
    'sportsmed': 'Orthopedics & Sports Medicine',
    'joint': 'Orthopedics & Sports Medicine',
    'bone': 'Orthopedics & Sports Medicine',
    'posmc': 'Orthopedics & Sports Medicine',
    'cardio': 'Cardiology & Heart Care',
    'heart': 'Cardiology & Heart Care',
    'derm': 'Dermatology & Skin Health',
    'skin': 'Dermatology & Skin Health',
    'ped': 'Pediatrics & Adolescent Medicine',
    'kidz': 'Pediatrics & Adolescent Medicine',
    'child': 'Pediatrics & Adolescent Medicine',
    'peds': 'Pediatrics & Adolescent Medicine',
    'obgyn': "Obstetrics & Gynecology (OB/GYN)",
    'women': "Obstetrics & Gynecology (OB/GYN)",
    'fem': "Obstetrics & Gynecology (OB/GYN)",
    'gastro': 'Gastroenterology & Digestive Health',
    'digestive': 'Gastroenterology & Digestive Health',
    'gi': 'Gastroenterology & Digestive Health',
    'nephro': 'Nephrology & Kidney Care',
    'kidney': 'Nephrology & Kidney Care',
    'dialysis': 'Nephrology & Kidney Care',
    'renal': 'Nephrology & Kidney Care',
    'uro': "Urology & Men's Health",
    'urology': "Urology & Men's Health",
    'eye': 'Ophthalmology & Eye Care',
    'vision': 'Ophthalmology & Eye Care',
    'retina': 'Ophthalmology & Eye Care',
    'optom': 'Ophthalmology & Eye Care',
    'lasik': 'Ophthalmology & Eye Care',
    'cornea': 'Ophthalmology & Eye Care',
    'ent': 'Ear, Nose & Throat (ENT / Otolaryngology)',
    'sinus': 'Ear, Nose & Throat (ENT / Otolaryngology)',
    'hearing': 'Ear, Nose & Throat (ENT / Otolaryngology)',
    'dental': 'Dental & Oral Surgery',
    'dentist': 'Dental & Oral Surgery',
    'smile': 'Dental & Oral Surgery',
    'orthodontic': 'Dental & Oral Surgery',
    'chiro': 'Chiropractic & Wellness',
    'rehab': 'Physical Therapy & Rehabilitation',
    'therapy': 'Physical Therapy & Rehabilitation',
    'pt': 'Physical Therapy & Rehabilitation',
    'urgent': 'Urgent Care & Walk-In Clinic',
    'walkin': 'Urgent Care & Walk-In Clinic',
    'immediate': 'Urgent Care & Walk-In Clinic',
    'allergy': 'Allergy & Immunology',
    'asthma': 'Allergy & Immunology',
    'pulmonary': 'Pulmonology & Sleep Medicine',
    'lung': 'Pulmonology & Sleep Medicine',
    'sleep': 'Pulmonology & Sleep Medicine',
    'cancer': 'Oncology & Hematology (Cancer Care)',
    'oncology': 'Oncology & Hematology (Cancer Care)',
    'tumor': 'Oncology & Hematology (Cancer Care)',
    'podiatry': 'Podiatry (Foot & Ankle)',
    'foot': 'Podiatry (Foot & Ankle)',
    'fammed': 'Primary Care & Family Medicine',
    'familypractice': 'Primary Care & Family Medicine',
    'familymed': 'Primary Care & Family Medicine',
    'primarycare': 'Primary Care & Family Medicine',
    'internalmed': 'Primary Care & Family Medicine',
    'chc': 'Primary Care & Family Medicine',
    'fhc': 'Primary Care & Family Medicine',
    'commhealth': 'Primary Care & Family Medicine',
    'communityhealth': 'Primary Care & Family Medicine',
    'vet': 'Veterinary & Animal Health',
    'animal': 'Veterinary & Animal Health',
    'hospice': 'Home Health, Hospice & Senior Living',
    'homehealth': 'Home Health, Hospice & Senior Living',
    'senior': 'Home Health, Hospice & Senior Living',
    'elder': 'Home Health, Hospice & Senior Living',
    'pace': 'Home Health, Hospice & Senior Living',
    'mentalhealth': 'Mental & Behavioral Health',
    'psych': 'Mental & Behavioral Health',
    'counseling': 'Mental & Behavioral Health',
    'behavioral': 'Mental & Behavioral Health',
    'diabetes': 'Endocrinology & Diabetes',
    'metabolic': 'Endocrinology & Diabetes',
    'endo': 'Endocrinology & Diabetes',
    'radiology': 'Radiology & Diagnostic Imaging',
    'imaging': 'Radiology & Diagnostic Imaging',
    'rx': 'Pharmacy & Clinical Pharmacology',
    'pharmacy': 'Pharmacy & Clinical Pharmacology',
}

# Major Health Systems, Specialty Practices & Corporate Overrides
KNOWN_DOMAINS = {
    # Health Systems & Hospitals
    'mountsinai.org': ('Hospital & Multi-Specialty Health System', 'Mount Sinai Health System'),
    'sutterhealth.org': ('Hospital & Multi-Specialty Health System', 'Sutter Health System'),
    'bshsi.org': ('Hospital & Multi-Specialty Health System', 'Bon Secours Mercy Health'),
    'steward.org': ('Hospital & Multi-Specialty Health System', 'Steward Health Care'),
    'commonspirit.org': ('Hospital & Multi-Specialty Health System', 'CommonSpirit Health'),
    'halifax.org': ('Hospital & Multi-Specialty Health System', 'Halifax Health System'),
    'jhmi.edu': ('Hospital & Multi-Specialty Health System', 'Johns Hopkins Medicine'),
    'jefferson.edu': ('Hospital & Multi-Specialty Health System', 'Thomas Jefferson University & Health'),
    'ohiohealth.com': ('Hospital & Multi-Specialty Health System', 'OhioHealth System'),
    'christushealth.org': ('Hospital & Multi-Specialty Health System', 'Christus Health'),
    'adventhealth.com': ('Hospital & Multi-Specialty Health System', 'AdventHealth System'),
    'trinity-health.org': ('Hospital & Multi-Specialty Health System', 'Trinity Health'),
    'montefiore.org': ('Hospital & Multi-Specialty Health System', 'Montefiore Health System'),
    'midlandhealth.org': ('Hospital & Multi-Specialty Health System', 'Midland Health'),
    'chartercare.org': ('Hospital & Multi-Specialty Health System', 'CharterCARE Health Partners'),
    'umassmemorial.org': ('Hospital & Multi-Specialty Health System', 'UMass Memorial Health'),
    'nm.org': ('Hospital & Multi-Specialty Health System', 'Northwestern Medicine'),
    'lhs.org': ('Hospital & Multi-Specialty Health System', 'Legacy Health System'),
    'pennstatehealth.psu.edu': ('Hospital & Multi-Specialty Health System', 'Penn State Health'),
    'quorumhealth.com': ('Hospital & Multi-Specialty Health System', 'Quorum Health'),
    'sonehealthcare.com': ('Hospital & Multi-Specialty Health System', 'Southern New England Healthcare'),
    'myhorizonhealth.org': ('Hospital & Multi-Specialty Health System', 'Horizon Health'),

    # Home Health, Hospice & Senior Living
    'brightstarcare.com': ('Home Health, Hospice & Senior Living', 'BrightStar Care Home Health & Medical Staffing'),
    'brightstarlouisville.com': ('Home Health, Hospice & Senior Living', 'BrightStar Care Louisville'),
    'homeinstead.com': ('Home Health, Hospice & Senior Living', 'Home Instead Senior Care'),
    'ennoblecare.com': ('Home Health, Hospice & Senior Living', 'Ennoble Care - Palliative & At-Home Senior Care'),
    'welbehealth.com': ('Home Health, Hospice & Senior Living', 'WelbeHealth Senior PACE Program'),

    # Mental & Behavioral Health
    'southcoastcs.org': ('Mental & Behavioral Health', 'South Coast Community Services (Mental Health)'),
    'kolmac.com': ('Mental & Behavioral Health', 'Kolmac Outpatient Recovery & Mental Health'),
    'astrabh.com': ('Mental & Behavioral Health', 'Astra Behavioral Health Services'),
    'cmcofpa.com': ('Mental & Behavioral Health', 'Comprehensive Mental Care of PA'),
    'jasonsretreat.com': ('Mental & Behavioral Health', "Jason's Retreat Addiction Treatment"),
    'mentalwellnessgi.com': ('Mental & Behavioral Health', 'Mental Wellness Group'),
    'clarahealthcare.net': ('Mental & Behavioral Health', 'Clara Healthcare Behavioral Services'),
    'talberthouse.org': ('Mental & Behavioral Health', 'Talbert House Behavioral Health'),
    'psychwellnesscenter.com': ('Mental & Behavioral Health', 'Psychiatric Wellness Center'),

    # Cardiology
    'theheartmedicalgroup.com': ('Cardiology & Heart Care', 'The Heart Medical Group'),
    'rowancardiology.com': ('Cardiology & Heart Care', 'Rowan Cardiology'),

    # Neurology
    'neurofl.com': ('Neurology & Neurosurgery', 'Neurology Associates of Central Florida'),

    # Ophthalmology & Eye Care
    'frasereye.com': ('Ophthalmology & Eye Care', 'Fraser Eye Care Center'),

    # Dental & Oral Surgery
    'pdshealth.com': ('Dental & Oral Surgery', 'Pacific Dental Services (PDS Health)'),
    'pacden.com': ('Dental & Oral Surgery', 'Pacific Dental Services'),
    'greatexpressions.com': ('Dental & Oral Surgery', 'Great Expressions Dental Centers'),
    'sloancreekdental.com': ('Dental & Oral Surgery', 'Sloan Creek Dental'),
    'adsorthodontics.com': ('Dental & Oral Surgery', 'Advanced Dental Specialists Orthodontics'),
    'familiadental.com': ('Dental & Oral Surgery', 'Familia Dental Care'),
    'crossroadsdentalarts.com': ('Dental & Oral Surgery', 'Crossroads Dental Arts'),
    'primedds.com': ('Dental & Oral Surgery', 'Prime Dental Care'),

    # Pulmonology
    'cnypulm.com': ('Pulmonology & Sleep Medicine', 'Central New York Pulmonology'),

    # Primary Care & Community Health Centers (FQHCs)
    'shrt.net': ('Primary Care & Family Medicine', 'Special Health Resources for Texas (FQHC)'),
    'chpberkshires.org': ('Primary Care & Family Medicine', 'CHP Berkshires Community Health Center'),
    'choptankhealth.org': ('Primary Care & Family Medicine', 'Choptank Community Health System (FQHC)'),
    'cahabamedicalcare.com': ('Primary Care & Family Medicine', 'Cahaba Medical Care (FQHC)'),
    'calvarymedicaltx.com': ('Primary Care & Family Medicine', 'Calvary Medical Clinic Primary Care'),
    'sommedicalpractice.com': ('Primary Care & Family Medicine', 'SOM Medical Practice'),
    'vfmapc.net': ('Primary Care & Family Medicine', 'Valley Family Medicine Associates'),
    'localhcp.com': ('Primary Care & Family Medicine', 'Local Healthcare Professionals'),
    'samaritanhcpc.com': ('Primary Care & Family Medicine', 'Samaritan Health Care PC'),
    'vivaromedical.com': ('Primary Care & Family Medicine', 'Vivaro Medical Clinic'),
    'rootcauses.com': ('Primary Care & Family Medicine', 'Root Causes Functional Medicine'),
    'completehealth.com': ('Primary Care & Family Medicine', 'Complete Health Primary Care'),
    'myaccesshealth.org': ('Primary Care & Family Medicine', 'AccessHealth Community Health'),
    'centralcityhealth.com': ('Primary Care & Family Medicine', 'Central City Community Health'),
    'promisechc.org': ('Primary Care & Family Medicine', 'Promise Community Health Center'),
    'tcahealth.org': ('Primary Care & Family Medicine', 'TCA Health Community Center'),
    'tullymd.com': ('Primary Care & Family Medicine', 'Tully Medical Group Concierge Care'),

    # Pediatrics
    'pediatricassociates.com': ('Pediatrics & Adolescent Medicine', 'Pediatric Associates'),
    'kidzmedical.com': ('Pediatrics & Adolescent Medicine', 'Kidz Medical Services'),

    # Urgent Care
    'expercarehealth.com': ('Urgent Care & Walk-In Clinic', 'ExperCARE Urgent Care'),
    'expresscareofbelleview.com': ('Urgent Care & Walk-In Clinic', 'Express Care of Belleview'),
    'physiciansambulance.com': ('Urgent Care & Walk-In Clinic', 'Physicians Ambulance Medical Services'),

    # Radiology
    'atradiology.cc': ('Radiology & Diagnostic Imaging', 'A.T. Radiology Diagnostic Imaging'),

    # Physical Therapy & Rehabilitation
    'fxphysicaltherapy.com': ('Physical Therapy & Rehabilitation', 'FX Physical Therapy'),
    'cormedicalcenters.com': ('Physical Therapy & Rehabilitation', 'COR Medical Centers Physical Rehab'),
    'greenappletherapy.com': ('Physical Therapy & Rehabilitation', 'Green Apple Therapy Services'),
    'nelarehab.com': ('Physical Therapy & Rehabilitation', 'NELA Rehabilitation Clinic'),
    'altitudept.com': ('Physical Therapy & Rehabilitation', 'Altitude Physical Therapy'),
    'evidencetherapy.com': ('Physical Therapy & Rehabilitation', 'Evidence Therapy Services'),
    'theracaretx.com': ('Physical Therapy & Rehabilitation', 'TheraCare Pediatric Therapy'),

    # Pain & Spine Care
    'ccpain.com': ('Pain Management & Spine Care', 'Comprehensive Pain Care'),
    'clearwaypain.com': ('Pain Management & Spine Care', 'Clearway Pain Solutions'),

    # Nephrology
    'prinehealth.com': ('Nephrology & Kidney Care', 'PRINE Health Nephrology'),
    'lynchburgnephrology.com': ('Nephrology & Kidney Care', 'Lynchburg Nephrology Physicians'),

    # Urology
    'loriamedicalorlando.com': ("Urology & Men's Health", 'Loria Medical Mens Health'),
    'posterityhealth.com': ("Urology & Men's Health", 'Posterity Health - Male Fertility & Urology'),

    # OB/GYN
    'obriagwinnett.org': ("Obstetrics & Gynecology (OB/GYN)", 'Obria Medical Clinics Gwinnett'),

    # Pharmacy
    'snp-rx.com': ('Pharmacy & Clinical Pharmacology', 'Skilled Nursing Pharmacy'),
    'skillednursingpharmacy.com': ('Pharmacy & Clinical Pharmacology', 'Skilled Nursing Pharmacy'),
    'vitalcare.com': ('Pharmacy & Clinical Pharmacology', 'VitalCare Infusion Pharmacy'),

    # Surgery
    'karterplasticsurgery.com': ('Surgery (General & Vascular)', 'Karter Plastic Surgery'),
    'millervein.com': ('Surgery (General & Vascular)', 'Miller Vein Care'),
    'thevascularexperts.com': ('Surgery (General & Vascular)', 'The Vascular Experts'),
    'neosurgicalgroup.com': ('Surgery (General & Vascular)', 'NEO Surgical Group'),

    # Endocrinology
    'jivahealth.com': ('Endocrinology & Diabetes', 'Jiva Health Diabetes & Endocrinology'),

    # Orthopedics
    'posmc.com': ('Orthopedics & Sports Medicine', 'Plano Orthopedic & Sports Medicine Center'),
    'columbusortho.com': ('Orthopedics & Sports Medicine', 'Columbus Orthopedic Clinic'),

    # Non-Healthcare / Corporate Entities
    'expresspros.com': ('Non-Healthcare / Corporate', 'Express Employment Professionals Staffing'),
    'rlx.us': ('Non-Healthcare / Corporate', 'R&L Carriers Freight Logistics'),
    'zynex.com': ('Non-Healthcare / Corporate', 'Altivera / Zynex Medical Technologies'),
    'strategicofficesupport.com': ('Non-Healthcare / Corporate', 'Strategic Office Support Services'),
    'novalines.com': ('Non-Healthcare / Corporate', 'Nova Lines Trucking & Logistics'),
    'uskoexpedite.com': ('Non-Healthcare / Corporate', 'USKO Expedited Freight Logistics'),
    'spokanepolice.org': ('Non-Healthcare / Corporate', 'Spokane Police Department'),
    'mit.edu': ('Non-Healthcare / Corporate', 'Massachusetts Institute of Technology'),
    'ohio.edu': ('Non-Healthcare / Corporate', 'Ohio University'),
    'peace.edu': ('Non-Healthcare / Corporate', 'William Peace University'),
    'cwtitle.com': ('Non-Healthcare / Corporate', 'CW Title & Escrow'),
    'amcagentsllc.com': ('Non-Healthcare / Corporate', 'AMC Insurance Agency'),
    'gotoworkonenw.com': ('Non-Healthcare / Corporate', 'WorkOne Northwest Career Center'),
    'apnix.com': ('Non-Healthcare / Corporate', 'Apnix Web Hosting'),
    'pay2day.ca': ('Non-Healthcare / Corporate', 'Pay2Day Financial Services'),
    'servprodestin.com': ('Non-Healthcare / Corporate', 'Servpro of Destin Restoration'),
    'servpro9349.com': ('Non-Healthcare / Corporate', 'Servpro Restoration Services'),
    'farmersagency.com': ('Non-Healthcare / Corporate', 'Farmers Insurance Agency'),
    'illins.com': ('Non-Healthcare / Corporate', 'Illinois Insurance Center'),
    't2000.com': ('Non-Healthcare / Corporate', 'Transportation 2000 Logistics'),
    'mconyc.com': ('Non-Healthcare / Corporate', 'MCO NYC Consulting'),
    'closetfactoryseattle.com': ('Non-Healthcare / Corporate', 'Closet Factory Seattle'),
    'davidlawoffice.com': ('Non-Healthcare / Corporate', 'David Law Office'),
    'totalappliance.net': ('Non-Healthcare / Corporate', 'Total Appliance Service'),
    'sfltd.com': ('Non-Healthcare / Corporate', 'Specialized Freight Logistics'),
    'mktfreight.com': ('Non-Healthcare / Corporate', 'MKT Freight Services'),
    'kellyandersongroup.com': ('Non-Healthcare / Corporate', 'Kelly Anderson Transportation Group'),
    'cuckoorental.com': ('Non-Healthcare / Corporate', 'Cuckoo Rental US Home Electronics'),
    'qbclean.com': ('Non-Healthcare / Corporate', 'Bumble Bee Cleaning Services'),
    'maidbrigade.cleaning': ('Non-Healthcare / Corporate', 'Maid Brigade Cleaning'),
    'citryn.com': ('Non-Healthcare / Corporate', 'Citryn Marketing Agency'),
    'onix.cleaning': ('Non-Healthcare / Corporate', 'Onix Cleaning Services'),
    'davincifoodsusa.com': ('Non-Healthcare / Corporate', 'DaVinci Foods'),
    'carhub.ca': ('Non-Healthcare / Corporate', 'CarHub Auto Group'),
    'goldenempiresec.com': ('Non-Healthcare / Corporate', 'Golden Empire Security'),
    'tzgincorporated.com': ('Non-Healthcare / Corporate', 'TZG Incorporated'),
    'playmor.com': ('Non-Healthcare / Corporate', 'Playmor Swing Sets'),
    'flow987.com': ('Non-Healthcare / Corporate', 'Flow 98.7 Radio Station'),
    '1stchoiceairconditioning.com': ('Non-Healthcare / Corporate', '1st Choice Air Conditioning'),
    't2mre.com': ('Non-Healthcare / Corporate', 'T2M Real Estate'),
    'kokuaservices.net': ('Non-Healthcare / Corporate', 'Kokua Services'),
    'goelenterprise.com': ('Non-Healthcare / Corporate', 'Goel Enterprise'),
    'bechtpride.com': ('Non-Healthcare / Corporate', 'Becht Pride Cleaning Services'),
    'lyondellbasell.com': ('Non-Healthcare / Corporate', 'LyondellBasell Chemical & Polymers'),
    'palomapc.com': ('Non-Healthcare / Corporate', 'Paloma Pressure Control - Industrial Equipment'),
    'phmg.com': ('Non-Healthcare / Corporate', 'PHMG Audio & Brand Agency'),
    'drg.com': ('Non-Healthcare / Corporate', 'Direct Resources Group - Marketing'),
    'indigomedical.co.uk': ('Non-Healthcare / Corporate', 'Indigo Medical - Pharma Copywriting Agency'),
    'nerc.net': ('Non-Healthcare / Corporate', 'North American Electric Reliability Corp'),
    'montgomerycountymd.gov': ('Non-Healthcare / Corporate', 'Montgomery County Government'),
    'shalomaustin.org': ('Non-Healthcare / Corporate', 'Shalom Austin Community Organization'),
    'foodpackltd.co.uk': ('Non-Healthcare / Corporate', 'Foodpack Ltd Packaging'),
    'coveris.com': ('Non-Healthcare / Corporate', 'Coveris Industrial Packaging'),
    'uwyo.edu': ('Non-Healthcare / Corporate', 'University of Wyoming'),
    'shsu.edu': ('Non-Healthcare / Corporate', 'Sam Houston State University'),
    'employ.oregon.gov': ('Non-Healthcare / Corporate', 'Oregon Employment Department'),
    'camdencountyga.gov': ('Non-Healthcare / Corporate', 'Camden County Government'),
    'smsnational.net': ('Non-Healthcare / Corporate', 'SMS National Medical Supplies'),
    'castormedicalsupplies.com': ('Non-Healthcare / Corporate', 'Castor Medical Supplies'),
    'altiveramedical.com': ('Non-Healthcare / Corporate', 'Altivera Medical Technologies'),
    'vocisinc.com': ('Non-Healthcare / Corporate', 'Vocis Medical Billing Services'),
    'camelbackadmin.com': ('Non-Healthcare / Corporate', 'Camelback Administrative Group'),
    'arkoshealth.com': ('Non-Healthcare / Corporate', 'Arkos Health Care Management Platform'),
    'mcw.edu': ('Hospital & Multi-Specialty Health System', 'Medical College of Wisconsin'),
    'ethnehealth.org': ('Primary Care & Family Medicine', 'Ethne Health Community Clinic'),
    'apioshealth.com': ('Primary Care & Family Medicine', 'Apios Health Telehealth Primary Care'),
    'hstart.org': ('Pediatrics & Adolescent Medicine', 'HealthyStart Maternal & Child Health'),
    'reliefclinicmd.com': ('Pain Management & Spine Care', 'Relief Clinic Medical Marijuana & Pain Care'),
    'fielmannusa.com': ('Ophthalmology & Eye Care', 'Fielmann Group Optometry & Eyewear'),
    'bioaffinitytech.com': ('Pulmonology & Sleep Medicine', 'bioAffinity Early Lung Cancer Detection'),
}

# Non-Healthcare Text Patterns
NON_HEALTHCARE_PATTERNS = [
    r"\b(chemical|polymers|petrochemical|manufacturing|plastics|refinery|industrial\s+materials|packaging|corrugated)\b",
    r"\b(car\s+dealership|used\s+cars|automotive|auto\s+repair|towing|tire\s+shop|auto\s+body|trucking|freight|logistics|limousine|airport\s+transfer|moving\s+&\s+storage|delivery\s+service|auto\s+glass)\b",
    r"\b(roofing|plumbing|hvac|electrician|contractor|construction|landscaping|pest\s+control|maid\s+service|cleaning\s+service|weed\s+control|lawn\s+care|countertops|quartz|cabinets|shutters|blinds|shower\s+door|air\s+duct|backflow|solar\s+panel)\b",
    r"\b(real\s+estate|realtor|homes\s+for\s+sale|property\s+management|mortgage|apartments\s+for\s+rent)\b",
    r"\b(law\s+firm|attorney|attorneys|lawyer|lawyers|legal\s+services|litigation)\b",
    r"\b(software|saas|cloud\s+computing|it\s+solutions|it\s+services|cyber\s+security|web\s+development|marketing\s+agency|advertising|virtual\s+receptionist|medical\s+billing|icd10\s+coding)\b",
    r"\b(county\s+government|city\s+hall|municipal|public\s+works|sheriff|police\s+department|employment\s+department|workforce\s+partnership|job\s+seeker)\b",
    r"\b(insurance\s+agency|insurance\s+group|car.*insurance|home.*insurance|auto\s+insurance|business\s+insurance|staffing|recruiting)\b",
    r"\b(university|college|preschool|daycare|early\s+childhood\s+education|private\s+school|music\s+school|climbing\s+gym|tennis|pickleball|soccer|jewelry|jewelers|rehearsal.*studio|interpretation|translation\s+services|language\s+services)\b",
    r"\b(church|ministry|synagogue|mosque|worship|congregation|parish)\b"
]

def clean_provider_name(name):
    """Extracts first and last name from a contact name."""
    if not isinstance(name, str) or not name.strip():
        return '', ''
    n = re.sub(r'[\,\/].*$', '', name).strip()
    n = re.sub(r'\b(Dr|Doctor|Mr|Mrs|Ms|MD|DO|NP|PAC|PA|FACS|RN|APRN|FACC|LCSW|OTR|PT|DPM|DDS|DMD|Jr|Sr|II|III|IV)\b\.?', '', n, flags=re.I)
    n = re.sub(r'[^a-zA-Z\s]', ' ', n).strip()
    parts = [p.strip() for p in n.split() if p.strip()]
    if len(parts) >= 2:
        return parts[0], parts[-1]
    return '', ''

def map_npi_taxonomy(tax_desc):
    """Maps CMS NPI taxonomy descriptions to standardized specialties."""
    if not tax_desc:
        return "General Healthcare / Unspecified"
    t = tax_desc.lower()
    if any(k in t for k in ['dentist', 'dental', 'orthodont', 'oral surgery', 'periodont']):
        return "Dental & Oral Surgery"
    if any(k in t for k in ['ophthalmology', 'optometry', 'eye', 'vision']):
        return "Ophthalmology & Eye Care"
    if any(k in t for k in ['chiropractic', 'chiropractor']):
        return "Chiropractic & Wellness"
    if any(k in t for k in ['podiatrist', 'podiatry', 'foot']):
        return "Podiatry (Foot & Ankle)"
    if any(k in t for k in ['physical therapist', 'physical therapy', 'physiotherapy', 'occupational therapy', 'athletic trainer']):
        return "Physical Therapy & Rehabilitation"
    if any(k in t for k in ['psychiatr', 'psycholog', 'behavioral', 'mental health', 'social worker', 'counselor', 'addiction']):
        return "Mental & Behavioral Health"
    if any(k in t for k in ['dermatology', 'dermatologist', 'skin']):
        return "Dermatology & Skin Health"
    if any(k in t for k in ['orthopedic', 'sports medicine']):
        return "Orthopedics & Sports Medicine"
    if any(k in t for k in ['cardiology', 'cardiovascular']):
        return "Cardiology & Heart Care"
    if any(k in t for k in ['obstetrics', 'gynecology', 'ob/gyn', 'midwife', 'women']):
        return "Obstetrics & Gynecology (OB/GYN)"
    if any(k in t for k in ['pediatric', 'pediatrics', 'child']):
        return "Pediatrics & Adolescent Medicine"
    if any(k in t for k in ['nephrology', 'renal', 'dialysis']):
        return "Nephrology & Kidney Care"
    if any(k in t for k in ['gastroenterology', 'hepatology', 'digestive']):
        return "Gastroenterology & Digestive Health"
    if any(k in t for k in ['neurology', 'neurosurgery', 'neuropath']):
        return "Neurology & Neurosurgery"
    if any(k in t for k in ['otolaryngology', 'audiolog', 'hearing', 'ear']):
        return "Ear, Nose & Throat (ENT / Otolaryngology)"
    if any(k in t for k in ['urology']):
        return "Urology & Men's Health"
    if any(k in t for k in ['oncology', 'hematology', 'cancer', 'chemotherapy', 'radiation']):
        return "Oncology & Hematology (Cancer Care)"
    if any(k in t for k in ['pain medicine', 'pain management', 'interventional pain']):
        return "Pain Management & Spine Care"
    if any(k in t for k in ['urgent care', 'emergency medicine']):
        return "Urgent Care & Walk-In Clinic"
    if any(k in t for k in ['allergy', 'immunology']):
        return "Allergy & Immunology"
    if any(k in t for k in ['endocrinology', 'diabetes', 'metabolism']):
        return "Endocrinology & Diabetes"
    if any(k in t for k in ['pulmonary', 'pulmonology', 'sleep medicine', 'respiratory']):
        return "Pulmonology & Sleep Medicine"
    if any(k in t for k in ['rheumatology']):
        return "Rheumatology"
    if any(k in t for k in ['surgery', 'surgeon', 'surgical', 'vascular']):
        return "Surgery (General & Vascular)"
    if any(k in t for k in ['home health', 'hospice', 'palliative', 'senior']):
        return "Home Health, Hospice & Senior Living"
    if any(k in t for k in ['pharmacy', 'pharmacist', 'rx']):
        return "Pharmacy & Clinical Pharmacology"
    if any(k in t for k in ['radiology', 'imaging', 'mri', 'x-ray']):
        return "Radiology & Diagnostic Imaging"
    if any(k in t for k in ['family medicine', 'family practice', 'internal medicine', 'general practice', 'nurse practitioner', 'physician assistant', 'primary care']):
        return "Primary Care & Family Medicine"
    return "Primary Care & Family Medicine"

def classify_text_specialty(domain, title, desc, snippet):
    """Classifies specialty based on domain slug, title, description, and snippet text."""
    combined_meta = f"{title} {desc}".lower()
    combined_all = f"{title} {desc} {snippet}".lower()
    slug = domain.split('.')[0].lower() if '.' in domain else domain.lower()

    # Check non-healthcare first
    non_health_score = 0
    for p in NON_HEALTHCARE_PATTERNS:
        if re.search(p, combined_meta, re.I):
            non_health_score += 4
        elif re.search(p, combined_all, re.I):
            non_health_score += 2

    # Check medical specialties
    scores = {}
    for spec, patterns in SPECIALTIES.items():
        score = 0
        for hint, mapped_spec in SLUG_HINTS.items():
            if hint in slug and mapped_spec == spec:
                score += 10

        for pat in patterns:
            title_matches = len(re.findall(pat, title, re.I))
            desc_matches = len(re.findall(pat, desc, re.I))
            snippet_matches = len(re.findall(pat, snippet, re.I))

            score += title_matches * 6
            score += desc_matches * 4
            score += min(snippet_matches * 2, 8)

        if score > 0:
            scores[spec] = score

    for hint, mapped_spec in SLUG_HINTS.items():
        if hint in slug:
            scores[mapped_spec] = scores.get(mapped_spec, 0) + 12

    if non_health_score >= 6 and max(scores.values(), default=0) < 5:
        return "Non-Healthcare / Corporate", f"Non-healthcare profile (score: {non_health_score})"

    if not scores:
        if non_health_score > 0:
            return "Non-Healthcare / Corporate", "Detected corporate/non-clinical entity"
        return "General Healthcare / Unspecified", "No specific specialty identified from domain"

    best_spec = max(scores, key=scores.get)
    best_score = scores[best_spec]

    if best_score < 4 and non_health_score > 3:
        return "Non-Healthcare / Corporate", "Likely corporate organization"

    if best_spec == "Hospital & Multi-Specialty Health System":
        sorted_specs = sorted(scores.items(), key=lambda x: x[1], reverse=True)
        if len(sorted_specs) > 1 and sorted_specs[1][1] >= 8 and sorted_specs[1][0] != "Primary Care & Family Medicine":
            return sorted_specs[1][0], f"Hospital Department: {sorted_specs[1][0]}"

    return best_spec, f"Website content match (score: {best_score})"

def check_webmail_heuristics(name, email_prefix):
    """Inspects webmail username and contact name for business / clinical keywords."""
    combined = f"{name} {email_prefix}".lower()

    # Non-healthcare corporate keywords
    corp_keywords = [
        'cleaning', 'clean', 'maid', 'pest', 'pool', 'marina', 'roof', 'plumb', 'electri',
        'solar', 'mover', 'moving', 'towing', 'truck', 'auto', 'mechanic', 'hvac', 'aircondition',
        'landscap', 'tree', 'paint', 'construct', 'remodel', 'realty', 'realtor', 'law', 'legal',
        'attorney', 'insurance', 'consulting', 'agency', 'finance', 'cpa', 'tax', 'appliance',
        'energy', 'digital', 'patrol', 'security', 'doodie', 'dog', 'pet', 'audio', 'sound',
        'logistics', 'freight', 'transport', 'shipping'
    ]
    if any(k in combined for k in corp_keywords):
        return "Non-Healthcare / Corporate", f"Commercial / Corporate indicator in webmail contact: '{combined[:30]}'"

    # Clinical keywords
    if any(k in combined for k in ['dentist', 'dental', 'orthodont', 'teeth', 'smile', 'dds', 'dmd']):
        return "Dental & Oral Surgery", f"Dental indicator in contact name/email: '{combined[:30]}'"
    if any(k in combined for k in ['chiro', 'spine', 'subluxation']):
        return "Chiropractic & Wellness", f"Chiropractic indicator in contact: '{combined[:30]}'"
    if any(k in combined for k in ['eye', 'vision', 'optic', 'optom']):
        return "Ophthalmology & Eye Care", f"Eye care indicator in contact: '{combined[:30]}'"
    if any(k in combined for k in ['foot', 'podiatr', 'ankle']):
        return "Podiatry (Foot & Ankle)", f"Podiatry indicator in contact: '{combined[:30]}'"
    if any(k in combined for k in ['derm', 'skin', 'medspa', 'aesthetic']):
        return "Dermatology & Skin Health", f"Dermatology indicator in contact: '{combined[:30]}'"
    if any(k in combined for k in ['pediatr', 'kids', 'child']):
        return "Pediatrics & Adolescent Medicine", f"Pediatric indicator in contact: '{combined[:30]}'"
    if any(k in combined for k in ['therapy', 'rehab', 'physio', 'physicaltherap']):
        return "Physical Therapy & Rehabilitation", f"Physical therapy indicator in contact: '{combined[:30]}'"
    if any(k in combined for k in ['psych', 'mental', 'counsel', 'behavior', 'addict', 'sober', 'wellness']):
        return "Mental & Behavioral Health", f"Mental health indicator in contact: '{combined[:30]}'"
    if any(k in combined for k in ['homehealth', 'hospice', 'hhc', 'senior', 'elder', 'nursing']):
        return "Home Health, Hospice & Senior Living", f"Home health indicator in contact: '{combined[:30]}'"
    if any(k in combined for k in ['urgent', 'walkin']):
        return "Urgent Care & Walk-In Clinic", f"Urgent care indicator in contact: '{combined[:30]}'"
    if any(k in combined for k in ['family', 'internalmed', 'primarycare', 'clinic', 'doctor', 'physician', 'rn', 'fnp']):
        return "Primary Care & Family Medicine", f"Primary care indicator in contact: '{combined[:30]}'"

    return None, None

def get_specialty_category(spec):
    """Groups specialties into standard broad categories."""
    if not spec or not isinstance(spec, str):
        return "Healthcare / Other"
    if "Non-Healthcare" in spec:
        return "Non-Healthcare / Corporate"
    if "Hospital" in spec:
        return "Health System & Hospitals"
    if any(k in spec for k in ["Primary Care", "Pediatrics", "Urgent Care", "Family Medicine"]):
        return "Primary & Ambulatory Care"
    if any(k in spec for k in [
        "Orthopedics", "Surgery", "Cardiology", "Dermatology", "Gastroenterology",
        "Nephrology", "Neurology", "Ophthalmology", "Ear, Nose", "Urology",
        "Oncology", "Obstetrics", "Endocrinology", "Pulmonology", "Rheumatology",
        "Allergy", "Pain Management", "Radiology"
    ]):
        return "Specialty & Surgical Medicine"
    if any(k in spec for k in ["Dental", "Chiropractic", "Podiatry", "Physical Therapy", "Mental", "Home Health", "Pharmacy"]):
        return "Allied Health & Therapy"
    return "Healthcare / Other"

def main():
    parser = argparse.ArgumentParser(description="Medical Specialty Classifier")
    parser.add_argument("--input", "-i", default=DEFAULT_INPUT_CSV, help="Path to input CSV")
    parser.add_argument("--output", "-o", default=DEFAULT_OUTPUT_CSV, help="Path to enriched output CSV")
    args = parser.parse_args()

    input_csv = args.input
    output_csv = args.output

    print("=" * 80)
    print("Athena Healthcare Master Data - Comprehensive Medical Specialty Enrichment")
    print("=" * 80)

    # 1. Load CSV
    print(f"\n[1/5] Loading Input CSV from: {input_csv}")
    df = pd.read_csv(input_csv)
    print(f"Total contacts: {len(df)}")

    # Detect Email column
    email_col = None
    for col in df.columns:
        if 'email' in col.lower():
            email_col = col
            break
    if not email_col:
        raise ValueError("Could not find an Email column in input CSV!")

    # Detect Name column
    name_col = None
    for col in df.columns:
        if 'name' in col.lower():
            name_col = col
            break
    if not name_col:
        name_col = df.columns[0]

    # Detect Sent Status / Unnamed column
    status_col = None
    for col in df.columns:
        if 'status' in col.lower() or 'unnamed' in col.lower() or 'sent' in col.lower():
            status_col = col
            break

    # Extract clean domain
    df['Domain'] = df[email_col].astype(str).str.extract(r'@([a-zA-Z0-9.-]+)')[0].str.lower().fillna('')
    df['Email_Prefix'] = df[email_col].astype(str).apply(lambda x: x.split('@')[0].lower() if '@' in str(x) else '')

    # 2. Load Domain Metadata Cache
    print(f"\n[2/5] Loading Domain Metadata Cache...")
    with open(DOMAIN_CACHE_FILE, "r", encoding="utf-8") as f:
        domain_cache = json.load(f)
    print(f"Cached domains present: {len(domain_cache)}")

    # 3. Load Local CMS NPI Cache
    print(f"\n[3/5] Indexing Local CMS NPI Cache ({LOCAL_NPI_CACHE_FILE})...")
    local_npi_data = {}
    if os.path.exists(LOCAL_NPI_CACHE_FILE):
        try:
            with open(LOCAL_NPI_CACHE_FILE, "r", encoding="utf-8") as f:
                local_npi_data = json.load(f)
            print(f"Total CMS NPI records loaded: {len(local_npi_data)}")
        except Exception as e:
            print(f"Warning: Could not load local NPI cache: {e}")

    # Build local NPI lookup maps
    npi_official_map = {}
    npi_individual_map = {}
    for npi, rec in local_npi_data.items():
        spec = rec.get('Primary Specialty', '')
        mapped_spec = map_npi_taxonomy(spec)
        auth = rec.get('Authorized Official', '')
        pname = rec.get('Practice Name', '')
        
        if auth:
            auth_clean = re.sub(r'\(.*?\)', '', auth).strip().lower()
            if auth_clean and mapped_spec and mapped_spec.strip():
                npi_official_map[auth_clean] = (mapped_spec, f"CMS NPI Authorized Official: {auth}")
        if rec.get('NPI Type') == 'Individual (NPI-1)' and pname:
            pname_clean = re.sub(r'\b(MD|DO|NP|PA|DDS|DMD|DPM|PC|PLLC)\b\.?', '', pname, flags=re.I).strip().lower()
            if pname_clean and mapped_spec and mapped_spec.strip():
                npi_individual_map[pname_clean] = (mapped_spec, f"CMS NPI Individual Provider: {pname}")

    # 4. Load Webmail NPPES Cache
    print(f"\n[4/5] Loading Webmail NPPES Registry Cache...")
    webmail_resolved = {}
    if os.path.exists(WEBMAIL_CACHE_FILE):
        try:
            with open(WEBMAIL_CACHE_FILE, "r", encoding="utf-8") as f:
                webmail_resolved = json.load(f)
            print(f"Webmail NPPES entries loaded: {len(webmail_resolved)}")
        except Exception as e:
            print(f"Warning: Could not load webmail NPPES cache: {e}")

    # 5. Classify Domains
    print(f"\n[5/5] Classifying Domains with Intelligence Engine...")
    domain_specialty_map = {}
    for dom, meta in domain_cache.items():
        if dom in KNOWN_DOMAINS:
            domain_specialty_map[dom] = KNOWN_DOMAINS[dom]
            continue

        slug = dom.split('.')[0].lower()
        title = meta.get('title', '')
        desc = meta.get('desc', '')
        snippet = meta.get('snippet', '')
        status = meta.get('status', '')

        if status in ['dead_dns', 'unreachable']:
            matched = False
            for hint, mapped_spec in SLUG_HINTS.items():
                if hint in slug:
                    domain_specialty_map[dom] = (mapped_spec, f"Domain Slug indicator: '{hint}'")
                    matched = True
                    break
            if not matched:
                domain_specialty_map[dom] = ("General Healthcare / Unspecified", "Domain inactive / DNS unreachable")
        else:
            spec, reason = classify_text_specialty(dom, title, desc, snippet)
            domain_specialty_map[dom] = (spec, reason)

    # 6. Map Specialties to all Contacts
    print(f"\nMapping Final Medical Specialties to all {len(df)} Contacts...")
    final_specialties = []
    final_categories = []
    final_sources = []
    final_confidence = []

    for idx, row in df.iterrows():
        name = str(row[name_col]).strip() if pd.notna(row[name_col]) else ""
        name_lower = name.lower()
        email = str(row[email_col]).strip()
        dom = row['Domain']
        email_prefix = row['Email_Prefix']

        spec = "General Healthcare / Unspecified"
        source = "Domain Metadata"
        conf = "Medium"

        # A. Check Webmail Contacts
        if dom in WEBMAIL_DOMAINS:
            # 1. NPPES Registry match
            if name_lower in webmail_resolved:
                w_info = webmail_resolved[name_lower]
                spec = w_info['specialty']
                cred = w_info.get('credential', '')
                tax = w_info.get('raw_taxonomy', '')
                source = f"CMS NPI Registry ({cred} - {tax})" if cred else f"CMS NPI Registry ({tax})"
                conf = "High"
            # 2. Local NPI authorized official match
            elif name_lower in npi_official_map:
                spec, source = npi_official_map[name_lower]
                conf = "High"
            # 3. Local NPI individual provider match
            elif name_lower in npi_individual_map:
                spec, source = npi_individual_map[name_lower]
                conf = "High"
            else:
                # 4. Check webmail username / contact name heuristics
                heur_spec, heur_source = check_webmail_heuristics(name, email_prefix)
                if heur_spec:
                    spec = heur_spec
                    source = heur_source
                    conf = "High" if "Corporate" in heur_spec else "Medium"
                else:
                    spec = "Private Practice / Independent Provider"
                    source = "Independent Webmail Contact (Unmatched in Registry)"
                    conf = "Medium"
        else:
            # B. Custom Domain Contacts
            dom_spec, dom_reason = domain_specialty_map.get(dom, ("General Healthcare / Unspecified", "No domain data"))
            local_npi_match = npi_official_map.get(name_lower) or npi_individual_map.get(name_lower)

            if dom in KNOWN_DOMAINS:
                spec = KNOWN_DOMAINS[dom][0]
                source = KNOWN_DOMAINS[dom][1]
                conf = "High"
            elif local_npi_match and dom_spec in ["Hospital & Multi-Specialty Health System", "General Healthcare / Unspecified"]:
                spec = local_npi_match[0]
                source = f"{local_npi_match[1]} (at {dom})"
                conf = "High"
            elif dom_spec != "General Healthcare / Unspecified":
                spec = dom_spec
                source = dom_reason
                conf = "High" if ("score" in dom_reason and int(re.search(r'score:\s*(\d+)', dom_reason).group(1)) >= 8) or "indicator" in dom_reason else "Medium"
            elif local_npi_match:
                spec = local_npi_match[0]
                source = local_npi_match[1]
                conf = "High"
            else:
                # Fallback slug check
                slug = dom.split('.')[0].lower()
                matched_slug = False
                for hint, mapped_spec in SLUG_HINTS.items():
                    if hint in slug:
                        spec = mapped_spec
                        source = f"Domain Slug indicator: '{hint}'"
                        conf = "Medium"
                        matched_slug = True
                        break
                if not matched_slug:
                    spec = "General Healthcare / Unspecified"
                    source = dom_reason
                    conf = "Medium"

        if not spec or not isinstance(spec, str) or not spec.strip():
            spec = "General Healthcare / Unspecified"

        cat = get_specialty_category(spec)

        final_specialties.append(spec)
        final_categories.append(cat)
        final_sources.append(source)
        final_confidence.append(conf)

    # Assign enriched columns
    df['Medical Specialty'] = final_specialties
    df['Specialty Category'] = final_categories
    df['Specialty Source / Evidence'] = final_sources
    df['Confidence'] = final_confidence

    # Set 'Specialty' column as well
    df['Specialty'] = final_specialties

    # Standardize Sent Status column name
    if status_col and status_col != 'Sent Status':
        df.rename(columns={status_col: 'Sent Status'}, inplace=True)

    # Build clean enriched output
    cols = [name_col, email_col]
    if 'Sent Status' in df.columns:
        cols.append('Sent Status')
    cols.extend(['Medical Specialty', 'Specialty Category', 'Specialty Source / Evidence', 'Confidence'])

    enriched_df = df[cols].rename(columns={email_col: 'Email ID' if email_col != 'Email ID' else email_col})
    enriched_df.to_csv(output_csv, index=False)
    print(f"\n[OK] Enriched CSV saved to: {output_csv}")

    # Also update the input CSV in place with Medical Specialty added
    input_update_cols = [c for c in df.columns if c not in ['Domain', 'Email_Prefix', 'Specialty Category', 'Specialty Source / Evidence', 'Confidence']]
    df[input_update_cols].to_csv(input_csv, index=False)
    print(f"[OK] Original CSV updated in place at: {input_csv}")

    # Print Summary Breakdown
    print("\n" + "=" * 80)
    print("FINAL MEDICAL SPECIALTY DISTRIBUTION SUMMARY")
    print("=" * 80)
    top_specs = enriched_df['Medical Specialty'].value_counts()
    for spec, count in top_specs.head(30).items():
        pct = (count / len(enriched_df)) * 100
        print(f"  {spec:<45} : {count:>5} ({pct:>5.1f}%)")
    print("-" * 80)
    print(f"  {'Total Contacts Processed':<45} : {len(enriched_df):>5} (100.0%)")
    print("=" * 80)

    print("\n" + "=" * 80)
    print("DISTRIBUTION BY SPECIALTY CATEGORY")
    print("=" * 80)
    for cat, count in enriched_df['Specialty Category'].value_counts().items():
        pct = (count / len(enriched_df)) * 100
        print(f"  {cat:<45} : {count:>5} ({pct:>5.1f}%)")
    print("=" * 80)

if __name__ == "__main__":
    main()
