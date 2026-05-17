"""
stage4_vlan.py — NAMS Stage 4: Automated VLAN Configuration System

Run (dry-run first — always):
    python stage4_vlan.py --dry-run

Run (apply to all switches in vlan_config.json):
    python stage4_vlan.py

Run (apply and save config to NVRAM):
    python stage4_vlan.py --save

Run (filter by site):
    python stage4_vlan.py --site HQ --dry-run

CRITICAL SAFETY NOTE:
  Always run --dry-run first to inspect the exact IOS commands
  that will be sent before applying them to live devices.
  Config mistakes on a switch can disconnect users immediately.
"""

import argparse
import os
import sys
import time
from pathlib import Path

from core.logger import setup_logger, log
from core.inventory import load_inventory
from core.vlan_manager import load_vlan_config, configure_vlans_on_all_switches
from core.vlan_reporter import (
    print_vlan_summary,
    print_vlan_verification,
    print_dry_run_commands,
    print_vlan_failures,
    save_vlan_report,
)
from core.formatter import console, print_banner, print_section


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="stage4_vlan.py",
        description="NAMS Stage 4 — Automated VLAN Configuration System",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  python stage4_vlan.py --dry-run         # Preview commands, no changes\n"
            "  python stage4_vlan.py                   # Apply VLAN config\n"
            "  python stage4_vlan.py --save            # Apply + write memory\n"
            "  python stage4_vlan.py --site HQ         # Only HQ switches\n"
            "  python stage4_vlan.py --role switch     # Only switches\n"
        ),
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Print commands that WOULD be sent without applying them (SAFE)"
    )
    parser.add_argument(
        "--save", action="store_true",
        help="Run `write memory` after applying config (persist to NVRAM)"
    )
    parser.add_argument("--site",      metavar="SITE", help="Filter by site")
    parser.add_argument("--role",      metavar="ROLE", help="Filter by role")
    parser.add_argument("--tags",      metavar="TAG",  nargs="+")
    parser.add_argument("--workers",   type=int,       default=None)
    parser.add_argument("--inventory", metavar="PATH", default=None)
    parser.add_argument(
        "--vlan-config", metavar="PATH", default=None,
        help="Path to custom vlan_config.json"
    )
    return parser.parse_args()


def run_stage4() -> int:
    args = _parse_args()

    print_banner()
    console.print(
        "  [bold cyan]Stage 4[/bold cyan] — "
        "[dim]Automated VLAN Configuration System[/dim]\n"
    )

    if args.dry_run:
        console.print(
            "  [bold cyan]◎ DRY RUN MODE[/bold cyan] — "
            "[dim]commands will be previewed but NOT applied[/dim]\n"
        )

    # Step 1: Load VLAN config
    print_section("Loading VLAN Configuration")
    vlan_cfg_path = Path(args.vlan_config) if args.vlan_config else None
    try:
        vlan_config = load_vlan_config(vlan_cfg_path)
    except (FileNotFoundError, ValueError) as exc:
        console.print(f"\n  [bold red]✗ ERROR:[/bold red] {exc}\n")
        return 1

    # Display VLAN table
    from rich.table import Table
    from rich import box
    vt = Table(box=box.SIMPLE, header_style="bold cyan", show_edge=False)
    vt.add_column("VLAN ID",    justify="right")
    vt.add_column("Name",       style="cyan")
    vt.add_column("Description",style="dim")
    for v in vlan_config.vlans:
        vt.add_row(str(v.id), v.name, v.description)
    console.print(vt)
    console.print(
        f"  [dim]{len(vlan_config.switches)} switch(es) defined in vlan_config.json[/dim]\n"
    )

    # Step 2: Load device inventory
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

    if not devices:
        console.print("  [yellow]⚠ No devices matched filters.[/yellow]\n")
        return 0

    console.print(f"  [cyan]Devices loaded:[/cyan] [bold]{len(devices)}[/bold]")
    for d in devices:
        in_cfg = "✓" if d.id in vlan_config.switches else "—"
        console.print(
            f"    [{('cyan' if d.id in vlan_config.switches else 'dim')}]"
            f"{in_cfg}[/] [bold]{d.id}[/bold]  [dim]{d.host}[/dim]  {d.site}/{d.role}"
        )
    console.print()

    # Step 3: Apply VLAN config
    print_section("Configuring VLANs")
    max_workers = args.workers or int(os.getenv("MAX_WORKERS", "10"))
    overall_start = time.monotonic()

    results = configure_vlans_on_all_switches(
        devices=devices,
        vlan_config=vlan_config,
        dry_run=args.dry_run,
        save_config=args.save,
        max_workers=max_workers,
    )
    elapsed = time.monotonic() - overall_start

    # Step 4: Report
    print_dry_run_commands(results, vlan_config)
    print_vlan_summary(results, elapsed)
    print_vlan_verification(results)
    print_vlan_failures(results)

    # Step 5: Save JSON report
    print_section("Saving VLAN Report")
    report_path = save_vlan_report(results, elapsed)
    console.print(
        f"  [green]✓[/green] JSON report → [cyan]{report_path.name}[/cyan]\n"
    )

    # Exit code
    failed = sum(1 for r in results if not r.success)
    if failed == 0:
        label = "Dry-run preview" if args.dry_run else "VLAN configuration"
        console.print(
            f"  [bold green]✓ {label} complete — "
            f"{len(results)} switch(es) processed.[/bold green]\n"
        )
        log.info(f"Stage 4 finished — {len(results)}/{len(results)} succeeded")
        return 0
    else:
        console.print(
            f"  [bold red]✗ {failed}/{len(results)} switch(es) failed.[/bold red]\n"
        )
        log.warning(f"Stage 4 finished — {failed} failures")
        return 1


if __name__ == "__main__":
    setup_logger()
    log.info("=" * 60)
    log.info("NAMS Stage 4 — VLAN Configuration Starting")
    log.info("=" * 60)
    sys.exit(run_stage4())
