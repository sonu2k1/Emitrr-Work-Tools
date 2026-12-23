#!/usr/bin/env bash
# One-command CSV Collator
# Merges all CSV files in this directory into a single master sheet

DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"
python3 "$DIR/collate.py" "$@"

