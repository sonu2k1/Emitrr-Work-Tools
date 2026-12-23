#!/usr/bin/env python3
"""
Tool: nov email campaigns processor
Purpose: Extracts individual contacts (First Name, Email) from the 'Owner' field in input campaign CSV,
         splits multi-contact accounts into separate rows, and retains Account Name and product flags
         (isTexting, isVoiceAIAgent, isPhone, isFax).
"""

import os
import sys
import re
import argparse
import pandas as pd

# Generic or non-personal tokens to check against display names
GENERIC_NAMES = {
    'admin', 'dental office', 'office', 'front office', 'front desk', 'front desk -1',
    'office manager', 'billing', 'support', 'info', 'contact', 'team',
    'dental', 'core sport', 'aesthetic envy', 'the vintage modern dentistry',
    'pa central dental', 'the art of orthodontics', 'clearwater cardiovascular',
    'oak tree behavioral services, inc.', 'ssbl, llc', 'bsc', 'brightstar care office',
    'the dental office of katy'
}

BUSINESS_KEYWORDS = {
    'counseling', 'hygiene', 'center', 'dentistry', 'clinic', 'services', 'service',
    'associates', 'department', 'cardiovascular', 'behavioral', 'orthodontics',
    'modern dentistry'
}

SUFFIXES = {
    'phd', 'md', 'cfo', 'ceo', 'coo', 'fnp-bc', 'fnp', 'np', 'pa', 'd.o.', 'do',
    'm.d.', 'branch manager', 'llc', 'inc.', 'inc', 'pc', 'jr', 'sr', 'ii', 'iii'
}

PREFIXES_REGEX = re.compile(r'^(dr\.|dr|mr\.|mr|mrs\.|mrs|ms\.|ms)\s+', re.IGNORECASE)
EMAIL_REGEX = re.compile(r'[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+')


def is_business_or_generic(name: str) -> bool:
    if not name:
        return True
    low = name.lower().strip()
    if low in GENERIC_NAMES or low.strip('. ') in GENERIC_NAMES:
        return True
    if "'s" in low:
        return True
    for kw in BUSINESS_KEYWORDS:
        if kw in low:
            return True
    return False


def extract_first_from_email(email: str) -> str:
    """Extract a probable first name from an email address when display name is missing or generic."""
    if not email or '@' not in email:
        return ''
    u = email.split('@')[0].strip()
    u = re.sub(r'^mailto:', '', u, flags=re.I)
    
    # If dot or underscore in username: e.g. first.last -> first
    if '.' in u:
        parts = u.split('.')
        p0 = re.sub(r'\d+', '', parts[0])
        if p0.lower() not in {'admin', 'info', 'support', 'billing', 'office', 'recruiting', 'contact', 'hello', 'it'}:
            return p0.capitalize()
    elif '_' in u:
        parts = u.split('_')
        p0 = re.sub(r'\d+', '', parts[0])
        if p0.lower() not in {'admin', 'info', 'support', 'billing', 'office', 'recruiting', 'contact', 'hello', 'it'}:
            return p0.capitalize()
            
    # Single word without dot
    cleaned = re.sub(r'\d+', '', u)
    if cleaned.lower() in {'info', 'admin', 'hello', 'support', 'billing', 'contact', 'office', 'dentaloffice', 'recruiting', 'care', 'tickets', 'scheduling', 'it'}:
        return ''
    
    # Known compound usernames
    if cleaned.lower().startswith('radhika'):
        return 'Radhika'
    if cleaned.lower().startswith('edward'):
        return 'Edward'
    if cleaned.lower().startswith('erin'):
        return 'Erin'
    if cleaned.lower().startswith('jessica'):
        return 'Jessica'
        
    return cleaned.capitalize()


