"""
stage3_backup.py
================
NAMS — Stage 3: Automated Configuration Backup System
Enterprise-grade entry point for multi-device config backup with
change detection, validation, rotation, and JSON reporting.

What this script does:
-----------------------
1. Initializes logging (console + rotating file)
2. Loads device inventory from data/devices.json
3. Connects to all devices in parallel (ThreadPoolExecutor)
4. Executes `show running-config` on each device
5. Validates each backup (non-empty, contains Cisco markers)
6. Saves to backups/<device_id>/<id>_<timestamp>_running-config.txt
7. Computes SHA-256 checksum and detects config changes
8. Rotates old backups (keeps latest MAX_BACKUPS_PER_DEVICE)
9. Prints Rich summary table + change alerts + failure guidance
10. Saves machine-readable JSON backup report

Run (all devices):
    python stage3_backup.py

Run (filtered):
    python stage3_backup.py --site HQ
    python stage3_backup.py --role router
    python stage3_backup.py --tags core

Prerequisites:
    source venv/bin/activate
    cp .env.example .env     ← set MOCK_ROUTER=True for offline testing

Enterprise context:
    This script represents a typical "nightly backup job" run via cron:
        0 2 * * * /opt/nams/venv/bin/python /opt/nams/stage3_backup.py
    The --site and --role flags allow targeted backup windows:
        Datacentre devices at 02:00, branch devices at 03:00 (to stagger load)
"""

import argparse
import sys
import time
from pathlib import Path

from core.logger import setup_logger, log
from core.inventory import load_inventory
from core.backup import backup_all_devices
from core.backup_reporter import (
    print_backup_summary,
    print_change_alerts,
    print_backup_failure_details,
    print_backup_files,
    save_backup_report,
)
from core.formatter import console, print_banner, print_section


# ===========================================================================
# CLI argument parser
# ===========================================================================

def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="stage3_backup.py",
        description="NAMS Stage 3 — Automated Configuration Backup System",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  python stage3_backup.py\n"
            "  python stage3_backup.py --site HQ\n"
            "  python stage3_backup.py --role router\n"
            "  python stage3_backup.py --tags core gateway\n"
            "  python stage3_backup.py --workers 20\n"
        ),
    )
    parser.add_argument("--site",      metavar="SITE", help="Filter by site name")
    parser.add_argument("--role",      metavar="ROLE", help="Filter by device role")
    parser.add_argument("--tags",      metavar="TAG",  nargs="+", help="Filter by tags (all must match)")
    parser.add_argument("--workers",   type=int,       default=None, help="Parallel SSH threads (default: 10)")
    parser.add_argument("--inventory", metavar="PATH", default=None, help="Custom inventory file path")
    return parser.parse_args()


# ===========================================================================
# Main workflow
# ===========================================================================

def run_stage3() -> int:
    """Execute the full Stage 3 backup workflow. Returns shell exit code."""
    args = _parse_args()

    # -----------------------------------------------------------------------
    # Step 1: Banner
    # -----------------------------------------------------------------------
    print_banner()
    console.print(
        "  [bold cyan]Stage 3[/bold cyan] — "
        "[dim]Automated Configuration Backup System[/dim]\n"
    )

    # -----------------------------------------------------------------------
    # Step 2: Load inventory
    # -----------------------------------------------------------------------
    print_section("Loading Device Inventory")
    inventory_path = Path(args.inventory) if args.inventory else None

    try:
        devices = load_inventory(
            path=inventory_path,
            filter_site=args.site,
            filter_role=args.role,
            filter_tags=args.tags,
        )
    except FileNotFoundError as exc:
        console.print(f"\n  [bold red]✗ ERROR:[/bold red] {exc}\n")
        return 1
    except Exception as exc:
        log.exception(f"Inventory load failed: {exc}")
        return 1

    if not devices:
        console.print("  [yellow]⚠ No devices matched filters. Nothing to back up.[/yellow]\n")
        return 0

    console.print(f"  [cyan]Devices targeted:[/cyan]  [bold]{len(devices)}[/bold]")
    for d in devices:
        tags_str = f"  [dim][{', '.join(d.tags)}][/dim]" if d.tags else ""
        console.print(
            f"    [dim]•[/dim] [bold white]{d.id}[/bold white]  "
            f"[dim]{d.host}[/dim]  "
            f"[cyan]{d.site}/{d.role}[/cyan]"
            f"{tags_str}"
        )
    console.print()

    # -----------------------------------------------------------------------
    # Step 3: Run backups in parallel
    # -----------------------------------------------------------------------
    print_section("Running Configuration Backups")
    console.print(
        f"  [dim]Connecting to {len(devices)} device(s) and pulling running-config...[/dim]\n"
    )

    max_workers = args.workers or int(__import__("os").getenv("MAX_WORKERS", "10"))
    overall_start = time.monotonic()
    results = backup_all_devices(devices, max_workers=max_workers)
    total_elapsed = time.monotonic() - overall_start

    # -----------------------------------------------------------------------
    # Step 4: Render all reports
    # -----------------------------------------------------------------------
    print_backup_summary(results, total_elapsed)
    print_change_alerts(results)
    print_backup_failure_details(results)
    print_backup_files(results)

    # -----------------------------------------------------------------------
    # Step 5: Persist JSON report
    # -----------------------------------------------------------------------
    print_section("Saving Backup Report")
    report_path = save_backup_report(results, total_elapsed)
    console.print(
        f"  [green]✓[/green] JSON report saved → [cyan]{report_path.name}[/cyan]\n"
    )

    # -----------------------------------------------------------------------
    # Step 6: Final status
    # -----------------------------------------------------------------------
    failed_count = sum(1 for r in results if not r.success)
    changed_count = sum(1 for r in results if r.success and r.changed)

    if failed_count == 0 and changed_count == 0:
        console.print(
            f"  [bold green]✓ All {len(results)} devices backed up successfully. "
            f"No config changes detected.[/bold green]\n"
        )
        log.info(f"Stage 3 finished — {len(results)}/{len(results)} succeeded, 0 changes")
        return 0
    elif failed_count == 0:
        console.print(
            f"  [bold yellow]✓ All {len(results)} backed up. "
            f"⚠ {changed_count} device(s) have config changes — review above.[/bold yellow]\n"
        )
        log.warning(f"Stage 3 finished — {changed_count} config change(s) detected")
        return 0
    else:
        console.print(
            f"  [bold red]✗ {failed_count}/{len(results)} device(s) failed. "
            f"See details above.[/bold red]\n"
        )
        log.warning(f"Stage 3 finished — {failed_count} failures")
        return 1


# ===========================================================================
# Entry point
# ===========================================================================

if __name__ == "__main__":
    setup_logger()
    log.info("=" * 60)
    log.info("NAMS Stage 3 — Configuration Backup Starting")
    log.info("=" * 60)

    exit_code = run_stage3()

    log.info(f"NAMS Stage 3 — Finished with exit code {exit_code}")
    sys.exit(exit_code)
