"""
core/backup_reporter.py
=======================
Reporting engine for Stage 3 configuration backup results.

Responsibility
--------------
Receives a list of BackupResult objects and renders:
  1. A Rich summary table (one row per device)
  2. Per-failure troubleshooting panels
  3. A "config changed" alert panel for changed devices
  4. A machine-readable JSON backup report saved to disk

Why separate from core/reporter.py?
-------------------------------------
Stage 2's reporter is generic for any command execution.
Stage 3's reporter has backup-specific columns (file size, checksum,
changed status) and change-detection alerts that would bloat the
generic reporter with irrelevant conditional logic.

Open/Closed Principle: we EXTEND the reporting system without
modifying what already works.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import List

from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich.rule import Rule
from rich.text import Text
from rich import box

from core.backup import BackupResult
from core.logger import log
from config.settings import BASE_DIR

console = Console()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _status_cell(result: BackupResult) -> Text:
    if result.success and result.changed:
        return Text("✓ CHANGED ⚠", style="bold yellow")
    elif result.success:
        return Text("✓ SUCCESS", style="bold green")
    else:
        labels = {
            "AUTH":    ("✗ AUTH FAIL",  "bold red"),
            "TIMEOUT": ("✗ TIMEOUT",    "bold yellow"),
            "SSH":     ("✗ SSH ERROR",  "bold magenta"),
            "IO":      ("✗ FILE ERROR", "bold red"),
            "FATAL":   ("✗ FATAL",      "bold red"),
            "UNKNOWN": ("✗ UNKNOWN",    "bold red"),
        }
        text, style = labels.get(result.error_type, ("✗ FAILED", "bold red"))
        return Text(text, style=style)


# ---------------------------------------------------------------------------
# Main summary table
# ---------------------------------------------------------------------------

def print_backup_summary(
    results: List[BackupResult],
    total_elapsed: float,
) -> None:
    """
    Render a Rich table with one row per device backup result.
    """
    if not results:
        console.print("[yellow]No backup results to display.[/yellow]")
        return

    console.print()
    console.print(Rule("[bold cyan]Backup Execution Summary[/bold cyan]", style="blue"))
    console.print()

    table = Table(
        title=(
            f"[bold]NAMS Stage 3 — Configuration Backup Report[/bold]  "
            f"[dim]{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}[/dim]"
        ),
        box=box.ROUNDED,
        border_style="blue",
        header_style="bold cyan",
        show_lines=True,
    )

    table.add_column("ID",         style="bold white",  min_width=8)
    table.add_column("Label",      style="cyan",        min_width=22)
    table.add_column("Host",       style="dim",         min_width=20)
    table.add_column("Site",       justify="center",    min_width=8)
    table.add_column("Status",     justify="center",    min_width=14)
    table.add_column("Size (KB)",  justify="right",     min_width=10)
    table.add_column("Checksum",   style="dim",         min_width=18)
    table.add_column("Duration",   justify="right",     min_width=9)

    for r in sorted(results, key=lambda x: (not x.success, x.device_id)):
        size_str  = f"{r.backup_size_kb:.1f}" if r.success else "—"
        chk_str   = r.checksum if r.success else "—"
        dur_color = "green" if r.duration_sec < 5 else "yellow" if r.duration_sec < 15 else "red"

        table.add_row(
            r.device_id,
            r.device_label,
            r.host,
            r.site,
            _status_cell(r),
            size_str,
            chk_str,
            f"[{dur_color}]{r.duration_sec:.2f}s[/{dur_color}]",
        )

    console.print(table)

    # Stats panel
    total     = len(results)
    succeeded = sum(1 for r in results if r.success)
    failed    = total - succeeded
    changed   = sum(1 for r in results if r.success and r.changed)
    total_kb  = sum(r.backup_size_kb for r in results if r.success)

    console.print(Panel(
        f"[bold green]✓ Succeeded:[/bold green] {succeeded}/{total}   "
        f"[bold red]✗ Failed:[/bold red] {failed}/{total}   "
        f"[bold yellow]⚠ Config Changed:[/bold yellow] {changed}   "
        f"[cyan]Total Saved:[/cyan] {total_kb:.1f} KB   "
        f"[dim]Wall-clock: {total_elapsed:.2f}s[/dim]",
        border_style="blue",
        padding=(0, 2),
    ))
    console.print()


# ---------------------------------------------------------------------------
# Change detection alert panel
# ---------------------------------------------------------------------------

def print_change_alerts(results: List[BackupResult]) -> None:
    """
    Highlight devices where the configuration has changed since last backup.

    In production NetOps, config changes outside approved change windows
    are a CRITICAL alert — they may indicate unauthorized access, a
    misconfiguration push, or a device recovering from a failure with
    a different startup config.
    """
    changed = [r for r in results if r.success and r.changed]
    if not changed:
        return

    console.print(Rule("[bold yellow]⚠ Configuration Change Alerts[/bold yellow]", style="yellow"))
    console.print()

    for r in changed:
        console.print(Panel(
            f"[bold]Device:[/bold]  {r.device_id} — {r.device_label}\n"
            f"[bold]Host:[/bold]    {r.host}\n"
            f"[bold]Backup:[/bold]  {r.backup_path}\n\n"
            f"[yellow]The running-config on this device has CHANGED since the last "
            f"backup.\nVerify this change was authorized (check change tickets).\n"
            f"Compare backups: diff <old_backup> <new_backup>[/yellow]",
            title=f"[bold yellow]⚠ Config Changed — {r.device_id}[/bold yellow]",
            border_style="yellow",
            padding=(0, 2),
        ))
        console.print()


# ---------------------------------------------------------------------------
# Failure details panel
# ---------------------------------------------------------------------------

def print_backup_failure_details(results: List[BackupResult]) -> None:
    """
    Print per-failure troubleshooting advice for each failed device.
    """
    failures = [r for r in results if not r.success]
    if not failures:
        return

    remediation = {
        "AUTH": (
            "Authentication failed — wrong credentials in devices.json.\n"
            "  IOS: `show running-config | include username`\n"
            "  Fix: Update username/password in data/devices.json"
        ),
        "TIMEOUT": (
            "Device unreachable on port 22. Check:\n"
            "  1. Is the device online? → ping <host>\n"
            "  2. Is SSH enabled? → `ip ssh version 2`\n"
            "  3. VTY lines: `line vty 0 4 / transport input ssh`\n"
            "  4. Increase SSH_TIMEOUT in .env"
        ),
        "SSH": (
            "SSH protocol error. Likely fixes:\n"
            "  1. `crypto key generate rsa modulus 2048`\n"
            "  2. `ip ssh version 2`"
        ),
        "IO": (
            "File system error writing backup to disk. Check:\n"
            "  1. Disk space: `df -h`\n"
            "  2. Write permissions on the backups/ directory"
        ),
        "UNKNOWN": "Unexpected error. See logs/nams.log for full traceback.",
    }

    console.print(Rule("[bold red]Failed Backup Details[/bold red]", style="red"))
    console.print()

    for r in failures:
        advice = remediation.get(r.error_type, remediation["UNKNOWN"])
        console.print(Panel(
            f"[bold]Device:[/bold] {r.device_id} — {r.device_label}\n"
            f"[bold]Host:[/bold]   {r.host}\n"
            f"[bold]Error:[/bold]  [red]{r.error[:120]}[/red]\n\n"
            f"[yellow]Remediation:[/yellow]\n  {advice}",
            title=f"[bold red]✗ Backup FAILED — {r.device_id} ({r.error_type})[/bold red]",
            border_style="red",
            padding=(0, 2),
        ))
        console.print()


# ---------------------------------------------------------------------------
# Print saved backup file paths
# ---------------------------------------------------------------------------

def print_backup_files(results: List[BackupResult]) -> None:
    """List all saved backup files for quick access."""
    saved = [r for r in results if r.success and r.backup_path]
    if not saved:
        return

    console.print(Rule("[bold cyan]Saved Backup Files[/bold cyan]", style="blue"))
    console.print()

    for r in sorted(saved, key=lambda x: x.device_id):
        try:
            rel = Path(r.backup_path).relative_to(BASE_DIR)
        except ValueError:
            rel = Path(r.backup_path)

        changed_flag = "  [yellow][CHANGED][/yellow]" if r.changed else ""
        console.print(
            f"  [dim]→[/dim] [cyan]{rel}[/cyan]  "
            f"[dim]{r.backup_size_kb:.1f} KB[/dim]"
            f"{changed_flag}"
        )

    console.print()


# ---------------------------------------------------------------------------
# Save machine-readable backup report
# ---------------------------------------------------------------------------

def save_backup_report(
    results: List[BackupResult],
    total_elapsed: float,
) -> Path:
    """
    Persist a JSON backup report to backups/<timestamp>_backup_report.json.

    This report can be:
      - Ingested by Splunk/Elastic for backup compliance dashboards
      - Attached to change management tickets automatically
      - Parsed by a future Stage 5 API to expose backup status via REST
    """
    backups_dir = BASE_DIR / "backups"
    backups_dir.mkdir(exist_ok=True)

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    report_path = backups_dir / f"{timestamp}_backup_report.json"

    report = {
        "run_timestamp":  datetime.now().isoformat(),
        "total_devices":  len(results),
        "succeeded":      sum(1 for r in results if r.success),
        "failed":         sum(1 for r in results if not r.success),
        "config_changed": sum(1 for r in results if r.success and r.changed),
        "total_size_kb":  round(sum(r.backup_size_kb for r in results if r.success), 2),
        "wall_clock_sec": round(total_elapsed, 3),
        "devices": [
            {
                "id":             r.device_id,
                "label":          r.device_label,
                "host":           r.host,
                "site":           r.site,
                "role":           r.role,
                "success":        r.success,
                "backup_path":    r.backup_path,
                "backup_size_kb": r.backup_size_kb,
                "checksum":       r.checksum,
                "config_changed": r.changed,
                "error_type":     r.error_type,
                "error":          r.error,
                "duration_sec":   round(r.duration_sec, 3),
            }
            for r in results
        ],
    }

    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    log.info(f"Backup report saved → {report_path.relative_to(BASE_DIR)}")
    return report_path