def parse_contact(raw_name: str, raw_bracket: str):
    """
    Parses a single (raw_name, raw_bracket) pair into (first_name, email).
    Returns (None, None) if no valid email is found.
    """
    bracket = raw_bracket.strip(' \t\n\r,;\"\'')
    bracket = re.sub(r'^mailto:', '', bracket, flags=re.I)
    name = raw_name.strip(' \t\n\r,;\"\'')

    # Handle cases where name and email were accidentally lumped together inside brackets
    # e.g. 'Amy Hostetleramy.hostetler@yahoo.com' or 'Erika JavierErika.Javier@brightstarcare.com'
    if ' ' in bracket and '@' in bracket:
        parts = bracket.split()
        first_token = parts[0]
        rest = parts[1] if len(parts) > 1 else ''
        idx = rest.lower().find(first_token.lower())
        if idx != -1:
            if not name:
                name = first_token
            bracket = rest[idx:]
        else:
            em_m = EMAIL_REGEX.search(bracket)
            if em_m:
                bracket = em_m.group(0)
            else:
                return None, None

    em_m = EMAIL_REGEX.search(bracket)
    if not em_m:
        return None, None
    email = em_m.group(0)

    # If display name itself contains an email
    if '@' in name:
        email_first = extract_first_from_email(name)
        if email_first:
            return email_first, email
        name = ''

    # Check if name is a known business / generic entity
    if is_business_or_generic(name):
        email_first = extract_first_from_email(email)
        return (email_first, email) if email_first else ('', email)

    # Strip job title pipes (e.g. 'Name | Job Title')
    if '|' in name:
        name = name.split('|')[0].strip()

    # Strip parenthetical annotations (e.g. 'Dr. VJ Periyakoil (main)')
    name = re.sub(r'\(.*?\)', '', name).strip()

    # Handle comma-separated names
    if ',' in name:
        parts = [p.strip() for p in name.split(',') if p.strip()]
        if len(parts) >= 2:
            first_part, second_part = parts[0], parts[1]
            # Check if second part is a known credential/title or company suffix
            if second_part.lower() in SUFFIXES or any(s in second_part.lower() for s in ['manager', 'director', 'intern', 'officer', 'llc', 'inc', 'pc']):
                name = first_part
            else:
                # Format: LAST, FIRST (e.g. 'ADAMS, Susan')
                name = second_part

    # Strip prefixes like Dr., Mr., etc.
    name = PREFIXES_REGEX.sub('', name).strip()
    name = re.sub(r'^dr\.', '', name, flags=re.I).strip()
    
    # Strip trailing medical / professional suffixes
    name = re.sub(r'\s+(MD|M\.D\.|PhD|D\.O\.|DO|DDS|DMD)$', '', name, flags=re.I).strip()

    # If name is single character (e.g. 'J'), try email extraction first
    if len(name) == 1:
        email_first = extract_first_from_email(email)
        if email_first:
            return email_first, email

    # Dotted single-word names (e.g. 'Ashley.Stewart')
    if '.' in name and ' ' not in name:
        name = name.split('.')[0]

    tokens = name.split()
    if tokens:
        first = tokens[0].strip(' \t\n\r,;.\"\'-')
        if first.isupper() and len(first) > 1:
            first = first.capitalize()
        elif first.islower():
            first = first.capitalize()
        return first, email
    else:
        first = extract_first_from_email(email)
        return first, email


def process_csv(input_path: str, output_path: str):
    if not os.path.exists(input_path):
        print(f"Error: Input file not found at '{input_path}'")
        sys.exit(1)

    print(f"Reading input file: {input_path}")
    df = pd.read_csv(input_path)

    # Normalize column names in case of whitespace
    df.columns = [c.strip() for c in df.columns]

    # Verify required source columns
    required_cols = ['AccountName', 'Owner', 'isTexting', 'isVoiceAIAgent', 'isPhone', 'isFax']
    missing = [c for c in required_cols if c not in df.columns]
    if missing:
        print(f"Error: Missing required columns in input file: {missing}")
        print(f"Available columns: {list(df.columns)}")
        sys.exit(1)

    pattern = re.compile(r'([^>]*?)<([^>]+)>')

    expanded_rows = []
    total_contacts_extracted = 0
    duplicates_skipped = 0

    for idx, row in df.iterrows():
        owner_val = str(row['Owner']) if pd.notna(row['Owner']) else ''
        if not owner_val.strip():
            continue

        matches = pattern.findall(owner_val)
        seen_emails_in_row = set()

        for raw_name, raw_bracket in matches:
            first_name, email = parse_contact(raw_name, raw_bracket)
            if not email:
                continue

            email_key = email.lower()
            if email_key in seen_emails_in_row:
                duplicates_skipped += 1
                continue
            seen_emails_in_row.add(email_key)

            expanded_rows.append({
                'First Name': first_name,
                'Email': email,
                'Account Name': row['AccountName'],
                'isTexting': row['isTexting'],
                'isVoiceAIAgent': row['isVoiceAIAgent'],
                'isPhone': row['isPhone'],
                'isFax': row['isFax']
            })
            total_contacts_extracted += 1

    out_df = pd.DataFrame(expanded_rows)

    # Ensure output directory exists
    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    out_df.to_csv(output_path, index=False)

    print("\n--- Processing Summary ---")
    print(f"Input Accounts Processed: {len(df)}")
    print(f"Total Contacts Extracted: {total_contacts_extracted}")
    print(f"Duplicates Skipped (within same account): {duplicates_skipped}")
    print(f"Output Saved To: {output_path}")
    print(f"Output Shape: {out_df.shape} (Rows, Columns)")
    print(f"Output Columns: {list(out_df.columns)}")


def main():
    default_dir = os.path.dirname(os.path.abspath(__file__))
    default_input = os.path.join(default_dir, "nov email campaigns-  copy - Main.csv")
    default_output = os.path.join(default_dir, "nov_email_campaigns_extracted.csv")

    parser = argparse.ArgumentParser(description="Process campaign CSV and extract contacts from Owner field.")
    parser.add_argument("--input", "-i", default=default_input, help="Path to input CSV file")
    parser.add_argument("--output", "-o", default=default_output, help="Path to output CSV file")

    args = parser.parse_args()
    process_csv(args.input, args.output)


if __name__ == "__main__":
    main()
