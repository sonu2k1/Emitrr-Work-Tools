#!/usr/bin/env bash
# Script to run process_campaign.py with default paths
cd "$(dirname "$0")"
python3 process_campaign.py "$@"
