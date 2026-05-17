"""
stage2_runner.py
================
NAMS — Stage 2: Multi-Device Automation Engine
Entry point for the multi-device parallel SSH automation workflow.

What this script does:
-----------------------
1. Initializes logging
2. Loads multi-device inventory from data/devices.json
3. Connects to ALL devices simultaneously (thread pool)
4. Executes configured commands on each device
5. Saves output files to outputs/<device_id>/
6. Prints a rich summary table with pass/fail status
7. Prints troubleshooting guidance for failed devices
8. Saves a machine-readable JSON run summary to outputs/

Run:
    python stage2_runner.py

Filter to specific devices by site/role (shows how targeting works):
    python stage2_runner.py --site HQ
    python stage2_runner.py --role router
    python stage2_runner.py --tags core

Prerequisites:
    source venv/bin/activate
    cp .env.example .env     ← set MOCK_ROUTER=True for offline testing
"""

import argparse
import sys
import time
from pathlib import Path

from core.logger import setup_logger, log
from core.inventory import load_inventory
from core.runner import run_all_devices
from core.reporter import (
    print_summary_table,
    print_failure_details,
    print_saved_files,
    save_run_summary,
)
from core.formatter import console, print_banner, print_section


# ===========================================================================
# CLI argument parsing
# ===========================================================================

def _parse_args() -> argparse.Namespace:
    """
    Parse command-line arguments for filtering and configuration.

    This is how enterprise tools like Ansible work: you pass --limit or
    --tags to target specific devices without editing inventory files.
    """
    parser = argparse.ArgumentParser(
        prog="stage2_runner.py",
        description="NAMS Stage 2 — Multi-Device Network Automation Engine",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  python stage2_runner.py                     # Run all devices\n"
            "  python stage2_runner.py --site HQ           # Only HQ devices\n"
            "  python stage2_runner.py --role router       # Only routers\n"
            "  python stage2_runner.py --tags core         # Only 'core' tagged\n"
            "  python stage2_runner.py --workers 20        # 20 parallel threads\n"
            "  python stage2_runner.py --inventory path/to/custom.json\n"
        ),
    )
    parser.add_argument(
        "--site",
        metavar="SITE",
        help="Filter devices by site name (e.g. HQ, CLOUD)",
    )
    parser.add_argument(
        "--role",
        metavar="ROLE",
        help="Filter devices by role (e.g. router, switch)",
    )
    parser.add_argument(
        "--tags",
        metavar="TAG",
        nargs="+",
        help="Filter devices that have ALL of these tags",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=None,
        help="Override MAX_WORKERS (parallel SSH threads). Default: 10",
    )
    parser.add_argument(
        "--inventory",
        metavar="PATH",
        default=None,
        help="Path to custom devices.json inventory file",
    )
    return parser.parse_args()


# ===========================================================================
# Main workflow
# ===========================================================================

def run_stage2() -> int:
    """
    Execute the full Stage 2 multi-device workflow.

    Returns:
        0 on full success, 1 if any device failed (shell exit code convention).
    """
    args = _parse_args()

    # -----------------------------------------------------------------------
    # Step 1: Print banner
    # -----------------------------------------------------------------------
    print_banner()
    console.print(
        "  [bold cyan]Stage 2[/bold cyan] — "
        "[dim]Multi-Device Parallel Automation Engine[/dim]\n"
    )

    # -----------------------------------------------------------------------
    # Step 2: Load device inventory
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
        log.exception(f"Failed to load inventory: {exc}")
        console.print(f"\n  [bold red]✗ ERROR:[/bold red] Could not parse inventory: {exc}\n")
        return 1

    if not devices:
        console.print("  [yellow]⚠ No devices matched the current filters. Nothing to do.[/yellow]\n")
        return 0

    # Print a compact device listing so the operator can verify the target set
    console.print(f"  [cyan]Devices loaded:[/cyan]  [bold]{len(devices)}[/bold]")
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
    # Step 3: Run commands on all devices in parallel
    # -----------------------------------------------------------------------
    print_section("Executing Commands (Parallel SSH)")
    console.print(
        f"  [dim]Connecting to {len(devices)} device(s) — "
        f"this may take up to {max(d.timeout for d in devices)}s per device...[/dim]\n"
    )

    overall_start = time.monotonic()

    max_workers = args.workers or int(__import__("os").getenv("MAX_WORKERS", "10"))
    results = run_all_devices(devices, max_workers=max_workers)

    total_elapsed = time.monotonic() - overall_start

    # -----------------------------------------------------------------------
    # Step 4: Print results
    # -----------------------------------------------------------------------
    print_summary_table(results, total_elapsed)
    print_failure_details(results)
    print_saved_files(results)

    # -----------------------------------------------------------------------
    # Step 5: Save machine-readable run summary
    # -----------------------------------------------------------------------
    print_section("Saving Run Summary")
    summary_path = save_run_summary(results, total_elapsed)
    console.print(
        f"  [green]✓[/green] JSON summary saved → "
        f"[cyan]{summary_path.name}[/cyan]\n"
    )

    # -----------------------------------------------------------------------
    # Step 6: Final exit code
    # -----------------------------------------------------------------------
    failed_count = sum(1 for r in results if not r.success)
    if failed_count == 0:
        console.print(
            f"  [bold green]✓ All {len(results)} devices completed successfully.[/bold green]\n"
        )
        log.info(f"Stage 2 finished — all {len(results)} devices succeeded")
        return 0
    else:
        console.print(
            f"  [bold yellow]⚠ {failed_count}/{len(results)} device(s) had failures. "
            f"See details above.[/bold yellow]\n"
        )
        log.warning(
            f"Stage 2 finished — {failed_count}/{len(results)} devices failed"
        )
        return 1


# ===========================================================================
# Entry point
# ===========================================================================

if __name__ == "__main__":
    setup_logger()
    log.info("=" * 60)
    log.info("NAMS Stage 2 — Multi-Device Runner Starting")
    log.info("=" * 60)

    exit_code = run_stage2()

    log.info(f"NAMS Stage 2 — Finished with exit code {exit_code}")
    sys.exit(exit_code)
