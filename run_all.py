#!/usr/bin/env python3
"""
run_all.py
==========
NAMS — Master Orchestrator Script.

This script runs all NAMS automation stages sequentially with clear,
formatted, and structured logging, letting you verify the entire project
with a single command!

Usage:
    python run_all.py
"""

import sys
import subprocess
import time
from rich.console import Console
from rich.panel import Panel
from rich.rule import Rule

console = Console()

def run_stage(script_name: str, args: list = None, description: str = "") -> bool:
    """Run a stage script using subprocess and stream output nicely."""
    console.print()
    console.print(Rule(style="bold cyan"))
    console.print(Panel(
        f"[bold white]{script_name}[/bold white]\n[dim]{description}[/dim]",
        title=f"🚀 Running Stage",
        title_align="left",
        border_style="cyan"
    ))
    console.print()

    cmd = [sys.executable, script_name]
    if args:
        cmd.extend(args)

    start_time = time.monotonic()
    
    # We run the command and stream the output directly to the terminal
    result = subprocess.run(cmd)
    
    elapsed = time.monotonic() - start_time
    
    if result.returncode == 0:
        console.print()
        console.print(f"[bold green]✓ {script_name} completed successfully in {elapsed:.2f}s.[/bold green]")
        return True
    else:
        console.print()
        console.print(f"[bold red]✗ {script_name} failed with exit code {result.returncode} after {elapsed:.2f}s.[/bold red]")
        return False

def main():
    console.print(Panel(
        "[bold white]NAMS Master Pipeline Orchestrator[/bold white]\n"
        "[dim]Running all automation stages sequentially[/dim]",
        title="🌐 NAMS Pipeline",
        title_align="center",
        border_style="bold green"
    ))

    stages = [
        ("main.py", [], "Stage 1: Single-Device SSH Connectivity & Parsed Table Summary"),
        ("stage2_runner.py", [], "Stage 2: Multi-Device Parallel Connection Engine"),
        ("stage3_backup.py", [], "Stage 3: Multi-Device Configuration Backups with SHA Change Detection"),
        ("stage4_vlan.py", ["--dry-run"], "Stage 4: Automated VLAN Provisioning (Safe Dry-Run Mode)"),
        ("stage5_monitor.py", [], "Stage 5: Parallel Network Telemetry and Resource Health Monitoring")
    ]

    success_count = 0
    total_start = time.monotonic()

    for script, args, desc in stages:
        if run_stage(script, args, desc):
            success_count += 1
        else:
            console.print(Panel(
                f"[bold red]Pipeline interrupted due to failure in {script}.[/bold red]\n"
                "[yellow]Fix the error reported above and re-run the pipeline.[/yellow]",
                title="⚠️ Pipeline Failed",
                border_style="red"
            ))
            sys.exit(1)

    total_elapsed = time.monotonic() - total_start
    console.print()
    console.print(Rule(style="bold green"))
    console.print(Panel(
        f"[bold green]✓ All {success_count}/{len(stages)} stages executed successfully![/bold green]\n"
        f"[dim]Total pipeline execution time: {total_elapsed:.2f}s[/dim]",
        title="🎉 Pipeline Success",
        border_style="green"
    ))

if __name__ == "__main__":
    main()
