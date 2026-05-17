"""
core/vlan_reporter.py — Rich reporting for Stage 4 VLAN results.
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

from core.vlan_manager import VlanResult
from core.logger import log
from config.settings import BASE_DIR

console = Console()


def _status_cell(r: VlanResult) -> Text:
    if r.dry_run and r.success:
        return Text("◎ DRY RUN", style="bold cyan")
    if r.success:
        missing = set(r.vlans_targeted) - set(r.vlans_verified)
        if missing:
            return Text("⚠ PARTIAL", style="bold yellow")
        return Text("✓ SUCCESS", style="bold green")
    labels = {
        "AUTH":     ("✗ AUTH FAIL",  "bold red"),
        "TIMEOUT":  ("✗ TIMEOUT",    "bold yellow"),
        "SSH":      ("✗ SSH ERROR",  "bold magenta"),
        "VALIDATE": ("✗ INVALID CFG","bold red"),
        "UNKNOWN":  ("✗ UNKNOWN",    "bold red"),
        "FATAL":    ("✗ FATAL",      "bold red"),
    }
    txt, style = labels.get(r.error_type, ("✗ FAILED", "bold red"))
    return Text(txt, style=style)


def print_vlan_summary(results: List[VlanResult], elapsed: float) -> None:
    if not results:
        console.print("[yellow]No results.[/yellow]")
        return

    console.print()
    console.print(Rule("[bold cyan]VLAN Configuration Summary[/bold cyan]", style="blue"))
    console.print()

    table = Table(
        title=(
            f"[bold]NAMS Stage 4 — VLAN Configuration Report[/bold]  "
            f"[dim]{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}[/dim]"
        ),
        box=box.ROUNDED, border_style="blue", header_style="bold cyan", show_lines=True,
    )
    table.add_column("Device",   style="bold white", min_width=8)
    table.add_column("Host",     style="dim",        min_width=16)
    table.add_column("Site",     justify="center",   min_width=8)
    table.add_column("Status",   justify="center",   min_width=14)
    table.add_column("VLANs ✓", justify="center",   min_width=10)
    table.add_column("Ports",    justify="center",   min_width=8)
    table.add_column("Cmds",     justify="center",   min_width=6)
    table.add_column("Duration", justify="right",    min_width=9)

    for r in sorted(results, key=lambda x: (not x.success, x.device_id)):
        verified_str = (
            f"{len(r.vlans_verified)}/{len(r.vlans_targeted)}"
            if r.vlans_targeted else "—"
        )
        dc = "green" if r.duration_sec < 10 else "yellow"
        table.add_row(
            r.device_id, r.host, r.site,
            _status_cell(r),
            verified_str,
            str(len(r.ports_configured)),
            str(r.commands_generated),
            f"[{dc}]{r.duration_sec:.2f}s[/{dc}]",
        )

    console.print(table)

    total     = len(results)
    succeeded = sum(1 for r in results if r.success)
    failed    = total - succeeded
    total_cmds = sum(r.commands_generated for r in results)
    dry_flag  = "  [cyan][DRY RUN — no changes applied][/cyan]" if any(r.dry_run for r in results) else ""
    console.print(Panel(
        f"[bold green]✓ Succeeded:[/bold green] {succeeded}/{total}   "
        f"[bold red]✗ Failed:[/bold red] {failed}/{total}   "
        f"[cyan]Commands generated:[/cyan] {total_cmds}   "
        f"[dim]Wall-clock: {elapsed:.2f}s[/dim]"
        f"{dry_flag}",
        border_style="blue", padding=(0, 2),
    ))
    console.print()


def print_vlan_verification(results: List[VlanResult]) -> None:
    """Show a breakdown of which VLANs were confirmed on each switch."""
    verified_results = [r for r in results if r.success and not r.dry_run and r.vlans_targeted]
    if not verified_results:
        return

    console.print(Rule("[bold cyan]VLAN Verification Detail[/bold cyan]", style="blue"))
    console.print()

    for r in verified_results:
        missing = set(r.vlans_targeted) - set(r.vlans_verified)
        verified_list = ", ".join(str(v) for v in sorted(r.vlans_verified)) or "none"
        missing_list  = ", ".join(str(v) for v in sorted(missing)) or "none"

        color = "green" if not missing else "yellow"
        console.print(Panel(
            f"[bold]Device:[/bold]   {r.device_id} ({r.host})\n"
            f"[bold]Targeted:[/bold] {', '.join(str(v) for v in sorted(r.vlans_targeted))}\n"
            f"[{color}]Verified:[/{color}] {verified_list}\n"
            + (f"[yellow]Missing:[/yellow]  {missing_list}\n" if missing else ""),
            title=f"[bold cyan]VLAN Verification — {r.device_id}[/bold cyan]",
            border_style=color, padding=(0, 2),
        ))
        console.print()


def print_dry_run_commands(results: List[VlanResult], vlan_config) -> None:
    """In dry-run mode, show the exact IOS commands that WOULD be sent."""
    from core.vlan_manager import build_vlan_commands, build_port_commands

    dry_results = [r for r in results if r.dry_run and r.success]
    if not dry_results:
        return

    console.print(Rule("[bold cyan]Dry-Run Command Preview[/bold cyan]", style="cyan"))
    console.print()

    for r in dry_results:
        switch_cfg = vlan_config.switches.get(r.device_id)
        if not switch_cfg:
            continue
        vlan_cmds = build_vlan_commands(vlan_config.vlans)
        port_cmds = build_port_commands(switch_cfg.ports)

        console.print(Panel(
            "[bold]VLAN creation commands:[/bold]\n"
            + "\n".join(f"  [cyan]{c}[/cyan]" for c in vlan_cmds)
            + "\n\n[bold]Port assignment commands:[/bold]\n"
            + "\n".join(f"  [cyan]{c}[/cyan]" for c in port_cmds),
            title=f"[bold cyan]◎ DRY RUN — {r.device_id} ({r.host})[/bold cyan]",
            border_style="cyan", padding=(0, 2),
        ))
        console.print()


def print_vlan_failures(results: List[VlanResult]) -> None:
    """Print per-failure troubleshooting panels."""
    failures = [r for r in results if not r.success]
    if not failures:
        return

    remediation = {
        "AUTH":     "Wrong credentials in devices.json for this switch.",
        "TIMEOUT":  "Switch unreachable. Check IP, SSH config, and firewall.",
        "SSH":      "SSH not configured. Run: `crypto key generate rsa` + `ip ssh version 2`",
        "VALIDATE": "Fix the error in data/vlan_config.json and re-run.",
        "UNKNOWN":  "See logs/nams.log for full traceback.",
    }

    console.print(Rule("[bold red]Failed Device Details[/bold red]", style="red"))
    console.print()
    for r in failures:
        console.print(Panel(
            f"[bold]Device:[/bold] {r.device_id} ({r.host})\n"
            f"[bold]Error:[/bold]  [red]{r.error[:120]}[/red]\n\n"
            f"[yellow]Remediation:[/yellow]  {remediation.get(r.error_type, remediation['UNKNOWN'])}",
            title=f"[bold red]✗ {r.device_id} ({r.error_type})[/bold red]",
            border_style="red", padding=(0, 2),
        ))
        console.print()


def save_vlan_report(results: List[VlanResult], elapsed: float) -> Path:
    """Persist a machine-readable JSON report to outputs/."""
    outputs_dir = BASE_DIR / "outputs"
    outputs_dir.mkdir(exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = outputs_dir / f"{ts}_vlan_report.json"

    report = {
        "run_timestamp": datetime.now().isoformat(),
        "total_devices": len(results),
        "succeeded":     sum(1 for r in results if r.success),
        "failed":        sum(1 for r in results if not r.success),
        "wall_clock_sec": round(elapsed, 3),
        "devices": [
            {
                "id":              r.device_id,
                "label":           r.device_label,
                "host":            r.host,
                "site":            r.site,
                "success":         r.success,
                "dry_run":         r.dry_run,
                "vlans_targeted":  r.vlans_targeted,
                "vlans_verified":  r.vlans_verified,
                "ports_configured": r.ports_configured,
                "commands_generated": r.commands_generated,
                "error_type":      r.error_type,
                "error":           r.error,
                "duration_sec":    round(r.duration_sec, 3),
            }
            for r in results
        ],
    }

    with open(path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    log.info(f"VLAN report saved → {path.relative_to(BASE_DIR)}")
    return path
