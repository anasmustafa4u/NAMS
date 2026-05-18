"""
stage5_monitor.py
=================
NAMS — Stage 5: Automated Network Health Monitoring

Run (all devices):
    python stage5_monitor.py

Run (filter by site):
    python stage5_monitor.py --site HQ

Run (override thresholds):
    CPU_THRESH_PERCENT=90 MEM_THRESH_PERCENT=90 python stage5_monitor.py
"""

import argparse
import sys
import time
from pathlib import Path

from core.logger import setup_logger, log
from core.inventory import load_inventory
from core.monitor import monitor_all_devices, CPU_THRESH_PERCENT, MEM_THRESH_PERCENT
from core.monitor_reporter import (
    print_monitor_summary,
    print_active_alerts,
    save_monitoring_report,
)
from core.formatter import console, print_banner, print_section


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="stage5_monitor.py",
        description="NAMS Stage 5 — Automated Network Monitoring System",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--site",      metavar="SITE", help="Filter by site name")
    parser.add_argument("--role",      metavar="ROLE", help="Filter by device role")
    parser.add_argument("--tags",      metavar="TAG",  nargs="+", help="Filter by tags")
    parser.add_argument("--workers",   type=int,       default=None, help="Parallel SSH threads")
    parser.add_argument("--inventory", metavar="PATH", default=None)
    return parser.parse_args()


def run_stage5() -> int:
    args = _parse_args()

    print_banner()
    console.print(
        "  [bold cyan]Stage 5[/bold cyan] — "
        "[dim]Network Health & Reachability Monitoring[/dim]\n"
    )

    # Load Inventory
    print_section("Loading Device Inventory")
    inventory_path = Path(args.inventory) if args.inventory else None
    try:
        devices = load_inventory(
            path=inventory_path,
            filter_site=args.site,
            filter_role=args.role,
            filter_tags=args.tags,
        )
    except Exception as exc:
        console.print(f"\n  [bold red]✗ ERROR:[/bold red] {exc}\n")
        return 1

    if not devices:
        console.print("  [yellow]⚠ No devices to monitor.[/yellow]\n")
        return 0

    console.print(f"  [cyan]Monitoring target:[/cyan] [bold]{len(devices)} device(s)[/bold]")
    console.print(f"  [dim]Thresholds — CPU: {CPU_THRESH_PERCENT}% | Mem: {MEM_THRESH_PERCENT}%[/dim]\n")

    # Execute Monitoring
    print_section("Executing Health Checks")
    max_workers = args.workers or int(__import__("os").getenv("MAX_WORKERS", "10"))
    
    start_time = time.monotonic()
    results = monitor_all_devices(devices, max_workers=max_workers)
    elapsed = time.monotonic() - start_time

    # Report
    print_monitor_summary(results, CPU_THRESH_PERCENT, MEM_THRESH_PERCENT, elapsed)
    print_active_alerts(results)

    # Save JSON Report
    print_section("Saving Monitoring Report")
    report_path = save_monitoring_report(results, elapsed)
    console.print(f"  [green]✓[/green] JSON report → [cyan]{report_path.name}[/cyan]\n")

    # Exit Status
    failed = sum(1 for r in results if not r.is_healthy)
    if failed == 0:
        console.print(f"  [bold green]✓ All {len(results)} devices are healthy.[/bold green]\n")
        log.info(f"Stage 5 finished — 0 failures")
        return 0
    else:
        console.print(f"  [bold red]✗ {failed}/{len(results)} devices require attention.[/bold red]\n")
        log.warning(f"Stage 5 finished — {failed} failures")
        return 1


if __name__ == "__main__":
    setup_logger()
    log.info("=" * 60)
    log.info("NAMS Stage 5 — Monitoring Starting")
    log.info("=" * 60)
    sys.exit(run_stage5())
