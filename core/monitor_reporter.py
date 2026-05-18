"""
core/monitor_reporter.py
========================
Rich reporting for Stage 5 Network Monitoring.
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

from core.monitor import MonitorResult, Alert
from core.logger import log
from config.settings import BASE_DIR

console = Console()


def _format_metric(val: float, threshold: float) -> Text:
    if val < 0:
        return Text("—", style="dim")
    text = f"{val:.1f}%"
    if val >= threshold:
        return Text(text, style="bold red")
    return Text(text, style="green")


def _format_alerts(alerts: List[Alert]) -> Text:
    if not alerts:
        return Text("None", style="dim green")
    
    crit = sum(1 for a in alerts if a.severity == "CRITICAL")
    warn = sum(1 for a in alerts if a.severity == "WARNING")
    
    parts = []
    if crit:
        parts.append(f"[bold red]{crit} CRIT[/bold red]")
    if warn:
        parts.append(f"[bold yellow]{warn} WARN[/bold yellow]")
        
    return Text.from_markup(" | ".join(parts))


def print_monitor_summary(results: List[MonitorResult], cpu_thresh: float, mem_thresh: float, elapsed: float) -> None:
    if not results:
        console.print("[yellow]No monitoring results.[/yellow]")
        return

    console.print()
    console.print(Rule("[bold cyan]Device Health & Reachability Summary[/bold cyan]", style="blue"))
    console.print()

    table = Table(
        title=(
            f"[bold]NAMS Stage 5 — Network Monitoring Report[/bold]  "
            f"[dim]{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}[/dim]"
        ),
        box=box.ROUNDED, border_style="blue", header_style="bold cyan", show_lines=True,
    )
    
    table.add_column("Device",      style="bold white", min_width=8)
    table.add_column("Host",        style="dim",        min_width=16)
    table.add_column("Ping",        justify="center",   min_width=6)
    table.add_column("SSH",         justify="center",   min_width=6)
    table.add_column("Uptime",      style="cyan",       min_width=15)
    table.add_column("CPU (5m)",    justify="right",    min_width=10)
    table.add_column("Memory",      justify="right",    min_width=10)
    table.add_column("Alerts",      justify="center",   min_width=12)

    for r in sorted(results, key=lambda x: (x.is_healthy, x.device_id)):
        ping_txt = Text("UP", style="bold green") if r.reachable else Text("DOWN", style="bold red")
        ssh_txt = Text("OK", style="bold green") if r.ssh_success else Text("FAIL", style="bold red")
        if not r.reachable:
            ssh_txt = Text("—", style="dim")
            
        table.add_row(
            r.device_id,
            r.host,
            ping_txt,
            ssh_txt,
            r.uptime_str,
            _format_metric(r.cpu_percent, cpu_thresh),
            _format_metric(r.mem_percent, mem_thresh),
            _format_alerts(r.alerts)
        )

    console.print(table)

    total = len(results)
    healthy = sum(1 for r in results if r.is_healthy)
    degraded = total - healthy
    
    console.print(Panel(
        f"[bold green]✓ Healthy:[/bold green] {healthy}/{total}   "
        f"[bold red]⚠ Degraded/Failed:[/bold red] {degraded}/{total}   "
        f"[dim]Wall-clock: {elapsed:.2f}s[/dim]",
        border_style="blue", padding=(0, 2),
    ))
    console.print()


def print_active_alerts(results: List[MonitorResult]) -> None:
    """Print detailed panels for devices with active alerts."""
    degraded = [r for r in results if not r.is_healthy]
    if not degraded:
        return

    console.print(Rule("[bold yellow]⚠ Active Monitoring Alerts[/bold yellow]", style="yellow"))
    console.print()

    for r in degraded:
        alert_lines = [f"  [red]•[/red] {a.severity}: {a.message}" for a in r.alerts]
        if r.error:
            alert_lines.append(f"  [red]•[/red] ERROR ({r.error_type}): {r.error}")
            
        color = "red" if any(a.severity == "CRITICAL" for a in r.alerts) or r.error else "yellow"
        
        console.print(Panel(
            f"[bold]Device:[/bold] {r.device_id} ({r.host}) — {r.device_label}\n"
            f"[bold]Site:[/bold]   {r.site} / {r.role}\n\n"
            + "\n".join(alert_lines),
            title=f"[bold {color}]⚠ Action Required — {r.device_id}[/bold {color}]",
            border_style=color, padding=(0, 2),
        ))
        console.print()


def save_monitoring_report(results: List[MonitorResult], elapsed: float) -> Path:
    """Persist a machine-readable JSON report to monitoring_reports/."""
    reports_dir = BASE_DIR / "monitoring_reports"
    reports_dir.mkdir(exist_ok=True)
    
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = reports_dir / f"{ts}_monitoring_report.json"

    report = {
        "run_timestamp": datetime.now().isoformat(),
        "total_devices": len(results),
        "healthy":       sum(1 for r in results if r.is_healthy),
        "degraded":      sum(1 for r in results if not r.is_healthy),
        "wall_clock_sec": round(elapsed, 3),
        "devices": [
            {
                "id":           r.device_id,
                "label":        r.device_label,
                "host":         r.host,
                "site":         r.site,
                "role":         r.role,
                "is_healthy":   r.is_healthy,
                "reachable":    r.reachable,
                "ssh_success":  r.ssh_success,
                "uptime":       r.uptime_str,
                "cpu_percent":  round(r.cpu_percent, 2),
                "mem_percent":  round(r.mem_percent, 2),
                "retries_used": r.retries_used,
                "alerts":       [{"severity": a.severity, "message": a.message} for a in r.alerts],
                "error_type":   r.error_type,
                "error":        r.error,
                "duration_sec": round(r.duration_sec, 3),
            }
            for r in results
        ],
    }

    with open(path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    log.info(f"Monitoring report saved → {path.relative_to(BASE_DIR)}")
    return path
