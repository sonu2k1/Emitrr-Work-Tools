#!/usr/bin/env python3
"""
US Chiropractic Practices Finder (Name & Domain Scraper).

Interactive or CLI-based scraper to find the best chiropractic practices
in any US state (or all 50 states) with Practice Name, Domain, Rating, and Reviews.
"""

import argparse
import csv
import json
import os
import warnings
from typing import Dict, List, Set

warnings.filterwarnings("ignore")

from rich.console import Console
from rich.panel import Panel
from rich.prompt import Prompt
from rich.table import Table
from rich.text import Text
from rich import box

from scraper import ChiropracticScraper
from valentin import US_STATES_HUBS, resolve_state_input

console = Console()
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
OUTPUT_DIR = os.path.join(SCRIPT_DIR, "output")


def print_banner():
    banner = Text()
    banner.append("🦴 US CHIROPRACTIC PRACTICES FINDER 🦴\n", style="bold cyan")
    banner.append("Best Chiropractic Practices in (State), USA — Practice Name & Domain Scraper\n", style="italic white")
    banner.append("Powered by Valentin.app Geocoding + Google Maps Localized Search", style="dim")
    console.print(Panel(banner, box=box.ROUNDED, border_style="cyan", padding=(1, 2)))


def parse_states(state_input: str) -> List[tuple]:
    s = state_input.strip()
    if s.lower() in ("all", "usa", "50", "*"):
        return [(code, name, cities) for code, (name, cities) in US_STATES_HUBS.items()]
    selected = []
    for part in s.split(","):
        part = part.strip()
        if not part:
            continue
        code, name, cities = resolve_state_input(part)
        if code:
            selected.append((code, name, cities))
        else:
            console.print(f"[yellow]Warning:[/] Unknown US state '{part}', skipping.")
    return selected


def get_next_output_paths(label: str) -> tuple:
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    safe = label.replace(",", "").replace(" ", "_")
    idx = 1
    while os.path.exists(os.path.join(OUTPUT_DIR, f"{safe}_chiropractic_{idx}.csv")):
        idx += 1
    base = os.path.join(OUTPUT_DIR, f"{safe}_chiropractic_{idx}")
    return base + ".csv", base + ".json"


def save_results(results: List[Dict], csv_path: str, json_path: str):
    if not results:
        return
    # Sort best practices first: highest Rating, then highest Reviews
    sorted_rows = sorted(
        results,
        key=lambda r: (
            float(r["Rating"]) if str(r.get("Rating", "")).strip() else 0.0,
            int(r.get("Reviews") or 0),
        ),
        reverse=True,
    )
    fieldnames = ["Practice Name", "Domain", "Rating", "Reviews", "State", "Location", "Website URL", "Source"]
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(sorted_rows)
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(sorted_rows, f, indent=2, ensure_ascii=False)


def main():
    parser = argparse.ArgumentParser(description="Find best chiropractic practices in US states with Name & Domain")
    parser.add_argument("--state", type=str, default="", help="US State name/code (e.g., TX, California, 'TX,FL', or 'all')")
    parser.add_argument("--limit", type=int, default=0, help="Max practices per state (0 = unlimited/all)")
    parser.add_argument("--no-headless", action="store_true", help="Show browser window")
    args = parser.parse_args()

    print_banner()

    if args.state:
        state_input = args.state
        limit_per_state = args.limit if args.limit > 0 else 1000
    else:
        console.print("\n[bold yellow]👉 Step 1: Enter Target US State(s):[/]")
        console.print("[dim]Examples: TX, California, Florida, 'TX, FL, NY', or 'all' for all 50 states[/dim]")
        state_input = Prompt.ask("[bold green]Enter US State(s)[/]", default="Texas").strip()

        console.print("\n[bold yellow]👉 Step 2: Maximum Practices per State:[/]")
        lim_str = Prompt.ask("[bold green]Enter max practices per state (or 'all')[/]", default="all").strip()
        if lim_str.lower() in ("all", "unlimited", "0", ""):
            limit_per_state = 1000
        else:
            try:
                limit_per_state = max(1, int(lim_str))
            except ValueError:
                limit_per_state = 1000

    targets = parse_states(state_input)
    if not targets:
        console.print("[red]No valid US states selected. Exiting.[/]")
        return

    label = targets[0][1] if len(targets) == 1 else ("All_USA" if len(targets) >= 40 else f"{len(targets)}_States")
    csv_path, json_path = get_next_output_paths(label)

    scraper = ChiropracticScraper(headless=not args.no_headless)
    all_results: List[Dict] = []
    seen_domains: Set[str] = set()
    seen_names: Set[str] = set()

    def on_progress(event):
        if isinstance(event, dict):
            r_str = f"⭐ {event['Rating']} ({event['Reviews']})" if event.get("Rating") else ""
            console.print(f"  [green]✓[/] [bold]{event['Practice Name']}[/] -> [cyan]{event['Domain']}[/] {r_str}")
        else:
            console.print(f"  {event}")

    try:
        for code, state_name, cities in targets:
            console.print(f"\n[bold magenta]=== Scraping Best Chiropractic Practices in {state_name} ({code}) ===[/]")
            state_results: List[Dict] = []

            # Search each major city hub in the state
            for city in cities:
                if len(state_results) >= limit_per_state:
                    break
                remaining = limit_per_state - len(state_results)
                batch = scraper.scrape_location(
                    location=city,
                    state_name=state_name,
                    limit=remaining,
                    seen_domains=seen_domains,
                    seen_names=seen_names,
                    progress_callback=on_progress,
                )
                state_results.extend(batch)
                all_results.extend(batch)
                save_results(all_results, csv_path, json_path)

            # Web search fallback if Maps returned very few
            if len(state_results) < min(10, limit_per_state):
                fb = scraper.fallback_web_search(
                    state_name=state_name,
                    limit=limit_per_state - len(state_results),
                    seen_domains=seen_domains,
                    seen_names=seen_names,
                )
                if fb:
                    console.print(f"  [cyan]+{len(fb)} practices from Web Search fallback[/]")
                    all_results.extend(fb)
                    save_results(all_results, csv_path, json_path)

    except KeyboardInterrupt:
        console.print("\n[yellow]Interrupted by user! Saving collected results...[/]")
        save_results(all_results, csv_path, json_path)

    save_results(all_results, csv_path, json_path)

    if all_results:
        table = Table(title=f"Top Extracted Chiropractic Practices ({len(all_results)} total)", box=box.ROUNDED)
        table.add_column("Practice Name", style="bold white")
        table.add_column("Domain", style="cyan")
        table.add_column("Rating", style="yellow")
        table.add_column("Reviews", style="green")
        table.add_column("Location", style="dim")

        top_preview = sorted(
            all_results,
            key=lambda r: (float(r["Rating"]) if str(r.get("Rating", "")).strip() else 0.0, int(r.get("Reviews") or 0)),
            reverse=True,
        )[:15]
        for row in top_preview:
            table.add_row(str(row["Practice Name"]), str(row["Domain"]), str(row["Rating"]), str(row["Reviews"]), str(row["Location"]))
        console.print(table)
        console.print(f"\n[bold green]Saved CSV:[/] {csv_path}")
        console.print(f"[bold green]Saved JSON:[/] {json_path}")
    else:
        console.print("[red]No chiropractic practices extracted.[/]")


if __name__ == "__main__":
    main()
