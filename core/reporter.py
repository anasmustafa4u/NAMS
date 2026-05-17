"""
core/reporter.py
================
Summary reporting engine for Stage 2 multi-device execution results.

Architectural Responsibility
------------------------------
This module answers: "Given a list of DeviceResult objects, render a
beautiful, informative summary that an engineer can read at a glance."

Why a dedicated reporter module?
----------------------------------
The runner.py module produces data (DeviceResult list).
The reporter.py module DISPLAYS data.
These are fundamentally different concerns.

This separation means in Stage 5, we can:
  - Keep the same runner.py
  - Swap this terminal reporter for a JSON reporter (for API responses)
  - Or add an HTML reporter (for email alerts)
  - Or a CSV reporter (for import into Excel/Splunk)
  ...without touching ANY execution logic.

This is the Open/Closed Principle: open for extension, closed for modification.

Enterprise context:
  Network automation tools like Ansible generate reports in multiple formats:
  terminal output, JSON (for APIs), HTML (for email), and JUnit XML (for CI/CD).
  This module's design mirrors that philosophy.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import List

from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich.rule import Rule
from rich.text import Text
from rich import box

from core.runner import DeviceResult
from core.logger import log
from config.settings import BASE_DIR

console = Console()


# ---------------------------------------------------------------------------
# Color / Style helpers
# ---------------------------------------------------------------------------

def _status_cell(success: bool, error_type: str = "") -> Text:
    """Return a colored status Rich Text object."""
    if success:
        t = Text("✓ SUCCESS", style="bold green")
    else:
        labels = {
            "AUTH":    ("✗ AUTH FAIL",  "bold red"),
            "TIMEOUT": ("✗ TIMEOUT",    "bold yellow"),
            "SSH":     ("✗ SSH ERROR",  "bold magenta"),
            "FATAL":   ("✗ FATAL",      "bold red on white"),
            "UNKNOWN": ("✗ UNKNOWN",    "bold red"),
        }
        text, style = labels.get(error_type, ("✗ FAILED", "bold red"))
        t = Text(text, style=style)
    return t


def _duration_cell(seconds: float) -> str:
    """Format duration with color hint via markup."""
    if seconds < 5:
        return f"[green]{seconds:.2f}s[/green]"
    elif seconds < 15:
        return f"[yellow]{seconds:.2f}s[/yellow]"
    else:
        return f"[red]{seconds:.2f}s[/red]"


# ---------------------------------------------------------------------------
# Main Summary Table
# ---------------------------------------------------------------------------

def print_summary_table(results: List[DeviceResult], total_elapsed: float) -> None:
    """
    Render a Rich summary table with one row per device.

    Columns:
      ID | Label | Host | Site | Role | Status | Commands | Duration | Error

    Args:
        results       : List of DeviceResult from run_all_devices()
        total_elapsed : Wall-clock seconds for the entire run
    """
    if not results:
        console.print("[yellow]No results to display.[/yellow]")
        return

    console.print()
    console.print(Rule("[bold cyan]Execution Summary[/bold cyan]", style="blue"))
    console.print()

    table = Table(
        title=f"[bold]NAMS Stage 2 — Multi-Device Report[/bold]  "
              f"[dim]{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}[/dim]",
        box=box.ROUNDED,
        border_style="blue",
        header_style="bold cyan",
        show_lines=True,
    )

    # --- Define columns ---
    table.add_column("ID",       style="bold white",  min_width=8)
    table.add_column("Label",    style="cyan",         min_width=22)
    table.add_column("Host",     style="dim",          min_width=20)
    table.add_column("Site",     justify="center",     min_width=8)
    table.add_column("Role",     justify="center",     min_width=8)
    table.add_column("Status",   justify="center",     min_width=14)
    table.add_column("Cmds",     justify="center",     min_width=6)
    table.add_column("Duration", justify="right",      min_width=10)
    table.add_column("Error",    style="dim red",      min_width=20)

    # --- Populate rows ---
    for r in sorted(results, key=lambda x: (not x.success, x.device_id)):
        table.add_row(
            r.device_id,
            r.device_label,
            r.host,
            r.site,
            r.role,
            _status_cell(r.success, r.error_type),
            f"{r.commands_run}",
            _duration_cell(r.duration_sec),
            r.error[:50] + "…" if len(r.error) > 50 else r.error,
        )

    console.print(table)

    # --- Aggregate stats panel ---
    total     = len(results)
    succeeded = sum(1 for r in results if r.success)
    failed    = total - succeeded
    total_cmds = sum(r.commands_run for r in results)

    stats = (
        f"[bold green]✓ Succeeded:[/bold green] {succeeded}/{total}   "
        f"[bold red]✗ Failed:[/bold red] {failed}/{total}   "
        f"[cyan]Commands saved:[/cyan] {total_cmds}   "
        f"[dim]Wall-clock time: {total_elapsed:.2f}s[/dim]"
    )
    console.print(Panel(stats, border_style="blue", padding=(0, 2)))
    console.print()


# ---------------------------------------------------------------------------
# Failed devices detail panel
# ---------------------------------------------------------------------------

def print_failure_details(results: List[DeviceResult]) -> None:
    """
    For every failed device, print an actionable troubleshooting panel.
    Only called when there are failures.
    """
    failures = [r for r in results if not r.success]
    if not failures:
        return

    console.print(Rule("[bold red]Failed Device Details[/bold red]", style="red"))
    console.print()

    remediation = {
        "AUTH": (
            "Authentication failed — wrong username, password, or secret.\n"
            "  Fix: Check credentials in data/devices.json for this device.\n"
            "  IOS command: `show running-config | include username`"
        ),
        "TIMEOUT": (
            "Connection timed out — device unreachable on port 22.\n"
            "  Fix: Verify device IP, ensure SSH is enabled.\n"
            "  IOS command: `ip ssh version 2` + `line vty 0 4 / transport input ssh`\n"
            "  Try: `ping <host>` from your terminal first."
        ),
        "SSH": (
            "SSH protocol error — SSH may not be configured on the device.\n"
            "  Fix: `crypto key generate rsa modulus 1024` then `ip ssh version 2`"
        ),
        "UNKNOWN": (
            "Unexpected error. Check logs/nams.log for full traceback."
        ),
    }

    for r in failures:
        advice = remediation.get(r.error_type, remediation["UNKNOWN"])
        console.print(Panel(
            f"[bold]Device:[/bold] {r.device_id} — {r.device_label}\n"
            f"[bold]Host:[/bold]   {r.host}\n"
            f"[bold]Error:[/bold]  [red]{r.error[:120]}[/red]\n\n"
            f"[yellow]Remediation:[/yellow]\n  {advice}",
            title=f"[bold red]✗ {r.device_id} ({r.error_type})[/bold red]",
            border_style="red",
            padding=(0, 2),
        ))
        console.print()


# ---------------------------------------------------------------------------
# Saved files listing
# ---------------------------------------------------------------------------

def print_saved_files(results: List[DeviceResult]) -> None:
    """
    Print a compact listing of all files saved during the run.
    Makes it easy to find outputs for further inspection.
    """
    all_files = [
        path
        for r in results
        for path in r.commands_saved
    ]

    if not all_files:
        return

    console.print(Rule("[bold cyan]Saved Output Files[/bold cyan]", style="blue"))
    console.print()

    for filepath in sorted(all_files):
        # Show path relative to project root for brevity
        try:
            rel = Path(filepath).relative_to(BASE_DIR)
        except ValueError:
            rel = Path(filepath)
        console.print(f"  [dim]→[/dim] [cyan]{rel}[/cyan]")

    console.print()


# ---------------------------------------------------------------------------
# Write machine-readable summary to disk
# ---------------------------------------------------------------------------

def save_run_summary(results: List[DeviceResult], total_elapsed: float) -> Path:
    """
    Write a machine-readable plain-text summary of the run to outputs/run_summary.txt.
    This can be imported into monitoring tools, attached to tickets, or archived.

    Returns the path to the saved summary file.
    """
    import json

    outputs_dir = BASE_DIR / "outputs"
    outputs_dir.mkdir(exist_ok=True)

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    summary_path = outputs_dir / f"{timestamp}_run_summary.json"

    summary = {
        "run_timestamp":   datetime.now().isoformat(),
        "total_devices":   len(results),
        "succeeded":       sum(1 for r in results if r.success),
        "failed":          sum(1 for r in results if not r.success),
        "total_commands":  sum(r.commands_run for r in results),
        "wall_clock_sec":  round(total_elapsed, 3),
        "devices": [
            {
                "id":           r.device_id,
                "label":        r.device_label,
                "host":         r.host,
                "site":         r.site,
                "role":         r.role,
                "success":      r.success,
                "error_type":   r.error_type,
                "error":        r.error,
                "commands_run": r.commands_run,
                "duration_sec": round(r.duration_sec, 3),
                "saved_files":  r.commands_saved,
            }
            for r in results
        ],
    }

    with open(summary_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)

    log.info(f"Run summary saved → {summary_path.relative_to(BASE_DIR)}")
    return summary_path
