#!/usr/bin/env python3
"""
US Home Senior Care Clinics Finder (Clinic Name & Domain Scraper).

Interactive or CLI-based parallel scraper to find the best home senior care clinics
in any US state (or all 50 states) with Clinic Name, Domain, Rating, and Reviews.
"""

import argparse
import csv
import json
import os
import threading
import warnings
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Dict, List, Set

warnings.filterwarnings("ignore")

from rich.console import Console
from rich.panel import Panel
from rich.prompt import Prompt
from rich.table import Table
from rich.text import Text
from rich import box

from scraper import HomeSeniorCareScraper
from valentin import US_STATES_HUBS, resolve_state_input

console = Console()
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
OUTPUT_DIR = os.path.join(SCRIPT_DIR, "output")


def print_banner():
    banner = Text()
    banner.append("🏡 US HOME SENIOR CARE CLINICS FINDER 🏡\n", style="bold cyan")
    banner.append("Best Home Senior Care Clinics in (State), USA — Name & Domain Scraper\n", style="italic white")
    banner.append("Powered by Valentin.app Geocoding + Parallel Google Maps Search", style="dim")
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
    while os.path.exists(os.path.join(OUTPUT_DIR, f"{safe}_home_senior_care_{idx}.csv")):
        idx += 1
    base = os.path.join(OUTPUT_DIR, f"{safe}_home_senior_care_{idx}")
    return base + ".csv", base + ".json"


def save_results(results: List[Dict], csv_path: str, json_path: str):
    if not results:
        return
    sorted_rows = sorted(
        results,
        key=lambda r: (
            float(r["Rating"]) if str(r.get("Rating", "")).strip() else 0.0,
            int(r.get("Reviews") or 0),
        ),
        reverse=True,
    )
    fieldnames = ["Clinic Name", "Domain", "Rating", "Reviews", "State", "Location", "Website URL", "Source"]
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(sorted_rows)
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(sorted_rows, f, indent=2, ensure_ascii=False)


def main():
    parser = argparse.ArgumentParser(description="Find best home senior care clinics in US states with Name & Domain")
    parser.add_argument("--state", type=str, default="", help="US State name/code (e.g., TX, California, 'TX,FL', or 'all')")
    parser.add_argument("--limit", type=int, default=0, help="Max clinics per state (0 = unlimited/all)")
    parser.add_argument("--workers", type=int, default=4, help="Parallel browser workers (default: 4)")
    parser.add_argument("--no-headless", action="store_true", help="Show browser window")
    args = parser.parse_args()

    print_banner()

    if args.state:
        state_input = args.state
        limit_per_state = args.limit if args.limit > 0 else 1000
        workers = max(1, args.workers)
    else:
        console.print("\n[bold yellow]👉 Step 1: Enter Target US State(s):[/]")
        console.print("[dim]Examples: TX, California, Florida, 'TX, FL, NY', or 'all' for all 50 states[/dim]")
        state_input = Prompt.ask("[bold green]Enter US State(s)[/]", default="Texas").strip()

        console.print("\n[bold yellow]👉 Step 2: Maximum Clinics per State:[/]")
        lim_str = Prompt.ask("[bold green]Enter max clinics per state (or 'all')[/]", default="all").strip()
        if lim_str.lower() in ("all", "unlimited", "0", ""):
            limit_per_state = 1000
        else:
            try:
                limit_per_state = max(1, int(lim_str))
            except ValueError:
                limit_per_state = 1000

        w_str = Prompt.ask("[bold green]Parallel browser workers (1-6)[/]", default="4").strip()
        try:
            workers = max(1, min(6, int(w_str)))
        except ValueError:
            workers = 4

    targets = parse_states(state_input)
    if not targets:
        console.print("[red]No valid US states selected. Exiting.[/]")
        return

    label = targets[0][1] if len(targets) == 1 else ("All_USA" if len(targets) >= 40 else f"{len(targets)}_States")
    csv_path, json_path = get_next_output_paths(label)

    scraper = HomeSeniorCareScraper(headless=not args.no_headless)
    all_results: List[Dict] = []
    seen_domains: Set[str] = set()
    seen_names: Set[str] = set()
    state_counts: Dict[str, int] = {name: 0 for _, name, _ in targets}
    shared_lock = threading.Lock()
    print_lock = threading.Lock()

    def on_progress(event):
        with print_lock:
            if isinstance(event, dict):
                r_str = f"⭐ {event['Rating']} ({event['Reviews']})" if event.get("Rating") else ""
                console.print(f"  [green]✓[/] [bold]{event['Clinic Name']}[/] -> [cyan]{event['Domain']}[/] {r_str} [dim]({event['Location']})[/]")
            else:
                console.print(f"  {event}")

    def process_city(code: str, state_name: str, city: str):
        with shared_lock:
            if state_counts[state_name] >= limit_per_state:
                return []
            remaining = limit_per_state - state_counts[state_name]
        batch = scraper.scrape_location(
            location=city,
            state_name=state_name,
            limit=remaining,
            seen_domains=seen_domains,
            seen_names=seen_names,
            lock=shared_lock,
            progress_callback=on_progress,
        )
        with shared_lock:
            state_counts[state_name] += len(batch)
            all_results.extend(batch)
            save_results(all_results, csv_path, json_path)
        return batch

    # Flatten (state, city) tasks
    city_tasks = []
    for code, state_name, cities in targets:
        for city in cities:
            city_tasks.append((code, state_name, city))

    console.print(f"\n[bold cyan]Running {len(city_tasks)} city hub(s) across {len(targets)} state(s) with {workers} parallel worker(s)...[/]")

    try:
        with ThreadPoolExecutor(max_workers=workers) as executor:
            futures = [executor.submit(process_city, code, state_name, city) for code, state_name, city in city_tasks]
            for fut in as_completed(futures):
                try:
                    fut.result()
                except Exception as exc:
                    with print_lock:
                        console.print(f"[yellow]Worker warning:[/] {exc}")

        # Web search fallback for any state that got < 10 clinics
        for _, state_name, _ in targets:
            with shared_lock:
                cnt = state_counts[state_name]
            if cnt < min(10, limit_per_state):
                fb = scraper.fallback_web_search(
                    state_name=state_name,
                    limit=limit_per_state - cnt,
                    seen_domains=seen_domains,
                    seen_names=seen_names,
                    lock=shared_lock,
                )
                if fb:
                    with shared_lock:
                        all_results.extend(fb)
                        save_results(all_results, csv_path, json_path)
                    console.print(f"  [cyan]+{len(fb)} clinics for {state_name} from Web Search fallback[/]")

    except KeyboardInterrupt:
        console.print("\n[yellow]Interrupted by user! Saving collected results...[/]")
        with shared_lock:
            save_results(all_results, csv_path, json_path)

    with shared_lock:
        save_results(all_results, csv_path, json_path)

    if all_results:
        table = Table(title=f"Top Extracted Home Senior Care Clinics ({len(all_results)} total)", box=box.ROUNDED)
        table.add_column("Clinic Name", style="bold white")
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
            table.add_row(str(row["Clinic Name"]), str(row["Domain"]), str(row["Rating"]), str(row["Reviews"]), str(row["Location"]))
        console.print(table)
        console.print(f"\n[bold green]Saved CSV:[/] {csv_path}")
        console.print(f"[bold green]Saved JSON:[/] {json_path}")
    else:
        console.print("[red]No home senior care clinics extracted.[/]")


if __name__ == "__main__":
    main()
